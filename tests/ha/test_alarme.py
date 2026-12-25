"""Integrationstest: Fehlbetrag am Sonstiges-Sensor, Überlast-Meldung, stromnetz/patch_nodes.

    uv venv && uv pip install pytest-homeassistant-custom-component
    pytest tests/ha
"""
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_capture_events

DATA = {
    "version": 1,
    "settings": {"prefix": "stromnetz_", "write_interval": 0,
                 "alerts": {"enabled": True, "delay": 0, "negative": True, "tolerance": 10}},
    "grid": {"name": "Netz", "pot": None, "phases": {}},
    "pots": {"haus": {"name": "Haus", "floor": None}},
    "cabinets": [{"id": "hv", "code": "HV", "name": "HV"}],
    "modules": [{"id": "f1", "cabinet": "hv", "row": 0, "slot": 0, "type": "breaker", "label": "F1", "rating": 10}],
    "nodes": [
        {"id": "f1", "parent": "grid", "kind": "breaker", "module": "f1", "channel": 1, "phase": "A",
         "meter": "sensor.f1", "area": "haus"},
        {"id": "dose", "parent": "f1", "kind": "outlet", "meter": "sensor.dose", "limit": 500},
    ],
}


async def _setup(hass: HomeAssistant, hass_storage):
    hass_storage["stromnetz"] = {"version": 1, "key": "stromnetz", "data": DATA}
    hass.states.async_set("sensor.f1", "100")
    hass.states.async_set("sensor.dose", "50")
    entry = MockConfigEntry(domain="stromnetz", title="Stromnetz")
    entry.add_to_hass(hass)
    # Panel braucht das echte Frontend-Paket, das im Test fehlt
    hass.config.components.update({"frontend", "panel_custom"})
    with patch("custom_components.stromnetz._register_panel"):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry


def _rest(hass):
    return next(s for s in hass.states.async_all("sensor") if s.attributes.get("rolle") == "rest"
                and s.attributes.get("knoten") == "f1")


async def test_fehlbetrag_und_ueberlast(hass: HomeAssistant, hass_storage) -> None:
    await _setup(hass, hass_storage)
    events = async_capture_events(hass, "stromnetz_alarm")
    assert float(_rest(hass).state) == 50.0
    assert "fehlbetrag" not in _rest(hass).attributes

    # Kind misst mehr als der Zähler darüber → Sonstiges 0, Fehlbetrag als Attribut, Meldung
    hass.states.async_set("sensor.dose", "180")
    await hass.async_block_till_done()
    rest = _rest(hass)
    assert float(rest.state) == 0.0
    assert rest.attributes["fehlbetrag"] == 80
    assert any(e.data["art"] == "negativ" and e.data["aktiv"] for e in events)

    # 5 W unter der Toleranz: kein Fehlbetrag mehr, Meldung erledigt
    hass.states.async_set("sensor.dose", "105")
    await hass.async_block_till_done()
    assert "fehlbetrag" not in _rest(hass).attributes
    assert any(e.data["art"] == "negativ" and not e.data["aktiv"] for e in events)

    # Steckdose über ihrer eigenen Grenze (500 W), Sicherung über 10 A × 230 V
    hass.states.async_set("sensor.dose", "600")
    hass.states.async_set("sensor.f1", "2400")
    await hass.async_block_till_done()
    over = {e.data["knoten"] for e in events if e.data["art"] == "ueberlast" and e.data["aktiv"]}
    assert over == {"dose", "f1"}
    hass.states.async_set("sensor.f1", "1000")
    await hass.async_block_till_done()
    assert any(e.data["knoten"] == "f1" and e.data["art"] == "ueberlast" and not e.data["aktiv"] for e in events)


