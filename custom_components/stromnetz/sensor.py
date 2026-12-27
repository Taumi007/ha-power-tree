"""Berechnete Bilanz-Sensoren (Sonstiges, Summen, Gruppen)."""

from __future__ import annotations

import logging
import time
import re

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import EntityCategory, UnitOfPower
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers import area_registry as ar, device_registry as dr, entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_call_later, async_track_state_change_event

from . import StromnetzConfigEntry
from .const import DOMAIN, HEALTH_KEY
from .model import ModelError, SensorDef
from .monitor import Monitor

_LOGGER = logging.getLogger(__name__)
# Änderungen kleiner als das schreiben wir nicht (W)
DEADBAND = 0.5
ROLE_ICON = {"rest": "mdi:help-circle-outline", "summe": "mdi:sigma", "verbraucher": "mdi:power-plug",
             "gruppe": "mdi:home-lightning-bolt-outline"}


async def async_setup_entry(hass: HomeAssistant, entry: StromnetzConfigEntry,
                            async_add_entities: AddEntitiesCallback) -> None:
    runtime = entry.runtime_data
    netz = runtime.netz(hass)
    try:
        defs = netz.sensors()
    except ModelError as err:
        _LOGGER.error("PowerTree-Netz ungültig, keine Sensoren angelegt: %s", err)
        return
    prefix = runtime.data["settings"].get("prefix") or ""
    main = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)}, name="PowerTree",
                      entry_type=DeviceEntryType.SERVICE, manufacturer="PowerTree")
    ent_reg = er.async_get(hass)
    dev_reg = dr.async_get(hass)

    # Eigene Geräte für Töpfe (ohne Bereich) und gemessene Abgänge (Name und Bereich vom Messgerät).
    # Vorab anlegen, damit HA den Bereich schon beim Erzeugen der entity_id kennt.
    # Messgeräte, die mehrere Abgänge messen (z. B. Emporia Vue ohne Untergeräte): Name/Bereich vom Knoten
    per_device: dict[str, set] = {}
    for d in defs:
        if d.device and d.device["kind"] == "knoten" and d.device.get("meter"):
            ent = ent_reg.async_get(d.device["meter"])
            if ent and ent.device_id:
                per_device.setdefault(ent.device_id, set()).add(d.device["key"])
    shared = {dev_id for dev_id, keys in per_device.items() if len(keys) > 1}

    devices: dict[str, tuple[DeviceInfo, dr.DeviceEntry]] = {}
    for d in defs:
        if not d.device:
            continue
        ident = f"{entry.entry_id}_{d.device['kind']}_{d.device['key']}"
        if ident in devices:
            continue
        name, area = _device_name_area(hass, d.device, shared)
        info = DeviceInfo(identifiers={(DOMAIN, ident)}, name=name, manufacturer="PowerTree",
                          model="Topf" if d.device["kind"] == "topf" else "Abgang",
                          entry_type=DeviceEntryType.SERVICE if d.device["kind"] == "topf" else None)
        dev = dev_reg.async_get_or_create(config_entry_id=entry.entry_id, **_device_kwargs(info))
        changes = {}
        if dev.name != name:
            changes["name"] = name
        if d.device["kind"] == "knoten" and dev.area_id != area:
            changes["area_id"] = area
        if changes:
            dev = dev_reg.async_update_device(dev.id, **changes)
        devices[ident] = (info, dev)

    try:
        interval = max(0.0, min(3600.0, float(runtime.data["settings"].get("write_interval", 30))))
    except (TypeError, ValueError):
        interval = 30.0
    try:
        tolerance = max(0.0, float(runtime.data["settings"]["alerts"].get("tolerance", 10)))
    except (TypeError, ValueError, KeyError):
        tolerance = 10.0
    entities = []
    for d in defs:
        if d.device:
            info, dev = devices[f"{entry.entry_id}_{d.device['kind']}_{d.device['key']}"]
            _migrate_entity_id(hass, ent_reg, d, dev, prefix)
            entities.append(StromnetzSensor(d, prefix, info, interval, tolerance))
        else:
            entities.append(StromnetzSensor(d, prefix, main, interval, tolerance))

    rest_keys = {d.key: d.node for d in defs if d.role == "rest" or d.attrs.get("gruppe") == "raum_sonstiges"}
    monitor = Monitor(hass, netz, rest_keys)
    health = HealthSensor(monitor, prefix, main) if monitor.health else None

    # Sensoren und Geräte, die es im Netz nicht mehr gibt, aus den Registries entfernen
    wanted = {e.unique_id for e in entities} | ({health.unique_id} if health else set())
    for ent in er.async_entries_for_config_entry(ent_reg, entry.entry_id):
        if ent.unique_id not in wanted:
            ent_reg.async_remove(ent.entity_id)
    wanted_devs = {entry.entry_id, *devices}
    for dev in dr.async_entries_for_config_entry(dev_reg, entry.entry_id):
        if not any(i[0] == DOMAIN and i[1] in wanted_devs for i in dev.identifiers):
            dev_reg.async_remove_device(dev.id)

    for ent in entities:
        ent.monitor = monitor
    entry.async_on_unload(monitor.stop)
    async_add_entities(entities + ([health] if health else []))
    monitor.start()

    by_source: dict[str, list[StromnetzSensor]] = {}
    for ent in entities:
        for src in ent.definition.sources:
            by_source.setdefault(src, []).append(ent)

    @callback
    def changed(event: Event[EventStateChangedData]) -> None:
        for ent in by_source.get(event.data["entity_id"], []):
            if ent.hass is not None:
                ent.schedule_write()

    if by_source:
        entry.async_on_unload(async_track_state_change_event(hass, list(by_source), changed))


