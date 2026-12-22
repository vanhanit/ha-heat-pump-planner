"""Planned arrival: preheat before it."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.datetime import DateTimeEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import SET_ARRIVAL
from .coordinator import HeatPumpConfigEntry, PlannerCoordinator
from .entity import PlannerEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HeatPumpConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the arrival time."""
    async_add_entities([ArrivalEntity(entry.runtime_data, SET_ARRIVAL)])


class ArrivalEntity(PlannerEntity[PlannerCoordinator], DateTimeEntity):
    """When someone arrives; heating to the comfort temperature starts before."""

    @property
    def native_value(self) -> datetime | None:
        """The planned arrival."""
        value = self.coordinator.settings.get(SET_ARRIVAL)
        return value if isinstance(value, datetime) else None

    async def async_set_value(self, value: datetime) -> None:
        """Set the arrival."""
        await self.coordinator.async_set_setting(SET_ARRIVAL, dt_util.as_utc(value))