async def test_patch_nodes(hass: HomeAssistant, hass_storage, hass_ws_client) -> None:
    await _setup(hass, hass_storage)
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": "stromnetz/patch_nodes",
                        "add": [{"id": "lampe", "parent": "dose", "kind": "appliance", "meter": "sensor.lampe"}],
                        "update": {"dose": {"name": "Steckdose Nord"}}})
    res = await ws.receive_json()
    assert res["success"], res
    assert res["result"]["saved"] and not res["result"]["errors"]
    assert "data" not in res["result"]
    await hass.async_block_till_done()
    await ws.send_json({"id": 2, "type": "stromnetz/patch_nodes", "remove": ["dose"]})
    res = await ws.receive_json()
    assert res["success"], res
    assert res["result"]["saved"]
    await ws.send_json({"id": 3, "type": "stromnetz/get"})
    res = await ws.receive_json()
    nodes = {n["id"]: n for n in res["result"]["data"]["nodes"]}
    assert "dose" not in nodes and nodes["lampe"]["parent"] == "f1"
    assert res["result"]["limits"]["f1"]["limit"] == 2300
    # Fehler: doppelter Zähler wird nicht gespeichert
    await ws.send_json({"id": 4, "type": "stromnetz/patch_nodes",
                        "add": [{"id": "x", "parent": "f1", "kind": "appliance", "meter": "sensor.lampe"}]})
    res = await ws.receive_json()
    assert res["result"]["saved"] is False and res["result"]["errors"]


async def test_shelly_eigenverbrauch(hass: HomeAssistant, hass_storage) -> None:
    """Eigenverbrauch eines Shelly Plug geht vom Sonstiges des Stromkreises darüber ab."""
    from homeassistant.helpers import device_registry as dr, entity_registry as er

    shelly = MockConfigEntry(domain="shelly", title="Plug")
    shelly.add_to_hass(hass)
    dev = dr.async_get(hass).async_get_or_create(config_entry_id=shelly.entry_id, identifiers={("shelly", "AA")}, name="Plug")
    ent_reg = er.async_get(hass)
    meter = ent_reg.async_get_or_create("sensor", "shelly", "AA-switch:0-power", device_id=dev.id, suggested_object_id="dose")
    sm = MockConfigEntry(domain="shelly_manager", title="SM")
    sm.add_to_hass(hass)
    eigen = ent_reg.async_get_or_create("sensor", "shelly_manager", "AA-self_consumption", device_id=dev.id,
                                        translation_key="self_consumption", suggested_object_id="plug_eigenverbrauch")
    assert meter.entity_id == "sensor.dose"
    hass.states.async_set(eigen.entity_id, "1.5")
    await _setup(hass, hass_storage)
    rest = _rest(hass)
    assert rest.attributes["eigenverbrauch"] == [eigen.entity_id]
    assert float(rest.state) == 48.5  # 100 − 50 (Dose) − 1,5 (Eigenverbrauch)
    # Shelly Manager benennt den Sensor um: PowerTree lädt neu und nimmt den neuen Namen
    from datetime import timedelta
    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    ent_reg.async_update_entity(eigen.entity_id, new_entity_id="sensor.plug_neu_eigenverbrauch")
    hass.states.async_set("sensor.plug_neu_eigenverbrauch", "2")
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=20))
    await hass.async_block_till_done()
    assert _rest(hass).attributes["eigenverbrauch"] == ["sensor.plug_neu_eigenverbrauch"]


