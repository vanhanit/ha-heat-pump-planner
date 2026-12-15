"""Switches: control on/off, comfort mode, humidity protection."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import SET_COMFORT, SET_CONTROL, SET_HUMIDITY_GUARD
from .coordinator import HeatPumpConfigEntry, PlannerCoordinator
from .entity import PlannerEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HeatPumpConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the switches."""
    coordinator = entry.runtime_data
    async_add_entities(
        SettingSwitch(coordinator, key)
        for key in (SET_CONTROL, SET_COMFORT, SET_HUMIDITY_GUARD)
    )


class SettingSwitch(PlannerEntity, SwitchEntity):
    """A setting that is on or off."""

    def __init__(self, coordinator: PlannerCoordinator, key: str) -> None:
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
