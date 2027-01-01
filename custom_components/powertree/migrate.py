"""Übernahme einer Installation aus der Zeit als »Stromnetz« (Domain stromnetz, bis 0.3.0b12).

Weg A (HACS): HACS installiert den neuen Ordner erst, wenn der alte Eintrag gelöscht ist. Dafür gibt es
den Übergangsstand (Branch `stromnetz-uebergang`), der beim Löschen den Speicher behält und sich die
Eintrags-ID merkt. HA hebt die gelöschten Geräte und Entitäten noch 30 Tage auf; `async_adopt`
schreibt sie beim Einrichten von PowerTree auf die Plattform powertree um, sodass HA sie mit gleicher
ID, entity_id, Namen, Bereich und Labels wiederherstellt (Verlauf und Statistik bleiben).

Weg B (beide Ordner vorhanden) beim Einrichten von PowerTree (Einstellungen → Integrationen → PowerTree hinzufügen), wenn es
noch einen stromnetz-Eintrag gibt:
1. alten Eintrag entladen (falls die alte Integration noch geladen ist),
2. Speicher `.storage/stromnetz` nach `.storage/powertree` kopieren (Präfixe auf powertree),
3. PowerTree-Eintrag anlegen; dessen Einrichtung übernimmt vor dem Anlegen der Sensoren
   Geräte und Entitäten (gleiche unique_id, gleiche entity_id, damit Verlauf und Statistik bleiben;
   nur `sensor.stromnetz_*` wird zu `sensor.powertree_*`, HA zieht die Statistik mit),
4. alten Eintrag entfernen.
"""
from __future__ import annotations

import logging
import re

import attr

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from .const import DOMAIN, STORAGE_KEY, STORAGE_VERSION

_LOGGER = logging.getLogger(__name__)

OLD = "stromnetz"
MIGRATE_KEY = "migrate_from"
_ULID = re.compile(r"[0-9A-HJKMNP-TV-Z]{26}")
ADOPT_KEY = "adopt_pending"  # offene Übernahme gelöschter Registry-Einträge
OLD_ENTRY_KEY = "_entry_id"  # vom Übergangsstand beim Löschen in den alten Speicher geschrieben


def _new_prefixes(data: dict) -> None:
    settings = data.setdefault("settings", {})
    if settings.get("prefix") == f"{OLD}_":
        settings["prefix"] = f"{DOMAIN}_"
    if settings.get("name_prefix") == "Stromnetz ":
        settings["name_prefix"] = "PowerTree "


