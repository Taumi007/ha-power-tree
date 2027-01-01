"""normalize() und Shelly-Kanal-Erkennung."""
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.powertree.model import empty, normalize
from custom_components.powertree.shelly import _channel, shelly_devices


def test_normalize_ergaenzt_und_aendert_eingabe_nicht() -> None:
    raw = {"settings": {"prefix": "x_", "colors": {}, "alerts": None},
           "cabinets": [{"id": "hv"}], "modules": [{"id": "f1"}],
           "nodes": [{"id": "a", "parent": "grid", "kind": "breaker"}]}
    before = repr(raw)
    d = normalize(raw)
    assert repr(raw) == before
    assert d["settings"]["prefix"] == "x_" and d["settings"]["write_interval"] == 30
    assert d["settings"]["colors"] == empty()["settings"]["colors"]
    assert isinstance(d["settings"]["alerts"], dict) and "enabled" in d["settings"]["alerts"]
    assert set(d["grid"]["phases"]) == {"A", "B", "C"}
    assert d["cabinets"][0]["rows"] == 4 and d["cabinets"][0]["feed"] is None
    assert d["modules"][0]["type"] == "breaker" and d["modules"][0]["width"] == 1
    n = d["nodes"][0]
    assert n["feed_in"] is False and n["collapsed"] is False and n["limit"] is None
    assert normalize(d) == d  # idempotent


def test_normalize_laufnummern() -> None:
    d = normalize({"nodes": [
        {"id": "f1", "parent": "grid", "kind": "breaker", "module": "f1"},   # Modul: keine Laufnummer
        {"id": "s1", "parent": "f1", "kind": "outlet", "seq": 3},            # bleibt
        {"id": "s2", "parent": "f1", "kind": "outlet"},
        {"id": "s3", "parent": "f1", "kind": "outlet"},
        {"id": "t1", "parent": "s1", "kind": "outlet"},                      # anderer Elternknoten
    ]})
    seq = {n["id"]: n["seq"] for n in d["nodes"]}
    assert seq == {"f1": None, "s1": 3, "s2": 4, "s3": 5, "t1": 1}


def test_channel() -> None:
    assert _channel("D48AFC78CF98-switch:1-power") == ("switch", 1, "power")
    assert _channel("D48AFC78CF98-switch:0") == ("switch", 0, "")
    assert _channel("AA-em:0-b_act_power") == ("em", 1, "act_power")  # 3EM Phase B → Kanal 1
    assert _channel("AA-em1:1-act_power") == ("em1", 1, "act_power")
    assert _channel("AA-pm1:0-power") == ("pm1", 0, "power")
    assert _channel("AA-sys-uptime") is None and _channel(None) is None


async def test_shelly_devices(hass: HomeAssistant) -> None:
    shelly = MockConfigEntry(domain="shelly", title="Pro 2PM")
    shelly.add_to_hass(hass)
    dev_reg, ent_reg = dr.async_get(hass), er.async_get(hass)
    root = dev_reg.async_get_or_create(config_entry_id=shelly.entry_id, identifiers={("shelly", "BB")},
                                       name="Pro 2PM", model="Pro 2PM")
    ch1 = dev_reg.async_get_or_create(config_entry_id=shelly.entry_id, identifiers={("shelly", "BB-1")},
                                      name="Kanal 1", via_device=("shelly", "BB"))
    dev_reg.async_update_device(ch1.id, name_by_user="Licht Gang")

    def ent(domain, uid, dev, device_class=None, **kw):
        return ent_reg.async_get_or_create(domain, "shelly", uid, device_id=dev.id,
                                           original_device_class=device_class, **kw)

    s0 = ent("switch", "BB-switch:0", root)
    ent("sensor", "BB-switch:0-power_light", root, "power")     # unscharfe Kennung …
    p0 = ent("sensor", "BB-switch:0-power", root, "power")      # … die genaue gewinnt
    s1 = ent("switch", "BB-switch:1", ch1)
    p1 = ent("sensor", "BB-switch:1-power", ch1, "power")
    ent("sensor", "BB-switch:1-voltage", ch1, "voltage")
    ent("sensor", "BB-switch:2-power", root, "power", disabled_by=er.RegistryEntryDisabler.USER)
    ent("sensor", "BB-sys-uptime", root)

    # fremdes Gerät ohne Shelly-Eintrag wird ignoriert
    other = MockConfigEntry(domain="other")
    other.add_to_hass(hass)
    dev_reg.async_get_or_create(config_entry_id=other.entry_id, identifiers={("other", "x")})

    [info] = shelly_devices(hass)
    assert info["device_id"] == root.id and info["model"] == "Pro 2PM"
    assert info["channels"] == [
        {"index": 0, "name": None, "switch": s0.entity_id, "power": p0.entity_id, "kind": "relay"},
        {"index": 1, "name": "Licht Gang", "switch": s1.entity_id, "power": p1.entity_id, "kind": "relay"},
    ]
    assert not any("switch_2" in e or e.endswith("2_power") for e in info["entities"])


async def test_shelly_3em_phasen(hass: HomeAssistant) -> None:
    shelly = MockConfigEntry(domain="shelly", title="Pro 3EM")
    shelly.add_to_hass(hass)
    dev = dr.async_get(hass).async_get_or_create(config_entry_id=shelly.entry_id, identifiers={("shelly", "CC")},
                                                 name="Pro 3EM", model="Pro 3EM")
    ent_reg = er.async_get(hass)
    ids = [ent_reg.async_get_or_create("sensor", "shelly", f"CC-em:0-{p}_act_power", device_id=dev.id,
                                       original_device_class="power").entity_id for p in "abc"]
    [info] = shelly_devices(hass)
    assert [(c["index"], c["power"], c["kind"]) for c in info["channels"]] == [
        (0, ids[0], "meter"), (1, ids[1], "meter"), (2, ids[2], "meter")]
