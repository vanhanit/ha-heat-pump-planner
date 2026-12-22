"""Numbers: temperatures and weights of the plan."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.const import PERCENTAGE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .base import BaseCoordinator
from .const import (
    SET_COMFORT_TEMP,
    SET_COMFORT_WEIGHT,
    SET_MAX_HUMIDITY,
    SET_MINIMUM,
    SET_ROOM_ABOVE,
    SET_ROOM_BELOW,
    SET_TANK_MAXIMUM,
    SET_TANK_MINIMUM,
    SET_TARGET,
    SET_UPPER_MARGIN,
)
from .coordinator import HeatPumpConfigEntry
from .entity import PlannerEntity
from .house import HouseCoordinator

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class SettingNumberDescription(NumberEntityDescription):
    """A numeric setting."""

    mode: NumberMode = NumberMode.BOX


def _temp(
    key: str, low: float, high: float, step: float = 0.5
) -> SettingNumberDescription:
    return SettingNumberDescription(
        key=key,
        native_min_value=low,
        native_max_value=high,
        native_step=step,
        device_class=NumberDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    )


COMFORT_WEIGHT = SettingNumberDescription(
    key=SET_COMFORT_WEIGHT,
    native_min_value=0.1,
    native_max_value=10,
    native_step=0.1,
)

HOUSE_NUMBERS = (
    _temp(SET_ROOM_BELOW, 0, 2),
    _temp(SET_ROOM_ABOVE, 0, 2),
    _temp(SET_TANK_MINIMUM, 40, 60, 1),
    _temp(SET_TANK_MAXIMUM, 40, 65, 1),
    COMFORT_WEIGHT,
)

NUMBERS = (
    _temp(SET_TARGET, 3, 25),
    _temp(SET_COMFORT_TEMP, 10, 28),
    _temp(SET_MINIMUM, 3, 15),
    _temp(SET_UPPER_MARGIN, 0.5, 5),
    COMFORT_WEIGHT,
    SettingNumberDescription(
        key=SET_MAX_HUMIDITY,
        native_min_value=60,
        native_max_value=95,
        native_step=5,
        device_class=NumberDeviceClass.HUMIDITY,
        native_unit_of_measurement=PERCENTAGE,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HeatPumpConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the numbers."""
    coordinator = entry.runtime_data
    house = isinstance(coordinator, HouseCoordinator)
    numbers = HOUSE_NUMBERS if house else NUMBERS
    async_add_entities(SettingNumber(coordinator, d) for d in numbers)


class SettingNumber(PlannerEntity[BaseCoordinator[Any]], NumberEntity):
    """A numeric setting kept by the planner."""

    entity_description: SettingNumberDescription

    def __init__(
        self, coordinator: BaseCoordinator[Any], description: SettingNumberDescription
    ) -> None:
        """Create from a description."""
        super().__init__(coordinator, description.key)
        self.entity_description = description
        self._attr_mode = description.mode

    @property
    def native_value(self) -> float:
        """The current value."""
        return float(self.coordinator.settings[self.entity_description.key])

    async def async_set_native_value(self, value: float) -> None:
        """Change the value and plan again."""
        await self.coordinator.async_set_setting(self.entity_description.key, value)
