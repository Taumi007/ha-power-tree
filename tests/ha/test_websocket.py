"""WebSocket-Befehle des Panels: Fehlerfälle, Rechte, Speichern mit und ohne Neuladen."""
import copy
from unittest.mock import patch

import yaml

from homeassistant.core import HomeAssistant

from test_alarme import DATA, _setup


async def _call(ws, msg_id: int, **msg):
    await ws.send_json({"id": msg_id, **msg})
    return await ws.receive_json()


async def test_nicht_eingerichtet(hass: HomeAssistant, hass_storage, hass_ws_client) -> None:
    entry = await _setup(hass, hass_storage)
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    ws = await hass_ws_client(hass)
    for i, typ in enumerate(("powertree/get", "powertree/export_yaml", "powertree/analyse"), 1):
        res = await _call(ws, i, type=typ)
        assert not res["success"] and res["error"]["code"] == "not_loaded", (typ, res)
    res = await _call(ws, 9, type="powertree/save", data=DATA)
    assert res["error"]["code"] == "not_loaded"


async def test_nur_admins_duerfen_aendern(hass: HomeAssistant, hass_storage, hass_ws_client,
                                          hass_read_only_access_token) -> None:
    await _setup(hass, hass_storage)
    ws = await hass_ws_client(hass, hass_read_only_access_token)
    res = await _call(ws, 1, type="powertree/save", data=DATA)
    assert res["error"]["code"] == "unauthorized"
    res = await _call(ws, 2, type="powertree/patch_nodes", remove=["dose"])
    assert res["error"]["code"] == "unauthorized"
    res = await _call(ws, 3, type="powertree/get")  # Lesen geht
    assert res["success"]
    assert [n["id"] for n in hass_storage["powertree"]["data"]["nodes"]] == ["f1", "dose"]


async def test_validate_speichert_nicht(hass: HomeAssistant, hass_storage, hass_ws_client) -> None:
    entry = await _setup(hass, hass_storage)
    ws = await hass_ws_client(hass)
    data = copy.deepcopy(DATA)
    data["nodes"].append({"id": "x", "parent": "f1", "kind": "appliance", "meter": "sensor.dose"})
    res = await _call(ws, 1, type="powertree/validate", data=data)
    assert res["success"] and res["result"]["errors"]  # doppelter Zähler
    assert len(entry.runtime_data.data["nodes"]) == 2


async def test_save_laedt_nur_bei_strukturaenderung(hass: HomeAssistant, hass_storage, hass_ws_client) -> None:
    entry = await _setup(hass, hass_storage)
    ws = await hass_ws_client(hass)
    data = copy.deepcopy(entry.runtime_data.data)
    data["nodes"][1]["pos"] = [10, 20]
    data["nodes"][1]["notes"] = "hinter dem Schrank"
    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        res = await _call(ws, 1, type="powertree/save", data=data)
        assert res["result"]["saved"], res
        reload.assert_not_called()
        data["nodes"][1]["limit"] = 800
        res = await _call(ws, 2, type="powertree/save", data=data)
        assert res["result"]["saved"]
        reload.assert_called_once_with(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.data["nodes"][1]["notes"] == "hinter dem Schrank"
    stored = hass_storage["powertree"]["data"]
    assert stored["nodes"][1]["limit"] == 800 and stored["nodes"][1]["seq"] == 1  # normalisiert gespeichert


async def test_save_mit_fehler_aendert_nichts(hass: HomeAssistant, hass_storage, hass_ws_client) -> None:
    entry = await _setup(hass, hass_storage)
    ws = await hass_ws_client(hass)
    data = copy.deepcopy(entry.runtime_data.data)
    data["nodes"][1]["meter"] = "sensor.f1"
    res = await _call(ws, 1, type="powertree/save", data=data)
    assert res["result"]["saved"] is False and res["result"]["errors"]
    assert entry.runtime_data.data["nodes"][1]["meter"] == "sensor.dose"


async def test_patch_nodes_fehler(hass: HomeAssistant, hass_storage, hass_ws_client) -> None:
    entry = await _setup(hass, hass_storage)
    ws = await hass_ws_client(hass)
    res = await _call(ws, 1, type="powertree/patch_nodes", update={"gibtsnicht": {"name": "x"}})
    assert res["error"]["code"] == "not_found"
    res = await _call(ws, 2, type="powertree/patch_nodes", remove=["gibtsnicht"])
    assert res["error"]["code"] == "not_found"
    res = await _call(ws, 3, type="powertree/patch_nodes", add=[{"id": "dose", "parent": "f1"}])
    assert res["error"]["code"] == "invalid"
    res = await _call(ws, 4, type="powertree/patch_nodes", add=[{"parent": "f1"}])
    assert res["error"]["code"] == "invalid"
    # die ID kann über update nicht geändert werden
    res = await _call(ws, 5, type="powertree/patch_nodes", update={"dose": {"id": "neu", "name": "Dose"}})
    assert res["result"]["saved"]
    assert [n["id"] for n in entry.runtime_data.data["nodes"]] == ["f1", "dose"]


async def test_patch_nodes_entfernt_einspeisung_des_kastens(hass: HomeAssistant, hass_storage, hass_ws_client) -> None:
    data = copy.deepcopy(DATA)
    data["cabinets"].append({"id": "uv", "code": "UV", "name": "UV", "feed": "dose"})
    entry = await _setup(hass, hass_storage, data)
    ws = await hass_ws_client(hass)
    res = await _call(ws, 1, type="powertree/patch_nodes", remove=["dose"])
    assert res["result"]["saved"], res
    assert next(c for c in entry.runtime_data.data["cabinets"] if c["id"] == "uv")["feed"] is None


async def test_export_yaml(hass: HomeAssistant, hass_storage, hass_ws_client) -> None:
    entry = await _setup(hass, hass_storage)
    ws = await hass_ws_client(hass)
    res = await _call(ws, 1, type="powertree/export_yaml")
    assert yaml.safe_load(res["result"]["yaml"]) == entry.runtime_data.data


async def test_analyse_ohne_recorder(hass: HomeAssistant, hass_storage, hass_ws_client) -> None:
    await _setup(hass, hass_storage)
    ws = await hass_ws_client(hass)
    res = await _call(ws, 1, type="powertree/analyse", days=7)
    assert res["error"]["code"] == "no_recorder"
    res = await _call(ws, 2, type="powertree/analyse", days=99)
    assert res["error"]["code"] == "invalid_format"
