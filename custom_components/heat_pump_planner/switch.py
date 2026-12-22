"""Switches: control on/off, comfort mode, humidity protection."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .base import BaseCoordinator
from .const import (
    CONF_TANK_ACTION,
    CONF_TANK_SETPOINT,
    SET_COMFORT,
    SET_CONTROL,
    SET_CONTROL_ROOMS,
    SET_CONTROL_TANK,
    SET_HUMIDITY_GUARD,
)
from .coordinator import HeatPumpConfigEntry
from .entity import PlannerEntity
from .house import HouseCoordinator

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HeatPumpConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the switches."""
    coordinator = entry.runtime_data
    keys: tuple[str, ...] = (SET_CONTROL, SET_COMFORT, SET_HUMIDITY_GUARD)
    if isinstance(coordinator, HouseCoordinator):
        keys = (SET_CONTROL_ROOMS,)
        conf = coordinator.conf
        if conf.get(CONF_TANK_SETPOINT) or conf.get(CONF_TANK_ACTION):
            keys += (SET_CONTROL_TANK,)
    async_add_entities(SettingSwitch(coordinator, key) for key in keys)


class SettingSwitch(PlannerEntity[BaseCoordinator[Any]], SwitchEntity):
    """A setting that is on or off."""

    def __init__(self, coordinator: BaseCoordinator[Any], key: str) -> None:
        """Create for setting ``key``."""
        super().__init__(coordinator, key)
        self._key = key

    @property
    def is_on(self) -> bool:
        """Whether the setting is on."""
        return bool(self.coordinator.settings.get(self._key))

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the setting on."""
        await self.coordinator.async_set_setting(self._key, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the setting off."""
        await self.coordinator.async_set_setting(self._key, False)
