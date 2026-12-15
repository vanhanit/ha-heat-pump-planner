"""Setting up, observing, controlling and learning."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_mock_service,
)

from custom_components.heat_pump_planner.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.heat_pump_planner.domain.cop import CopCurve
from custom_components.heat_pump_planner.domain.fit import Row
from custom_components.heat_pump_planner.domain.thermal import ThermalParams, advance

from .conftest import NOW, entity_id, set_house, setup_entry

pytestmark = pytest.mark.usefixtures("ha")


async def turn_on_control(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Turn control on (switch.turn_on itself is mocked in these tests)."""
    await entry.runtime_data.async_set_setting("control", True)
    await hass.async_block_till_done(wait_background_tasks=True)


def mock_services(hass: HomeAssistant) -> dict[str, list]:
    return {
        name: async_mock_service(hass, domain, service)
        for name, (domain, service) in {
            "set_temperature": ("climate", "set_temperature"),
            "set_hvac_mode": ("climate", "set_hvac_mode"),
            "turn_on": ("switch", "turn_on"),
            "turn_off": ("switch", "turn_off"),
        }.items()
    }


async def test_setup_creates_entities_and_unloads(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    set_house(hass)
    await setup_entry(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    for platform, key in (
        ("sensor", "decision"),
        ("sensor", "plan"),
        ("sensor", "heat_loss"),
        ("binary_sensor", "heat_now"),
        ("switch", "control"),
        ("number", "target"),
        ("datetime", "arrival"),
        ("select", "notify_level"),
        ("button", "learn"),
    ):
        assert hass.states.get(entity_id(hass, entry, platform, key)) is not None
    plan = hass.states.get(entity_id(hass, entry, "sensor", "plan"))
    assert plan.attributes["hours"] >= 13  # the rest of today
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_observe_mode_never_switches(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    set_house(hass, indoor=6.0)  # under the minimum: would heat
    await setup_entry(hass, entry)
    calls = mock_services(hass)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    decision = hass.states.get(entity_id(hass, entry, "sensor", "decision"))
    assert decision.attributes["action"] == "heat"
    assert decision.attributes["observing"] is True
    assert not any(calls.values())


async def test_control_starts_the_heat_pump(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    set_house(hass, indoor=6.0, plug="off", power=600.0)
    await setup_entry(hass, entry)
    calls = mock_services(hass)
    await turn_on_control(hass, entry)
    assert [c.data["entity_id"] for c in calls["turn_on"]] == ["switch.ac"]
    start = calls["set_temperature"][0].data
    assert start["hvac_mode"] == "heat"
    assert start["temperature"] >= 16


async def test_failed_start_turns_everything_off(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    set_house(hass, indoor=6.0, power=2.0)  # the power never rises
    await setup_entry(hass, entry)
    calls = mock_services(hass)
    await turn_on_control(hass, entry)
    assert len(calls["set_temperature"]) == 2  # two attempts
    assert calls["set_hvac_mode"][-1].data["hvac_mode"] == "off"
    assert calls["turn_off"][-1].data["entity_id"] == "switch.ac"


async def test_control_stops_when_expensive_and_warm(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """The case the YAML got wrong: warm, expensive now, cheap later."""
    prices = [5.0] * 10 + [40.0] * 6 + [2.0] * 32
    set_house(hass, indoor=15.0, climate="heat", power=900.0, prices=prices)
    await setup_entry(hass, entry)
    calls = mock_services(hass)
    coordinator = entry.runtime_data
    coordinator.store.memory.last_change = NOW - timedelta(hours=3)
    await turn_on_control(hass, entry)
    decision = hass.states.get(entity_id(hass, entry, "sensor", "decision"))
    assert decision.attributes["action"] == "off", decision.state
    assert calls["set_hvac_mode"][-1].data["hvac_mode"] == "off"


def _history(params: ThermalParams) -> list[Row]:
    """Two days of 5-minute rows from a known building, heated every other 3 h."""
    cop = CopCurve()
    rows, air, mass = [], 10.0, 10.0
    start = NOW - timedelta(days=2)
    for n in range(2 * 24 * 12):
        moment = start + timedelta(minutes=5 * n)
        outdoor = -5.0 + 4.0 * ((n // 36) % 2)
        power = 1.2 if (n // 36) % 2 == 0 else 0.0
        rows.append(Row(moment, air, outdoor, power))
        air, mass = advance(params, air, mass, outdoor, power * cop(outdoor), 5 / 60)
        air, mass = float(air), float(mass)
    return rows


async def test_learning_from_history(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    set_house(hass)
    await setup_entry(hass, entry)
    truth = ThermalParams(0.8, 5.0, 0.06, 0.6)
    with patch(
        "custom_components.heat_pump_planner.coordinator.async_history_rows",
        return_value=_history(truth),
    ):
        await hass.services.async_call(
            "button",
            "press",
            {"entity_id": entity_id(hass, entry, "button", "learn")},
            blocking=True,
        )
        await hass.async_block_till_done()
    memory = entry.runtime_data.store.memory
    assert memory.fit.accepted, memory.fit
    assert memory.fit.rmse is not None
    assert memory.fit.rmse < 0.2
    assert memory.params.loss == pytest.approx(truth.loss, rel=0.25)


async def test_diagnostics(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    set_house(hass)
    await setup_entry(hass, entry)
    data = await async_get_config_entry_diagnostics(hass, entry)
    assert data["entities"]["climate"] == "climate.garage_ac"
    assert data["decision"]["observing"] is True
    assert data["plan"]


async def test_settings_survive_a_restart(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    set_house(hass)
    await setup_entry(hass, entry)
    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": entity_id(hass, entry, "number", "target"), "value": 15},
        blocking=True,
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    target = hass.states.get(entity_id(hass, entry, "number", "target"))
    assert float(target.state) == 15


async def test_plans_as_soon_as_the_indoor_sensor_reports(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """After a restart the sensor is unknown for a while."""
    set_house(hass)
    hass.states.async_set("sensor.loft_temperature", "unknown")
    await setup_entry(hass, entry)
    plan = entity_id(hass, entry, "sensor", "plan")
    assert hass.states.get(plan).state == "unknown"
    heat_now = entity_id(hass, entry, "binary_sensor", "heat_now")
    assert hass.states.get(heat_now).state == "unknown"  # not "off"
    hass.states.async_set("sensor.loft_temperature", "12.3")
    await hass.async_block_till_done()
    assert hass.states.get(plan).state != "unknown"


async def test_last_value_is_used_until_it_is_too_old(
    hass: HomeAssistant, entry: MockConfigEntry, freezer: Any
) -> None:
    """A battery sensor is unknown after a restart until it reports."""
    set_house(hass, indoor=12.3)
    await setup_entry(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)

    freezer.tick(timedelta(minutes=30))
    hass.states.async_set("sensor.loft_temperature", "unknown")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    decision = hass.states.get(entity_id(hass, entry, "sensor", "decision"))
    assert decision.attributes["remembered_sensors"] == ["sensor.loft_temperature"]
    assert hass.states.get(entity_id(hass, entry, "sensor", "plan")).state != (
        "unknown"
    )

    freezer.tick(timedelta(minutes=61))  # 91 min: older than the 90 allowed
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    decision = hass.states.get(entity_id(hass, entry, "sensor", "decision"))
    assert decision.attributes["remembered_sensors"] == []
    assert decision.attributes["reason"] == "sensor_error"


async def test_plan_rows_for_charts(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    set_house(hass, outdoor=-5.0)
    await setup_entry(hass, entry)
    rows = hass.states.get(entity_id(hass, entry, "sensor", "plan")).attributes["plan"]
    first = rows[0]
    assert len(first) == 10
    assert first[4] == 5.0  # c/kWh
    assert first[7] == -5.0  # outdoor
    assert first[9] >= 0  # electricity kWh


async def test_no_commands_while_the_heat_pump_is_unknown(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """After a restart the heat pump's state loads later than the planner."""
    set_house(hass, indoor=6.0, power=600.0)
    hass.states.async_set("climate.garage_ac", "unavailable")
    await setup_entry(hass, entry)
    calls = mock_services(hass)
    await turn_on_control(hass, entry)
    assert not any(calls.values())
