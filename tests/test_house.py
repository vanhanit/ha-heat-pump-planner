"""A house with a tank: planning, shifting thermostats and giving them back."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.heat_pump_planner.const import DOMAIN
from custom_components.heat_pump_planner.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.heat_pump_planner.domain.fit import Row

from .conftest import NOW, entity_id, price_attributes, setup_entry

pytestmark = pytest.mark.usefixtures("ha")

LIVING, KITCHEN = "climate.living", "climate.kitchen"
TANK_NUMBER = "number.tank_setpoint"
DATA = {
    "thermostats": [LIVING, KITCHEN],
    "rooms": ["sensor.living", "sensor.kitchen"],
    "tank_temperature": "sensor.tank",
    "outdoor": "sensor.outdoor",
    "price": "sensor.price",
    "power": "sensor.hp_power",
    "tank_setpoint": TANK_NUMBER,
}
# Now is 10:02: cheap until 14, dear for five hours, then cheap again.
BEFORE_PEAK = [5.0] * 14 + [60.0] * 5 + [5.0] * 29
IN_PEAK = [5.0] * 10 + [60.0] * 5 + [5.0] * 33


def thermostat(hass: HomeAssistant, entity: str, setpoint: float) -> None:
    hass.states.async_set(
        entity,
        "heat",
        {"temperature": setpoint, "target_temp_step": 0.5, "min_temp": 5},
    )


def set_states(hass: HomeAssistant, prices: list[float], tank: str = "50") -> None:
    thermostat(hass, LIVING, 22.5)
    thermostat(hass, KITCHEN, 21.5)
    hass.states.async_set("sensor.living", "22.2")
    hass.states.async_set("sensor.kitchen", "21.8")
    hass.states.async_set("sensor.tank", tank)
    hass.states.async_set("sensor.outdoor", "0")
    hass.states.async_set("sensor.hp_power", "800", {"unit_of_measurement": "W"})
    hass.states.async_set(TANK_NUMBER, "48", {"min": 20, "max": 52, "step": 0.5})
    hass.states.async_set("sensor.price", "5", price_attributes(prices))


@pytest.fixture
def house() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN, title="House", data={"kind": "house", **DATA}, unique_id="h"
    )


@pytest.fixture
async def calls(hass: HomeAssistant) -> list[tuple[str, float]]:
    """Commands sent; the entities obey."""
    sent: list[tuple[str, float]] = []

    async def climate(call: ServiceCall) -> None:
        sent.append((call.data["entity_id"], call.data["temperature"]))
        thermostat(hass, *sent[-1])

    async def number(call: ServiceCall) -> None:
        sent.append((call.data["entity_id"], call.data["value"]))
        old = hass.states.get(call.data["entity_id"])
        assert old
        hass.states.async_set(
            call.data["entity_id"], str(call.data["value"]), old.attributes
        )

    # Set up first: the integration's own numbers would bring the real service.
    await async_setup_component(hass, "number", {})
    hass.services.async_register("climate", "set_temperature", climate)
    hass.services.async_register("number", "set_value", number)
    return sent


async def refresh(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)


async def switch(
    hass: HomeAssistant, entry: MockConfigEntry, key: str, value: Any
) -> None:
    await entry.runtime_data.async_set_setting(key, value)
    await refresh(hass, entry)


async def test_observes_until_switched_on(
    hass: HomeAssistant, house: MockConfigEntry, calls: list[Any]
) -> None:
    set_states(hass, IN_PEAK)
    await setup_entry(hass, house)
    await refresh(hass, house)
    assert calls == []
    plan = hass.states.get(entity_id(hass, house, "sensor", "plan"))
    assert plan
    assert len(plan.attributes["plan"]) >= 13
    assert plan.attributes["target"] == 22.0
    for key in ("tank_target", "room_offset", "cop", "heat_price", "planned_cost"):
        state = hass.states.get(entity_id(hass, house, "sensor", key))
        assert state
        assert state.state not in ("unknown", "unavailable"), key
    diagnostics = await async_get_config_entry_diagnostics(hass, house)
    assert diagnostics["plan"]
    assert await hass.config_entries.async_unload(house.entry_id)
    assert house.state is ConfigEntryState.NOT_LOADED


async def test_rooms_are_lowered_in_a_peak_and_given_back(
    hass: HomeAssistant, house: MockConfigEntry, calls: list[Any]
) -> None:
    set_states(hass, IN_PEAK)
    await setup_entry(hass, house)
    await switch(hass, house, "control_rooms", True)
    assert sorted(calls) == [(KITCHEN, 21.0), (LIVING, 22.0)]
    calls.clear()
    await refresh(hass, house)
    assert calls == []
    assert house.runtime_data.data.target == 22.0  # not dragged along
    await switch(hass, house, "control_rooms", False)
    assert sorted(calls) == [(KITCHEN, 21.5), (LIVING, 22.5)]
    await refresh(hass, house)
    assert house.runtime_data.store.memory.thermostats == {}


async def test_rooms_go_back_when_a_sensor_is_lost(
    hass: HomeAssistant, house: MockConfigEntry, calls: list[Any], freezer: Any
) -> None:
    set_states(hass, IN_PEAK)
    await setup_entry(hass, house)
    await switch(hass, house, "control_rooms", True)
    calls.clear()
    hass.states.async_set("sensor.tank", "unavailable")
    freezer.move_to(NOW + timedelta(hours=3))
    await refresh(hass, house)
    assert sorted(calls) == [(KITCHEN, 21.5), (LIVING, 22.5)]


async def test_a_user_change_becomes_the_new_setpoint(
    hass: HomeAssistant, house: MockConfigEntry, calls: list[Any]
) -> None:
    set_states(hass, IN_PEAK)
    await setup_entry(hass, house)
    await switch(hass, house, "control_rooms", True)
    await refresh(hass, house)
    calls.clear()
    thermostat(hass, LIVING, 23.5)
    await refresh(hass, house)
    assert calls == []
    await switch(hass, house, "control_rooms", False)
    assert calls == [(KITCHEN, 21.5)]


async def test_removing_the_house_restores_the_thermostats(
    hass: HomeAssistant, house: MockConfigEntry, calls: list[Any]
) -> None:
    set_states(hass, IN_PEAK)
    await setup_entry(hass, house)
    await switch(hass, house, "control_rooms", True)
    calls.clear()
    await hass.config_entries.async_remove(house.entry_id)
    await hass.async_block_till_done()
    assert sorted(calls) == [(KITCHEN, 21.5), (LIVING, 22.5)]


async def test_tank_is_charged_before_a_peak_within_the_numbers_range(
    hass: HomeAssistant, house: MockConfigEntry, calls: list[Any], freezer: Any
) -> None:
    set_states(hass, BEFORE_PEAK)
    await setup_entry(hass, house)
    freezer.move_to(NOW + timedelta(hours=3))  # the hour before the peak
    await switch(hass, house, "control_tank", True)
    assert calls == [(TANK_NUMBER, 52.0)]  # wants 53, the number allows 52
    freezer.move_to(NOW + timedelta(hours=4))  # in the peak
    await refresh(hass, house)
    assert calls[-1] == (TANK_NUMBER, 48.0)


async def test_the_strategy_is_handed_over_and_cleared(
    hass: HomeAssistant, calls: list[Any], freezer: Any
) -> None:
    sent: list[dict[str, Any]] = []

    async def strategy(call: ServiceCall) -> None:
        sent.append(dict(call.data))

    hass.services.async_register("esphome", "hp_set_strategy", strategy)
    data = {k: v for k, v in DATA.items() if k != "tank_setpoint"}
    data["tank_action"] = "esphome.hp_set_strategy"
    house = MockConfigEntry(
        domain=DOMAIN, title="House", data={"kind": "house", **data}, unique_id="s"
    )
    set_states(hass, BEFORE_PEAK)
    await setup_entry(hass, house)
    assert sent == []
    await switch(hass, house, "control_tank", True)
    await refresh(hass, house)
    assert len(sent) == 1
    assert sent[0]["start"] == int(NOW.replace(minute=0).timestamp())
    assert sent[0]["step_minutes"] == 60
    targets = sent[0]["targets"]
    assert targets[3] == 53.0  # 13:00, before the peak
    assert 0.0 in targets[4:9]  # rests in it
    freezer.move_to(NOW + timedelta(minutes=20))
    await refresh(hass, house)
    assert len(sent) == 2
    hass.states.async_set("sensor.tank", "unavailable")
    freezer.move_to(NOW + timedelta(hours=4))
    await refresh(hass, house)
    assert len(sent) == 2  # no plan: the controller keeps what it has
    await switch(hass, house, "control_tank", False)
    assert sent[-1]["targets"] == []


async def test_learns_from_history(hass: HomeAssistant, house: MockConfigEntry) -> None:
    set_states(hass, IN_PEAK)
    await setup_entry(hass, house)
    start = dt_util.utcnow() - timedelta(days=2)
    rows = [
        Row(start + timedelta(minutes=5 * i), 22.0 + 0.1 * (i // 40 % 2), 0.0, 0.8)
        for i in range(400)
    ]
    with patch(
        "custom_components.heat_pump_planner.house.async_history_rows",
        return_value=rows,
    ) as history:
        await house.runtime_data.async_fit()
    assert history.call_args.args[1] == DATA["rooms"]
    fit = house.runtime_data.store.memory.fit
    assert fit.accepted, fit.message
    assert fit.rmse is not None
    assert fit.rmse < 0.3


async def test_house_flow_options_and_reconfigure(
    hass: HomeAssistant, calls: list[Any]
) -> None:
    set_states(hass, IN_PEAK)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "house"}
    )
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"name": "House", **DATA}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {"kind": "house", **DATA}
    await hass.async_block_till_done()
    entry = result["result"]
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["step_id"] == "house"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"tank_litres": 300}
    )
    assert entry.options["tank_litres"] == 300
    await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={
            "source": config_entries.SOURCE_RECONFIGURE,
            "entry_id": entry.entry_id,
        },
    )
    assert result["step_id"] == "reconfigure_house"
    data = {k: v for k, v in DATA.items() if k != "tank_setpoint"}
    await hass.config_entries.flow.async_configure(result["flow_id"], data)
    assert entry.data == {"kind": "house", **data}
    await hass.async_block_till_done()
