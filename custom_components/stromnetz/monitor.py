"""Benachrichtigungen: Überlast an Sicherungen und Knoten mit Leistungsgrenze, negatives Sonstiges.

Je Fall eine dauerhafte HA-Benachrichtigung (verschwindet von selbst, wenn der Fall vorbei ist),
optional zusätzlich ein notify-Dienst, und immer ein Ereignis »stromnetz_alarm« für eigene
Automationen:

    event_type: stromnetz_alarm
    data: {art: ueberlast|negativ, aktiv: true|false, knoten, name, adresse, wert, grenze}
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from homeassistant.components import persistent_notification as pn
from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later, async_track_state_change_event

from .const import DOMAIN
from .model import Netz

_LOGGER = logging.getLogger(__name__)
EVENT = "stromnetz_alarm"
# Ende der Überlast erst unter 90 % der Grenze, damit es um die Grenze herum nicht flattert
HYSTERESIS = 0.9


@dataclass
class Watch:
    key: str
    art: str                      # ueberlast | negativ
    node: str | None
    name: str
    address: str
    limit: float
    entities: list[str]           # ueberlast: Summe dieser Zähler; negativ: leer, Wert meldet der Sensor
    active: bool = False
    value: float = 0.0
    timer: CALLBACK_TYPE | None = field(default=None, repr=False)


class Monitor:
    def __init__(self, hass: HomeAssistant, netz: Netz, rest_keys: dict[str, str | None]) -> None:
        """rest_keys: Sensor-Schlüssel -> Knoten der Sonstiges-Sensoren (für negative Werte)."""
        self.hass = hass
        cfg = netz.settings["alerts"]
        self.delay = max(0.0, float(cfg.get("delay") or 0))
        self.notify = (cfg.get("notify") or "").strip().removeprefix("notify.")
        self.watches: list[Watch] = []
        if cfg.get("enabled"):
            for nid, lim in netz.limits().items():
                self.watches.append(Watch(f"ueberlast_{nid}", "ueberlast", nid, netz.display_name(nid),
                                          netz.addresses.get(nid, ""), lim["limit"], lim["entities"]))
        if cfg.get("negative"):
            for key, nid in rest_keys.items():
                name = netz.display_name(nid) if nid else key.removesuffix("_sonstiges_leistung").replace("_", " ")
                self.watches.append(Watch(f"negativ_{key}", "negativ", nid, name,
                                          netz.addresses.get(nid, "") if nid else "", float(cfg.get("tolerance") or 0), []))
        self.by_key = {w.key: w for w in self.watches}
        self.by_entity: dict[str, list[Watch]] = {}
        for w in self.watches:
            for e in w.entities:
                self.by_entity.setdefault(e, []).append(w)
        self._unsub: CALLBACK_TYPE | None = None

    @callback
    def start(self) -> None:
        if not self.by_entity:
            return
        self._unsub = async_track_state_change_event(self.hass, list(self.by_entity), self._changed)
        for w in self.watches:
            self._check(w)

    @callback
    def stop(self) -> None:
        if self._unsub:
            self._unsub()
            self._unsub = None
        for w in self.watches:
            if w.timer:
                w.timer()
                w.timer = None
            if w.active:
                # nach dem Neuladen neu prüfen, sonst bliebe eine erledigte Meldung stehen
                pn.async_dismiss(self.hass, f"{DOMAIN}_{w.key}")
                w.active = False

    @callback
    def report_deficit(self, sensor_key: str, deficit: float | None) -> None:
        """Vom Sonstiges-Sensor: Fehlbetrag in W (None = keiner)."""
        w = self.by_key.get(f"negativ_{sensor_key}")
        if w is None:
            return
        w.value = float(deficit or 0)
        self._check(w)

    def _num(self, entity_id: str) -> float | None:
        st = self.hass.states.get(entity_id)
        try:
            return float(st.state) if st else None
        except (TypeError, ValueError):
            return None

    def _value(self, w: Watch) -> float | None:
        if w.art == "negativ":
            return w.value
        vals = [v for v in (self._num(e) for e in w.entities) if v is not None]
        return sum(vals) if vals else None

    @callback
    def _changed(self, event: Event[EventStateChangedData]) -> None:
        for w in self.by_entity.get(event.data["entity_id"], []):
            self._check(w)

    @callback
    def _check(self, w: Watch) -> None:
        v = self._value(w)
        if v is None:
            return
        over = v > w.limit
        if w.active:
            if v < w.limit * (HYSTERESIS if w.art == "ueberlast" else 1):
                self._clear(w, v)
            return
        if over and not w.timer:
            if self.delay:
                w.timer = async_call_later(self.hass, self.delay, lambda _now, w=w: self._confirm(w))
            else:
                self._raise(w, v)
        elif not over and w.timer:
            w.timer()
            w.timer = None

    @callback
    def _confirm(self, w: Watch) -> None:
        w.timer = None
        v = self._value(w)
        if v is not None and v > w.limit:
            self._raise(w, v)

    def _text(self, w: Watch, v: float) -> tuple[str, str]:
        where = f"{w.address} {w.name}".strip()
        if w.art == "ueberlast":
            return (f"Überlast: {w.name}",
                    f"**{where}** zieht {v:.0f} W, Grenze {w.limit:.0f} W ({v / w.limit:.0%}).")
        return (f"Sonstiges negativ: {w.name}",
                f"Bei **{where}** messen die Geräte darunter {v:.0f} W mehr als der Zähler. "
                "Ein Zähler hängt vermutlich am falschen Knoten oder misst doppelt.")

    @callback
    def _raise(self, w: Watch, v: float) -> None:
        w.active = True
        title, message = self._text(w, v)
        pn.async_create(self.hass, message, title=title, notification_id=f"{DOMAIN}_{w.key}")
        if self.notify:
            if self.hass.services.has_service("notify", self.notify):
                self.hass.async_create_task(self.hass.services.async_call(
                    "notify", self.notify, {"title": title, "message": message.replace("**", "")}))
            else:
                _LOGGER.warning("Stromnetz: Dienst notify.%s gibt es nicht", self.notify)
        self._event(w, v, True)

    @callback
    def _clear(self, w: Watch, v: float) -> None:
        w.active = False
        pn.async_dismiss(self.hass, f"{DOMAIN}_{w.key}")
        self._event(w, v, False)

    @callback
    def _event(self, w: Watch, v: float, active: bool) -> None:
        self.hass.bus.async_fire(EVENT, {"art": w.art, "aktiv": active, "knoten": w.node, "name": w.name,
                                         "adresse": w.address, "wert": round(v, 1), "grenze": w.limit})