def _device_kwargs(info: DeviceInfo) -> dict:
    """DeviceInfo als Schlüsselwörter für async_get_or_create: neuere HA-Versionen liefern ein Objekt
    mit as_dict(), ältere ein dict (Entpacken mit ** ist dort veraltet)."""
    as_dict = getattr(info, "as_dict", None)
    return dict(as_dict()) if callable(as_dict) else dict(info)


def _device_name_area(hass: HomeAssistant, spec: dict, shared: set) -> tuple[str, str | None]:
    """Topf: Name des Topfs, kein Bereich. Abgang: Gerätename (ohne Bereich) und Bereich des Messgeräts.

    Misst ein HA-Gerät mehrere Abgänge, gelten Name und Bereich des Knotens."""
    if spec["kind"] == "topf":
        return spec["name"], None
    name, area = spec["name"], spec["area"]
    ent = er.async_get(hass).async_get(spec["meter"]) if spec.get("meter") else None
    dev = dr.async_get(hass).async_get(ent.device_id) if ent and ent.device_id else None
    if dev and dev.id not in shared:
        name = dev.name_by_user or dev.name or name
        area = dev.area_id or area
        if ent.area_id:
            area = ent.area_id
    # Bereichsnamen im Gerätenamen weglassen, HA stellt ihn ohnehin voran
    if area and (a := ar.async_get(hass).async_get_area(area)):
        stripped = " ".join(re.sub(rf"(^|\s){re.escape(a.name)}(?=\s|$)", " ", name).split())
        name = stripped or name
    return name, area


@callback
def _migrate_entity_id(hass: HomeAssistant, ent_reg: er.EntityRegistry, d: SensorDef,
                       dev: dr.DeviceEntry, prefix: str) -> None:
    """Bestehende Einträge mit alter fester ID (sensor.<prefix><key>) auf die HA-Namenslogik umstellen."""
    old = ent_reg.async_get_entity_id("sensor", DOMAIN, d.key)
    if old is None or old != f"sensor.{prefix}{d.key}":
        return
    parts = [dev.name, d.short]
    if d.device["kind"] == "knoten" and dev.area_id and (area := ar.async_get(hass).async_get_area(dev.area_id)):
        parts.insert(0, area.name)
    new = ent_reg.async_get_available_entity_id("sensor", " ".join(p for p in parts if p),
                                                current_entity_id=old)
    ent_reg.async_update_entity(old, new_entity_id=new, device_id=dev.id)
    _LOGGER.info("PowerTree: %s -> %s", old, new)


class HealthSensor(SensorEntity):
    """Zählerprüfung: Anzahl auffälliger Zähler, die Liste im Attribut »probleme«."""

    _attr_has_entity_name = False
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:meter-electric-outline"
    _attr_native_unit_of_measurement = "Zähler"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, monitor: Monitor, prefix: str, device: DeviceInfo) -> None:
        self.monitor = monitor
        self._attr_unique_id = HEALTH_KEY
        self._attr_name = "PowerTree Zählerprüfung"
        self._attr_device_info = device
        self.entity_id = f"sensor.{prefix}{HEALTH_KEY}"

    async def async_added_to_hass(self) -> None:
        self.monitor.health_listeners.append(self.async_write_ha_state)
        self.async_on_remove(lambda: self.monitor.health_listeners.remove(self.async_write_ha_state))

    @property
    def native_value(self) -> int:
        return len(self.monitor.problems())

    @property
    def extra_state_attributes(self) -> dict:
        return {"probleme": self.monitor.problems(), "geprueft": sum(1 for h in self.monitor.health if h.meter),
                "sicherungen": sum(1 for h in self.monitor.health if h.group)}


