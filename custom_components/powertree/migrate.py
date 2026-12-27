"""Übernahme einer Installation aus der Zeit als »Stromnetz« (Domain stromnetz, bis 0.3.0b12).

Ablauf beim Einrichten von PowerTree (Einstellungen → Integrationen → PowerTree hinzufügen), wenn es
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

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from .const import DOMAIN, STORAGE_KEY, STORAGE_VERSION

_LOGGER = logging.getLogger(__name__)

OLD = "stromnetz"
MIGRATE_KEY = "migrate_from"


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
            settings = data.setdefault("settings", {})
            if settings.get("prefix") == f"{OLD}_":
                settings["prefix"] = f"{DOMAIN}_"
            if settings.get("name_prefix") == "Stromnetz ":
                settings["name_prefix"] = "PowerTree "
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
