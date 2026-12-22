"""The config, options and reconfigure flows."""

from __future__ import annotations

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.heat_pump_planner.const import DOMAIN

from .conftest import ENTITIES, set_house

pytestmark = pytest.mark.usefixtures("ha")

REQUIRED = {k: ENTITIES[k] for k in ("climate", "power", "indoor", "price")}


async def test_user_flow_creates_entry(hass: HomeAssistant) -> None:
    set_house(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "air"}
    )
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"name": "Garage", **REQUIRED}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Garage"
    assert result["data"] == REQUIRED
    await hass.async_block_till_done()


async def test_same_heat_pump_twice_aborts(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "air"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"name": "Again", **REQUIRED}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_options_flow_saves(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"notify_service": "notify.phone", "max_power_kw": 1.5}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["notify_service"] == "notify.phone"
    assert entry.options["max_power_kw"] == 1.5
    assert entry.options["min_run_minutes"] == 120  # defaults filled in


async def test_reconfigure_changes_entities(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**REQUIRED, "indoor": "sensor.other"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data["indoor"] == "sensor.other"
    assert "plug" not in entry.data
