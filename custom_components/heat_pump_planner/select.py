"""Which notifications to send."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import NOTIFY_ERRORS, NOTIFY_LEVELS, SET_NOTIFY_LEVEL
from .coordinator import HeatPumpConfigEntry, PlannerCoordinator
from .entity import PlannerEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HeatPumpConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the notification level."""
    async_add_entities([NotifyLevel(entry.runtime_data, SET_NOTIFY_LEVEL)])


class NotifyLevel(PlannerEntity[PlannerCoordinator], SelectEntity):
    """Errors only, starts and stops, or everything."""

    _attr_options = NOTIFY_LEVELS
    _attr_entity_category = EntityCategory.CONFIG

    @property
    def current_option(self) -> str:
        """The chosen level."""
        return str(self.coordinator.settings.get(SET_NOTIFY_LEVEL, NOTIFY_ERRORS))

    async def async_select_option(self, option: str) -> None:
        """Choose a level."""
        await self.coordinator.async_set_setting(SET_NOTIFY_LEVEL, option)
