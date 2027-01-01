"""Übernahme einer Installation aus der Zeit als »Stromnetz« (Domain stromnetz)."""
from unittest.mock import patch

import attr
import pytest

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from test_alarme import DATA


async def test_migration(hass: HomeAssistant, hass_storage) -> None:
    old_data = {**DATA, "settings": {**DATA["settings"], "prefix": "stromnetz_", "name_prefix": "Stromnetz "}}
    hass_storage["stromnetz"] = {"version": 1, "key": "stromnetz", "data": old_data}
    hass.states.async_set("sensor.f1", "100")
    hass.states.async_set("sensor.dose", "50")
    old = MockConfigEntry(domain="stromnetz", title="PowerTree")
    old.add_to_hass(hass)

    dev_reg, ent_reg = dr.async_get(hass), er.async_get(hass)
    main = dev_reg.async_get_or_create(config_entry_id=old.entry_id, identifiers={("stromnetz", old.entry_id)}, name="PowerTree")
    health = ent_reg.async_get_or_create("sensor", "stromnetz", "zaehlerpruefung", config_entry=old, device_id=main.id,
                                         suggested_object_id="stromnetz_zaehlerpruefung")
    rest = ent_reg.async_get_or_create("sensor", "stromnetz", "f1_sonstiges_leistung", config_entry=old,
                                       suggested_object_id="hv_f1_sonstiges_leistung")
    # Platzhalter, den HA für nicht geladene Entitäten schreibt
    hass.states.async_set(rest.entity_id, "unavailable", {"restored": True})
    assert health.entity_id == "sensor.stromnetz_zaehlerpruefung"

    hass.config.components.update({"frontend", "panel_custom"})
    with patch("custom_components.powertree._register_panel"):
        res = await hass.config_entries.flow.async_init("powertree", context={"source": config_entries.SOURCE_USER})
        assert res["type"] is FlowResultType.FORM and res["step_id"] == "migrate"
        res = await hass.config_entries.flow.async_configure(res["flow_id"], {})
        assert res["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()

    new = hass.config_entries.async_entries("powertree")[0]
    assert new.data == {}
    assert not hass.config_entries.async_entries("stromnetz")
    assert hass_storage["powertree"]["data"]["settings"]["prefix"] == "powertree_"
    assert hass_storage["powertree"]["data"]["settings"]["name_prefix"] == "PowerTree "

    # gleiche Entitäten (unique_id) unter der neuen Plattform, nichts doppelt angelegt
    e = ent_reg.async_get("sensor.powertree_zaehlerpruefung")
    assert e and e.platform == "powertree" and e.config_entry_id == new.entry_id and e.unique_id == "zaehlerpruefung"
    r = ent_reg.async_get(rest.entity_id)
    assert r and r.platform == "powertree"
    assert not [x for x in ent_reg.entities.values() if x.platform == "stromnetz"]
    assert not [x for x in ent_reg.entities.values() if x.entity_id.endswith("_2")]
    assert hass.states.get("sensor.powertree_zaehlerpruefung").state == "0"
    dev = dev_reg.async_get(main.id)
    assert dev and dev.identifiers == {("powertree", new.entry_id)} and dev.config_entries == {new.entry_id}
    assert ent_reg.async_get("sensor.powertree_zaehlerpruefung").device_id == main.id


@pytest.mark.parametrize("remembered", [True, False])
async def test_uebernahme_nach_loeschen(hass: HomeAssistant, hass_storage, remembered) -> None:
    """Weg über HACS: alter Eintrag gelöscht (Übergangsstand behält den Speicher), dann PowerTree hinzugefügt."""
    hass.states.async_set("sensor.f1", "100")
    hass.states.async_set("sensor.dose", "50")
    old = MockConfigEntry(domain="stromnetz", title="PowerTree")
    old.add_to_hass(hass)
    old_data = {**DATA, "settings": {**DATA["settings"], "prefix": "stromnetz_", "name_prefix": "Stromnetz "},
                **({"_entry_id": old.entry_id} if remembered else {})}
    hass_storage["stromnetz"] = {"version": 1, "key": "stromnetz", "data": old_data}

    dev_reg, ent_reg = dr.async_get(hass), er.async_get(hass)
    main = dev_reg.async_get_or_create(config_entry_id=old.entry_id, identifiers={("stromnetz", old.entry_id)},
                                       name="PowerTree")
    dev_reg.async_update_device(main.id, name_by_user="Mein Stromnetz")
    health = ent_reg.async_get_or_create("sensor", "stromnetz", "zaehlerpruefung", config_entry=old,
                                         device_id=main.id, suggested_object_id="stromnetz_zaehlerpruefung")
    phase = ent_reg.async_get_or_create("sensor", "stromnetz", "phase_a_leistung", config_entry=old,
                                        suggested_object_id="stromnetz_phase_a_leistung")
    haus = ent_reg.async_get_or_create("sensor", "stromnetz", "haus_leistung", config_entry=old,
                                       suggested_object_id="haus_leistung")
    ent_reg.async_update_entity(haus.entity_id, new_entity_id="sensor.haus_gesamt", name="Haus gesamt",
                                labels={"strom"})

    # fremdes gelöschtes Gerät mit kaputter Kennung (kommt in echten Installationen vor)
    other = MockConfigEntry(domain="other")
    other.add_to_hass(hass)
    odd = dev_reg.async_get_or_create(config_entry_id=other.entry_id, identifiers={("other", "x")})
    dev_reg.async_remove_device(odd.id)
    dev_reg.deleted_devices[odd.id] = attr.evolve(dev_reg.deleted_devices[odd.id], identifiers={("kaputt",)})

    await hass.config_entries.async_remove(old.entry_id)
    await hass.async_block_till_done()
    assert not ent_reg.async_get("sensor.haus_gesamt") and not dev_reg.async_get(main.id)

    hass.config.components.update({"frontend", "panel_custom"})
    with patch("custom_components.powertree._register_panel"):
        res = await hass.config_entries.flow.async_init("powertree", context={"source": config_entries.SOURCE_USER})
        assert res["type"] is FlowResultType.FORM and res["step_id"] == "user"
        res = await hass.config_entries.flow.async_configure(res["flow_id"], {})
        assert res["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
    new = hass.config_entries.async_entries("powertree")[0]

    stored = hass_storage["powertree"]["data"]
    assert stored["settings"]["prefix"] == "powertree_" and "_entry_id" not in stored
    assert [n["id"] for n in stored["nodes"]] == ["f1", "dose"]
    assert "stromnetz" not in hass_storage

    # wiederhergestellt: gleiche Registry-ID, eigene entity_id, Name und Labels
    h = ent_reg.async_get("sensor.haus_gesamt")
    assert h and h.id == haus.id and h.platform == "powertree" and h.name == "Haus gesamt" and h.labels == {"strom"}
    assert hass.states.get("sensor.haus_gesamt") is not None
    z = ent_reg.async_get("sensor.powertree_zaehlerpruefung")
    assert z and z.id == health.id and hass.states.get(z.entity_id).state == "0"
    p = ent_reg.async_get("sensor.powertree_phase_a_leistung")
    assert p and p.id == phase.id
    assert not ent_reg.async_get("sensor.haus_leistung")
    assert not [x for x in ent_reg.entities.values() if x.entity_id.endswith("_2")]
    dev = dev_reg.async_get(main.id)
    assert dev and dev.identifiers == {("powertree", new.entry_id)} and dev.name_by_user == "Mein Stromnetz"
    assert z.device_id == main.id


async def _neu_einrichten(hass: HomeAssistant):
    hass.config.components.update({"frontend", "panel_custom"})
    with patch("custom_components.powertree._register_panel"):
        res = await hass.config_entries.flow.async_init("powertree", context={"source": config_entries.SOURCE_USER})
        res = await hass.config_entries.flow.async_configure(res["flow_id"], {})
        assert res["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
    return hass.config_entries.async_entries("powertree")[0]


async def test_ohne_altbestand_kein_registry_zugriff(hass: HomeAssistant, hass_storage) -> None:
    """Ohne Reste einer Stromnetz-Installation werden HA-Interna (deleted_devices, ab 2027.9 entfernt) nie angefasst."""
    with patch("custom_components.powertree.migrate._adopt_registry") as adopt:
        entry = await _neu_einrichten(hass)
        with patch("custom_components.powertree._register_panel"):
            assert await hass.config_entries.async_reload(entry.entry_id)
            await hass.async_block_till_done()
    adopt.assert_not_called()
    assert "adopt_pending" not in entry.data


async def test_uebernahme_wird_wiederholt(hass: HomeAssistant, hass_storage) -> None:
    """Scheitert die Registry-Übernahme, bleibt sie mit der alten Eintrags-ID offen und läuft beim nächsten Start erneut."""
    old_data = {**DATA, "settings": {**DATA["settings"], "prefix": "stromnetz_", "name_prefix": "Stromnetz "},
                "_entry_id": "ALT"}
    hass_storage["stromnetz"] = {"version": 1, "key": "stromnetz", "data": old_data}
    calls = []

    def adopt(_hass, _entry, old_id):
        calls.append(old_id)
        if len(calls) == 1:
            raise TypeError("interne Struktur geändert")

    with patch("custom_components.powertree.migrate._adopt_registry", side_effect=adopt):
        entry = await _neu_einrichten(hass)
        assert entry.data["adopt_pending"] == {"old_id": "ALT"}
        assert "stromnetz" not in hass_storage  # alter Speicher ist trotzdem übernommen
        with patch("custom_components.powertree._register_panel"):
            assert await hass.config_entries.async_reload(entry.entry_id)
            await hass.async_block_till_done()
            assert "adopt_pending" not in entry.data
            assert await hass.config_entries.async_reload(entry.entry_id)
            await hass.async_block_till_done()
    assert calls == ["ALT", "ALT"]
