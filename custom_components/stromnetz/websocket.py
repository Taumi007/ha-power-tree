"""WebSocket-API für das Panel."""

from __future__ import annotations

import copy
from typing import Any

import voluptuous as vol
import yaml

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN, HEALTH_KEY
from .model import ModelError, normalize


def _entry(hass: HomeAssistant):
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    return entries[0] if entries else None


def _describe(hass: HomeAssistant, entry, data: dict) -> dict[str, Any]:
    """Daten plus abgeleitete Werte (Adressen, Fehler, Sensor-Zuordnung)."""
    from . import registries

    areas, floors = registries(hass)
    netz = entry.runtime_data.netz(hass, data)
    sensors: dict[str, dict] = {}
    groups: list[dict] = []
    limits: dict[str, dict] = {}
    error = None
    if not netz.errors:
        limits = {k: {f: v[f] for f in ("limit", "quelle", "rating")} for k, v in netz.limits().items()}
        try:
            defs = netz.sensors()
        except ModelError as err:
            error = str(err)
            defs = []
        reg = er.async_get(hass)
        prefix = netz.settings.get("prefix") or ""
        for d in defs:
            eid = reg.async_get_entity_id("sensor", DOMAIN, d.key) or f"sensor.{prefix}{d.key}"
            if d.node:
                sensors.setdefault(d.node, {})[d.role] = eid
                if d.role == "rest" and d.attrs.get("eigenverbrauch"):
                    sensors[d.node]["eigen"] = d.attrs["eigenverbrauch"]
            elif d.role == "gruppe" or d.attrs.get("gruppe"):
                groups.append({"entity_id": eid, "name": d.name, **{k: v for k, v in d.attrs.items()
                                                                       if k in ("gruppe", "raum", "stockwerk", "phase", "kasten")}})
            elif d.key.endswith("_sonstiges_leistung") or d.key.endswith("_verbraucher_leistung"):
                sensors.setdefault(f"grid:{d.attrs.get('phase')}", {})[d.role] = eid
                if d.role == "rest" and d.attrs.get("eigenverbrauch"):
                    sensors[f"grid:{d.attrs.get('phase')}"]["eigen"] = d.attrs["eigenverbrauch"]
    health = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, HEALTH_KEY)
    return {"data": netz.data, "addresses": netz.addresses, "errors": netz.errors + ([error] if error else []),
            "warnings": netz.warnings, "sensors": sensors, "groups": groups, "limits": limits, "health": health,
            "areas": areas, "floors": floors}


@websocket_api.websocket_command({vol.Required("type"): "stromnetz/get"})
@callback
def ws_get(hass: HomeAssistant, connection, msg) -> None:
    entry = _entry(hass)
    if entry is None:
        connection.send_error(msg["id"], "not_loaded", "Stromnetz ist nicht eingerichtet")
        return
    connection.send_result(msg["id"], _describe(hass, entry, entry.runtime_data.data))


@websocket_api.websocket_command({vol.Required("type"): "stromnetz/validate", vol.Required("data"): dict})
@callback
def ws_validate(hass: HomeAssistant, connection, msg) -> None:
    entry = _entry(hass)
    if entry is None:
        connection.send_error(msg["id"], "not_loaded", "Stromnetz ist nicht eingerichtet")
        return
    connection.send_result(msg["id"], _describe(hass, entry, msg["data"]))


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): "stromnetz/save", vol.Required("data"): dict})
@websocket_api.async_response
async def ws_save(hass: HomeAssistant, connection, msg) -> None:
    entry = _entry(hass)
    if entry is None:
        connection.send_error(msg["id"], "not_loaded", "Stromnetz ist nicht eingerichtet")
        return
    await _store(hass, connection, msg, entry, normalize(msg["data"]))


async def _store(hass: HomeAssistant, connection, msg, entry, data: dict, brief: bool = False) -> None:
    desc = _describe(hass, entry, data)
    if brief:
        # nur das Ergebnis, ohne das ganze Netz (für Skripte und Werkzeuge)
        out = {"errors": desc["errors"], "warnings": desc["warnings"]}
    else:
        out = desc
    if desc["errors"]:
        connection.send_result(msg["id"], {"saved": False, **out})
        return
    old = entry.runtime_data.data
    entry.runtime_data.data = desc["data"]
    await entry.runtime_data.store.async_save(desc["data"])
    if _structure(old) != _structure(desc["data"]):
        hass.config_entries.async_schedule_reload(entry.entry_id)
    connection.send_result(msg["id"], {"saved": True, **out})


def _structure(data: dict) -> Any:
    """Alles, was Sensoren beeinflusst (ohne Positionen, Notizen, Einklappen)."""
    skip = {"pos", "collapsed", "notes", "passthrough"}
    return (data.get("settings", {}).get("prefix"), data.get("settings", {}).get("name_prefix"),
            data.get("settings", {}).get("write_interval"), data.get("settings", {}).get("alerts"),
            data.get("settings", {}).get("self_use"),
            data.get("grid"), data.get("pots"), data.get("cabinets"), data.get("modules"),
            [{k: v for k, v in n.items() if k not in skip} for n in data.get("nodes", [])])