class StromnetzSensor(SensorEntity):
    _attr_should_poll = False
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_suggested_display_precision = 1

    def __init__(self, definition: SensorDef, prefix: str, device: DeviceInfo, interval: float = 30.0,
                 tolerance: float = 10.0) -> None:
        self.definition = definition
        # Sonstiges kann nicht negativ sein: misst die Summe der Kinder mehr als der Zähler, steht der
        # Fehlbetrag (gerundet, über der Toleranz) als Attribut am Sensor, der Zustand bleibt 0
        self._checks_negative = definition.role == "rest" or definition.attrs.get("gruppe") == "raum_sonstiges"
        self._tolerance = tolerance
        self._deficit: int | None = None
        self._written_deficit: int | None = None
        self.monitor: Monitor | None = None
        # Schreibdrossel: höchstens ein Zustand je Intervall, der letzte Wert kommt immer an
        self._interval = interval
        self._last_write = 0.0
        self._written: float | None = None
        self._pending = None
        self._attr_unique_id = definition.key
        self._attr_icon = ROLE_ICON.get(definition.role)
        self._attr_device_info = device
        if definition.device:
            # entity_id erzeugt HA aus Bereich + Gerät + Entität
            self._attr_has_entity_name = True
            self._attr_name = definition.short
        else:
            self._attr_name = definition.name
            self.entity_id = f"sensor.{prefix}{definition.key}"
        self._attr_extra_state_attributes = {"rolle": definition.role, **{
            k: v for k, v in definition.attrs.items() if v is not None}}

    async def async_added_to_hass(self) -> None:
        self.recalculate()
        self._written = self._attr_native_value
        self._written_deficit = self._deficit
        self._last_write = time.monotonic()
        self.async_on_remove(self._cancel_pending)
        dev = self.definition.device
        if dev and dev["kind"] == "topf" and dev["area"] and self.registry_entry \
                and self.registry_entry.area_id is None:
            # Topf-Gerät bleibt ohne Bereich, die Entitäten selbst gehören in den Bereich
            er.async_get(self.hass).async_update_entity(self.entity_id, area_id=dev["area"])

    def _state_of(self, entity_id: str) -> float | None:
        st = self.hass.states.get(entity_id)
        if st is None:
            return None
        try:
            return float(st.state)
        except (TypeError, ValueError):
            return None

    @callback
    def _cancel_pending(self) -> None:
        if self._pending:
            self._pending()
            self._pending = None

    @callback
    def schedule_write(self) -> None:
        """Nach einer Quelländerung schreiben, aber höchstens einmal je Intervall."""
        if self._pending:
            return
        wait = self._last_write + self._interval - time.monotonic()
        if wait <= 0:
            self._write()
        else:
            self._pending = async_call_later(self.hass, wait, self._delayed_write)

    @callback
    def _delayed_write(self, _now) -> None:
        self._pending = None
        self._write()

    @callback
    def _write(self) -> None:
        self.recalculate()
        new = self._attr_native_value
        old = self._written
        same_deficit = self._deficit == self._written_deficit
        if new is not None and old is not None and abs(new - old) < DEADBAND and same_deficit:
            return
        if new is None and old is None and same_deficit:
            return
        self._written = new
        self._written_deficit = self._deficit
        self._last_write = time.monotonic()
        self.async_write_ha_state()

    @callback
    def recalculate(self) -> None:
        self._attr_native_value = self.definition.value(self._state_of)
        if not self._checks_negative:
            return
        raw = self.definition.raw(self._state_of)
        deficit = round(-raw) if raw is not None and -raw > self._tolerance else None
        # auf 5 W gerundet, damit kleine Schwankungen keine Schreibvorgänge auslösen
        deficit = (int(5 * round(deficit / 5)) or None) if deficit else None
        if deficit != self._deficit:
            self._deficit = deficit
            attrs = dict(self._attr_extra_state_attributes)
            if deficit:
                attrs["fehlbetrag"] = deficit
            else:
                attrs.pop("fehlbetrag", None)
            self._attr_extra_state_attributes = attrs
            if self.monitor:
                self.monitor.report_deficit(self.definition.key, deficit)

    @property
    def deficit(self) -> int | None:
        return self._deficit
