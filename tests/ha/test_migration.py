"""Übernahme einer Installation aus der Zeit als »Stromnetz« (Domain stromnetz)."""
from unittest.mock import patch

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
