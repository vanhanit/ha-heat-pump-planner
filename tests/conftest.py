"""Shared fixtures: a garage with a heat pump, prices and a frozen clock."""

from __future__ import annotations

from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.heat_pump_planner.const import DOMAIN

pytest_plugins = ["pytest_homeassistant_custom_component"]

NOW = datetime(2026, 12, 15, 10, 2, tzinfo=UTC)

ENTITIES = {
    "climate": "climate.garage_ac",
    "plug": "switch.ac",
    "power": "sensor.ac_power",
    "fan": "switch.fan",
    "indoor": "sensor.loft_temperature",
    "indoor_humidity": "sensor.loft_humidity",
    "outdoor": "sensor.outdoor_temperature",
    "weather": "weather.home",
    "price": "sensor.price",
}


def price_attributes(
    cents: list[float], start: datetime | None = None
) -> dict[str, Any]:
    """A Nord Pool style price sensor in c/kWh, one price per hour."""
    first = start or NOW.replace(hour=0, minute=0)
    rows = [
        {
            "start": (first + timedelta(hours=n)).isoformat(),
            "end": (first + timedelta(hours=n + 1)).isoformat(),
            "value": value,
        }
        for n, value in enumerate(cents)
    ]
    return {"unit_of_measurement": "c/kWh", "raw_today": rows, "raw_tomorrow": []}


def set_house(
    hass: HomeAssistant,
    *,
    indoor: float = 10.0,
    outdoor: float = -5.0,
    power: float = 2.0,
    climate: str = "off",
    plug: str = "on",
    prices: list[float] | None = None,
) -> None:
    """Set the states the planner reads."""
    hass.states.async_set(
        ENTITIES["climate"],
        climate,
        {
            "hvac_modes": ["off", "heat_cool", "cool", "heat"],
            "min_temp": 16,
            "max_temp": 30,
            "target_temp_step": 1,
            "temperature": 16,
        },
    )
    hass.states.async_set(ENTITIES["plug"], plug)
    hass.states.async_set(ENTITIES["fan"], "off")
    hass.states.async_set(ENTITIES["power"], str(power), {"unit_of_measurement": "W"})
    hass.states.async_set(ENTITIES["indoor"], str(indoor))
    hass.states.async_set(ENTITIES["indoor_humidity"], "60")
    hass.states.async_set(ENTITIES["outdoor"], str(outdoor))
    hass.states.async_set(ENTITIES["weather"], "cloudy", {"temperature": outdoor})
    hass.states.async_set(
        ENTITIES["price"], "5", price_attributes(prices or [5.0] * 48)
    )


@pytest.fixture
def ha(recorder_mock: Any, enable_custom_integrations: None, freezer: Any) -> None:
    """The recorder, custom integrations and a frozen clock."""
    freezer.move_to(NOW)


@pytest.fixture(autouse=True)
def no_waiting() -> Generator[None]:
    """The heat pump answers at once in tests."""
    with (
        patch("custom_components.heat_pump_planner.controller.PLUG_BOOT_S", 0),
        patch("custom_components.heat_pump_planner.controller.START_WAIT_S", 0),
        patch("custom_components.heat_pump_planner.controller.RETRY_PAUSE_S", 0),
        patch("custom_components.heat_pump_planner.controller.POLL_S", 0),
    ):
        yield


@pytest.fixture
def entry() -> MockConfigEntry:
    """A config entry for the garage."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Smart värme",
        data=dict(ENTITIES),
        unique_id=ENTITIES["climate"],
    )


async def setup_entry(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Add the entry and wait until it is set up."""
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def entity_id(
    hass: HomeAssistant, entry: MockConfigEntry, platform: str, key: str
) -> str:
    """The entity id of one of the planner's entities."""
    from homeassistant.helpers import entity_registry as er

    found = er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"{entry.entry_id}_{key}"
    )
    assert found, f"{platform} {key} missing"
    return found
