"""PowerTree: Sicherungskästen, Abgänge, Zähler und Bilanz als Integration mit eigenem Panel."""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path

from homeassistant.components import frontend, panel_custom
from aiohttp import web
from homeassistant.components.http import KEY_HASS, HomeAssistantView
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import floor_registry as fr
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType

from .const import (DOMAIN, PANEL_ELEMENT, PANEL_URL, STATIC_URL, STORAGE_KEY,
                    STORAGE_VERSION)
from .migrate import MIGRATE_KEY, async_adopt, async_move_registry, async_rename_old_ids
from .model import Netz, empty, normalize
from .websocket import async_register_commands

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
FRONTEND_DIR = Path(__file__).parent / "frontend"


class FrontendView(HomeAssistantView):
    """Panel-Dateien mit »no-cache«: der Browser fragt jedes Mal nach (ETag/Last-Modified) und holt
    nach einem Deploy sofort die neue Fassung, auch ohne HA-Neustart (die Version im Pfad ändert
    sich nur beim Start)."""

    url = STATIC_URL + "/{version}/{filename:.+}"
    name = "powertree:frontend"
    requires_auth = False

    async def get(self, request: web.Request, version: str, filename: str) -> web.StreamResponse:
        root = FRONTEND_DIR.resolve()
        path = (root / filename).resolve()
        if root not in path.parents or path.suffix not in (".js", ".css", ".json"):
            raise web.HTTPNotFound()
        if not await request.app[KEY_HASS].async_add_executor_job(path.is_file):
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={"Cache-Control": "no-cache"})


@dataclass
class Runtime:
    store: Store
    data: dict

    def netz(self, hass: HomeAssistant, data: dict | None = None) -> Netz:
        from .shelly import self_use_map

        areas, floors = registries(hass)
        data = data if data is not None else self.data
        return Netz(data, areas, floors, self_use_map(hass, data))


type PowerTreeConfigEntry = ConfigEntry[Runtime]


def registries(hass: HomeAssistant) -> tuple[dict, dict]:
    areas = {a.id: {"name": a.name, "floor": a.floor_id} for a in ar.async_get(hass).async_list_areas()}
    floors = {f.floor_id: f.name for f in fr.async_get(hass).async_list_floors()}
    return areas, floors




async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    async_register_commands(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: PowerTreeConfigEntry) -> bool:
    if entry.data.get(MIGRATE_KEY):
        await async_move_registry(hass, entry)
    else:
        await async_adopt(hass, entry)
    store: Store = Store(hass, STORAGE_VERSION, STORAGE_KEY)
    data = await store.async_load()
    if data is None:
        data = empty()
        await store.async_save(data)
    entry.runtime_data = Runtime(store, normalize(data))
    if entry.title == "Stromnetz":  # Umbenennung in PowerTree (0.3.0b11)
        hass.config_entries.async_update_entry(entry, title="PowerTree")

    await _register_panel(hass)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    async_rename_old_ids(hass, entry)
    _watch_registry(hass, entry)
    return True


def _watch_registry(hass: HomeAssistant, entry: PowerTreeConfigEntry) -> None:
    """Neue, entfernte oder umbenannte Eigenverbrauchs-Sensoren (Shelly Manager) laden die Sensoren neu."""
    from .shelly import SELF_USE_PLATFORM

    @callback
    def _reload() -> None:
        hass.config_entries.async_schedule_reload(entry.entry_id)

    reload = Debouncer(hass, _LOGGER, cooldown=15, immediate=False, function=_reload)
    entry.async_on_unload(reload.async_shutdown)

    @callback
    def changed(event: Event[er.EventEntityRegistryUpdatedData]) -> None:
        d = event.data
        if d["action"] == "update" and not ({"entity_id", "device_id", "disabled_by"} & set(d.get("changes", {}))):
            return
        ent = er.async_get(hass).async_get(d["entity_id"])
        # beim Entfernen ist der Eintrag weg; dann am Namen erkennen
        if (ent.platform == SELF_USE_PLATFORM) if ent else "eigenverbrauch" in d["entity_id"]:
            reload.async_schedule_call()

    entry.async_on_unload(hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, changed))


async def async_unload_entry(hass: HomeAssistant, entry: PowerTreeConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: PowerTreeConfigEntry) -> None:
    frontend.async_remove_panel(hass, PANEL_URL)
    await Store(hass, STORAGE_VERSION, STORAGE_KEY).async_remove()


async def _register_panel(hass: HomeAssistant) -> None:
    flags = hass.data.setdefault(DOMAIN, {})
    if not flags.get("static"):
        # Version im Pfad, damit auch die relativ importierten Module neu geladen werden
        def newest() -> str:
            digest = hashlib.sha1()
            for p in sorted(FRONTEND_DIR.glob("*.js")):
                digest.update(p.read_bytes())
            return digest.hexdigest()[:10]

        flags["version"] = await hass.async_add_executor_job(newest)
        flags["base"] = f"{STATIC_URL}/{flags['version']}"
        hass.http.register_view(FrontendView)
        # Lovelace-Karte »custom:powertree-card« auf allen Seiten laden (keine Ressource nötig)
        try:
            frontend.add_extra_js_url(hass, f"{flags['base']}/card.js")
        except KeyError:  # Frontend nicht geladen (z. B. in Tests): Karte fehlt, Panel geht trotzdem
            _LOGGER.debug("PowerTree-Karte nicht registriert: Frontend fehlt")
        flags["static"] = True
    if PANEL_URL in hass.data.get(frontend.DATA_PANELS, {}):
        return
    await panel_custom.async_register_panel(
        hass,
        webcomponent_name=PANEL_ELEMENT,
        frontend_url_path=PANEL_URL,
        module_url=f"{flags['base']}/powertree-panel.js",
        sidebar_title="PowerTree",
        sidebar_icon="mdi:transmission-tower",
        require_admin=True,
        config={},
    )