async def test_zaehlerpruefung(hass: HomeAssistant, hass_storage) -> None:
    """Zähler offline oder 0 W bei messenden Kindern → Sensor Zählerprüfung, Ereignis, Benachrichtigung."""
    import copy

    global DATA
    saved = DATA
    DATA = copy.deepcopy(saved)
    DATA["settings"]["alerts"]["health_delay"] = 0
    try:
        await _setup(hass, hass_storage)
    finally:
        DATA = saved
    events = async_capture_events(hass, "stromnetz_alarm")
    health = hass.states.get("sensor.stromnetz_zaehlerpruefung")
    assert health.state == "0" and health.attributes["geprueft"] == 2

    # Zähler der Sicherung zeigt 0 W, die Steckdose darunter 50 W
    hass.states.async_set("sensor.f1", "0")
    await hass.async_block_till_done()
    health = hass.states.get("sensor.stromnetz_zaehlerpruefung")
    assert health.state == "1"
    assert health.attributes["probleme"][0] | {"seit": None} == {
        "zaehler": "sensor.f1", "knoten": "f1", "name": "f1", "adresse": "HV-F1", "fehler": "null",
        "text": "zeigt 0 W, darunter wird gemessen", "seit": None, "darunter": 50}
    assert any(e.data["art"] == "zaehler" and e.data["fehler"] == "null" and e.data["aktiv"] for e in events)

    # Steckdose offline, Sicherung misst wieder
    hass.states.async_set("sensor.f1", "60")
    hass.states.async_set("sensor.dose", "unavailable")
    await hass.async_block_till_done()
    probs = hass.states.get("sensor.stromnetz_zaehlerpruefung").attributes["probleme"]
    assert [(p["zaehler"], p["fehler"]) for p in probs] == [("sensor.dose", "offline")]

    hass.states.async_set("sensor.dose", "20")
    await hass.async_block_till_done()
    assert hass.states.get("sensor.stromnetz_zaehlerpruefung").state == "0"
    assert any(e.data["art"] == "zaehler" and e.data["zaehler"] == "sensor.dose" and not e.data["aktiv"] for e in events)


async def test_sicherung_ausgeloest(hass: HomeAssistant, hass_storage) -> None:
    """Alle Geräte hinter F1 offline → eine Meldung »ausgelöst«, die Zähler darunter nicht einzeln."""
    import copy

    global DATA
    saved = DATA
    DATA = copy.deepcopy(saved)
    DATA["settings"]["alerts"]["health_delay"] = 0
    DATA["nodes"].append({"id": "lampe", "parent": "f1", "kind": "appliance", "switch": "switch.lampe"})
    hass.states.async_set("switch.lampe", "on")
    try:
        await _setup(hass, hass_storage)
    finally:
        DATA = saved
    events = async_capture_events(hass, "stromnetz_alarm")
    assert hass.states.get("sensor.stromnetz_zaehlerpruefung").attributes["sicherungen"] == 1

    hass.states.async_set("sensor.dose", "unavailable")
    hass.states.async_set("switch.lampe", "unavailable")
    await hass.async_block_till_done()
    probs = hass.states.get("sensor.stromnetz_zaehlerpruefung").attributes["probleme"]
    assert [(p["knoten"], p["fehler"]) for p in probs] == [("f1", "ausgeloest")]
    assert any(e.data["art"] == "ausgeloest" and e.data["aktiv"] for e in events)

    hass.states.async_set("switch.lampe", "on")
    await hass.async_block_till_done()
    probs = hass.states.get("sensor.stromnetz_zaehlerpruefung").attributes["probleme"]
    assert [(p["knoten"], p["fehler"]) for p in probs] == [("dose", "offline")]


async def test_wartezeit(hass: HomeAssistant, hass_storage) -> None:
    """Mit Wartezeit: Meldungen kommen nach Ablauf des Timers (in der Event-Schleife, nicht in einem Thread)."""
    import copy
    from datetime import timedelta

    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    global DATA
    saved = DATA
    DATA = copy.deepcopy(saved)
    DATA["settings"]["alerts"] |= {"health_delay": 1, "delay": 60}
    try:
        await _setup(hass, hass_storage)
    finally:
        DATA = saved
    events = async_capture_events(hass, "stromnetz_alarm")

    hass.states.async_set("sensor.f1", "0")
    hass.states.async_set("sensor.dose", "600")  # über der Grenze von 500 W
    await hass.async_block_till_done()
    assert hass.states.get("sensor.stromnetz_zaehlerpruefung").state == "0"
    assert not events

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get("sensor.stromnetz_zaehlerpruefung").state == "1"
    arten = {e.data["art"] for e in events if e.data["aktiv"]}
    assert {"zaehler", "ueberlast"} <= arten