async def async_adopt(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Weg A: Speicher und gelöschte Registry-Einträge der alten Installation übernehmen.

    Greift nur auf HA-Interna (gelöschte Registry-Einträge) zu, solange eine Übernahme offen ist:
    nach dem Kopieren des alten Speichers steht sie in ``entry.data[ADOPT_KEY]`` (mit der alten
    Eintrags-ID) und wird bis zum Erfolg bei jedem Start wiederholt.
    """
    pending = entry.data.get(ADOPT_KEY)
    if pending is None:
        if hass.config_entries.async_entries(OLD):
            return
        new_store: Store = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        if await new_store.async_load() is not None:
            return
        old_store: Store = Store(hass, STORAGE_VERSION, OLD)
        if (data := await old_store.async_load()) is None:
            return
        pending = {"old_id": data.pop(OLD_ENTRY_KEY, None)}
        _new_prefixes(data)
        await new_store.async_save(data)
        hass.config_entries.async_update_entry(entry, data={**entry.data, ADOPT_KEY: pending})
        await old_store.async_remove()
        _LOGGER.warning("PowerTree: Netz aus der Stromnetz-Installation übernommen")
    try:
        _adopt_registry(hass, entry, pending.get("old_id"))
    except Exception:  # noqa: BLE001 – interne HA-Strukturen; PowerTree soll trotzdem starten
        _LOGGER.exception("PowerTree: gelöschte Stromnetz-Einträge konnten nicht übernommen werden "
                          "(neuer Versuch beim nächsten Start)")
        return
    hass.config_entries.async_update_entry(
        entry, data={k: v for k, v in entry.data.items() if k != ADOPT_KEY})


def _owner(old, entry_id: str) -> dict:
    """Felder für »gehört zum Eintrag«, je nach HA-Version (config_entries / config_entry_id)."""
    fields = attr.fields_dict(type(old))
    out = {}
    if "config_entries" in fields:
        out["config_entries"] = {entry_id}
    if "config_entries_subentries" in fields:
        out["config_entries_subentries"] = {entry_id: {None}}
    if "config_entry_id" in fields:
        out["config_entry_id"] = entry_id
    if "config_subentry_id" in fields:
        out["config_subentry_id"] = None
    if "orphaned_timestamp" in fields:
        out["orphaned_timestamp"] = None
    return out


def _adopt_registry(hass: HomeAssistant, entry: ConfigEntry, old_id: str | None) -> None:
    ent_reg, dev_reg = er.async_get(hass), dr.async_get(hass)
    entities = devices = 0
    for key, old in list(ent_reg.deleted_entities.items()):
        if old.platform != OLD:
            continue
        new_key = (key[0], DOMAIN, key[2])
        ent_reg.deleted_entities.pop(key)
        if new_key not in ent_reg.deleted_entities:
            ent_reg.deleted_entities[new_key] = attr.evolve(old, **_owner(old, entry.entry_id), platform=DOMAIN)
            entities += 1
    def ours(ident) -> bool:
        # andere Integrationen hinterlassen auch kaputte Kennungen (nicht zwei Teile)
        return isinstance(ident, (tuple, list)) and len(ident) == 2 and ident[0] == OLD

    def main_id(i: str) -> bool:
        # das Hauptgerät heißt nach der alten Eintrags-ID (ULID); fehlt die gemerkte ID, an der Form erkennen
        return i == old_id if old_id else bool(_ULID.fullmatch(str(i)))

    for old in list(dev_reg.deleted_devices.values()):
        if not any(ours(x) for x in old.identifiers):
            continue
        ids = {(DOMAIN, entry.entry_id if main_id(x[1]) else x[1]) if ours(x) else x
               for x in old.identifiers}
        dev_reg.deleted_devices[old.id] = attr.evolve(old, **_owner(old, entry.entry_id), identifiers=ids)
        devices += 1
    if entities or devices:
        ent_reg.async_schedule_save()
        dev_reg.async_schedule_save()
        _LOGGER.warning("PowerTree: %d gelöschte Geräte und %d Entitäten der Stromnetz-Installation "
                        "zur Wiederherstellung vorgemerkt", devices, entities)


def async_rename_old_ids(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """`sensor.stromnetz_*` → `sensor.powertree_*` (HA zieht Verlauf und Statistik mit)."""
    ent_reg = er.async_get(hass)
    prefix = f"sensor.{OLD}_"
    for ent in er.async_entries_for_config_entry(ent_reg, entry.entry_id):
        if ent.entity_id.startswith(prefix):
            new_id = f"sensor.{DOMAIN}_{ent.entity_id[len(prefix):]}"
            if ent_reg.async_get(new_id) is None and hass.states.get(new_id) is None:
                ent_reg.async_update_entity(ent.entity_id, new_entity_id=new_id)


async def async_prepare(hass: HomeAssistant) -> str | None:
    """Alten Eintrag stoppen und den Speicher kopieren; liefert dessen entry_id (oder None)."""
    olds = hass.config_entries.async_entries(OLD)
    if not olds:
        return None
    old = olds[0]
    _LOGGER.warning("PowerTree: übernehme die Installation »%s« aus der Zeit als Stromnetz", old.title)
    if old.state is ConfigEntryState.LOADED:
        await hass.config_entries.async_unload(old.entry_id)

    new_store: Store = Store(hass, STORAGE_VERSION, STORAGE_KEY)
    if await new_store.async_load() is None:
        data = await Store(hass, STORAGE_VERSION, OLD).async_load()
        if data is not None:
            data.pop(OLD_ENTRY_KEY, None)
            _new_prefixes(data)
            await new_store.async_save(data)
    return old.entry_id


async def async_move_registry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Geräte und Entitäten des alten Eintrags auf den neuen umhängen, dann den alten entfernen."""
    src = entry.data.get(MIGRATE_KEY)
    if not src:
        return
    dev_reg, ent_reg = dr.async_get(hass), er.async_get(hass)
    devices = 0
    for dev in dr.async_entries_for_config_entry(dev_reg, src):
        # das Hauptgerät heißt nach der Eintrags-ID, alle anderen behalten ihren Schlüssel
        ids = {(DOMAIN, entry.entry_id if i == src else i) if d == OLD else (d, i) for d, i in dev.identifiers}
        dev_reg.async_update_device(dev.id, add_config_entry_id=entry.entry_id, new_identifiers=ids)
        devices += 1
    entities = renamed = 0
    for ent in er.async_entries_for_config_entry(ent_reg, src):
        if ent.platform != OLD:
            continue
        if (st := hass.states.get(ent.entity_id)) is not None and st.state != "unknown":
            # nur der »nicht verfügbar«-Platzhalter des alten Eintrags, sonst lässt HA nicht umhängen
            hass.states.async_remove(ent.entity_id)
        ent_reg.async_update_entity_platform(ent.entity_id, DOMAIN, new_config_entry_id=entry.entry_id,
                                             new_device_id=ent.device_id)
        entities += 1
        prefix = f"sensor.{OLD}_"
        if ent.entity_id.startswith(prefix):
            new_id = f"sensor.{DOMAIN}_{ent.entity_id[len(prefix):]}"
            if ent_reg.async_get(new_id) is None:
                ent_reg.async_update_entity(ent.entity_id, new_entity_id=new_id)
                renamed += 1
    hass.config_entries.async_update_entry(entry, data={})
    if hass.config_entries.async_get_entry(src):
        await hass.config_entries.async_remove(src)
    _LOGGER.warning("PowerTree: %d Geräte und %d Entitäten übernommen, %d Entity-IDs umbenannt",
                    devices, entities, renamed)
