"""Learn the heat model now."""

from __future__ import annotations

from typing import Any

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .base import BaseCoordinator
from .coordinator import HeatPumpConfigEntry
from .entity import PlannerEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HeatPumpConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the button."""
    async_add_entities([LearnButton(entry.runtime_data, "learn")])


class LearnButton(PlannerEntity[BaseCoordinator[Any]], ButtonEntity):
    """Learn the heat model from the recorded history now."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    async def async_press(self) -> None:
        """Learn."""
        await self.coordinator.async_fit()
