"""Binary sensors: heat by the plan, the sun heating."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import HeatPumpConfigEntry, PlannerCoordinator
from .entity import PlannerEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HeatPumpConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the binary sensors."""
    coordinator = entry.runtime_data
    async_add_entities(
        [HeatNowSensor(coordinator, "heat_now"), SunSensor(coordinator, "sun_heating")]
    )


class HeatNowSensor(PlannerEntity, BinarySensorEntity):
    """On when the plan heats this hour."""

    def __init__(self, coordinator: PlannerCoordinator, key: str) -> None:
        """Create."""
        super().__init__(coordinator, key)

    @property
    def is_on(self) -> bool:
        """Whether the plan heats now."""
        plan = self.coordinator.data.plan
        return bool(plan and plan.heat_now)


class SunSensor(PlannerEntity, BinarySensorEntity):
    """On when the sun warms the building (and the outdoor sensor)."""

    _attr_icon = "mdi:weather-sunny"

    @property
    def is_on(self) -> bool:
        """Whether the sun heats."""
        return self.coordinator.data.sun_heating