@websocket_api.require_admin
@websocket_api.websocket_command({
    vol.Required("type"): "stromnetz/patch_nodes",
    vol.Optional("add", default=[]): [dict],
    vol.Optional("update", default={}): {str: dict},
    vol.Optional("remove", default=[]): [str],
    vol.Optional("brief", default=True): bool,
})
@websocket_api.async_response
async def ws_patch_nodes(hass: HomeAssistant, connection, msg) -> None:
    """Einzelne Knoten anlegen, ändern (auch umhängen über »parent«) oder entfernen, ohne das ganze
    Netz zu senden. Entfernte Knoten nehmen ihre Kinder nicht mit: die hängen danach am Elternknoten."""
    entry = _entry(hass)
    if entry is None:
        connection.send_error(msg["id"], "not_loaded", "Stromnetz ist nicht eingerichtet")
        return
    data = copy.deepcopy(entry.runtime_data.data)
    nodes = {n["id"]: n for n in data["nodes"]}
    for nid, fields in msg["update"].items():
        if nid not in nodes:
            connection.send_error(msg["id"], "not_found", f"Knoten {nid} fehlt")
            return
        nodes[nid].update({k: v for k, v in fields.items() if k != "id"})
    for n in msg["add"]:
        if not n.get("id") or n["id"] in nodes:
            connection.send_error(msg["id"], "invalid", f"Knoten-ID {n.get('id')!r} fehlt oder ist vergeben")
            return
        data["nodes"].append(n)
        nodes[n["id"]] = n
    gone = set(msg["remove"])
    for nid in gone:
        if nid not in nodes:
            connection.send_error(msg["id"], "not_found", f"Knoten {nid} fehlt")
            return
    for n in data["nodes"]:
        k = n.get("parent")
        while k in gone:
            k = nodes[k].get("parent")
        n["parent"] = k
    data["nodes"] = [n for n in data["nodes"] if n["id"] not in gone]
    for c in data["cabinets"]:
        if c.get("feed") in gone:
            c["feed"] = None
    await _store(hass, connection, msg, entry, normalize(data), brief=msg["brief"])


@websocket_api.websocket_command({vol.Required("type"): "stromnetz/export_yaml"})
@callback
def ws_export(hass: HomeAssistant, connection, msg) -> None:
    entry = _entry(hass)
    if entry is None:
        connection.send_error(msg["id"], "not_loaded", "Stromnetz ist nicht eingerichtet")
        return
    text = yaml.safe_dump(entry.runtime_data.data, allow_unicode=True, sort_keys=False)
    connection.send_result(msg["id"], {"yaml": text})


@websocket_api.websocket_command({vol.Required("type"): "stromnetz/shelly"})
@callback
def ws_shelly(hass: HomeAssistant, connection, msg) -> None:
    """Shelly-Geräte aus HA mit Kanälen (Schalter, Leistung) und noch nicht eingerichtete Funde."""
    from .shelly import discovered, shelly_devices

    connection.send_result(msg["id"], {"devices": shelly_devices(hass), "discovered": discovered(hass)})


@callback
@websocket_api.websocket_command({vol.Required("type"): "stromnetz/analyse", vol.Optional("days", default=7): vol.All(int, vol.Range(min=1, max=31))})
@websocket_api.async_response
async def ws_analyse(hass: HomeAssistant, connection, msg) -> None:
    """Energie, Mittel, Spitze und Grundlast aller Zähler und Stromnetz-Sensoren aus der Statistik."""
    from .analyse import analyse

    entry = _entry(hass)
    if entry is None:
        connection.send_error(msg["id"], "not_loaded", "Stromnetz ist nicht eingerichtet")
        return
    if "recorder" not in hass.config.components:
        connection.send_error(msg["id"], "no_recorder", "Die Auswertung braucht den Recorder")
        return
    desc = _describe(hass, entry, entry.runtime_data.data)
    data = desc["data"]
    ents = {n["meter"] for n in data["nodes"] if n.get("meter")}
    ents |= {g["meter"] for g in data["grid"]["phases"].values() if g.get("meter")}
    for m in data["modules"]:
        ents |= {x for x in (m.get("meters") or []) if x}
    for roles in desc["sensors"].values():
        ents |= {v for k, v in roles.items() if isinstance(v, str)}
    ents |= {g["entity_id"] for g in desc["groups"]}
    connection.send_result(msg["id"], await analyse(hass, ents, msg["days"]))


def async_register_commands(hass: HomeAssistant) -> None:
    for cmd in (ws_get, ws_validate, ws_save, ws_patch_nodes, ws_export, ws_shelly, ws_analyse):
        websocket_api.async_register_command(hass, cmd)
