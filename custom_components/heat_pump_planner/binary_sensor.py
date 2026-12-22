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


class HeatNowSensor(PlannerEntity[PlannerCoordinator], BinarySensorEntity):
    """On when the plan heats this hour."""

    def __init__(self, coordinator: PlannerCoordinator, key: str) -> None:
        """Create."""
        super().__init__(coordinator, key)

    @property
    def is_on(self) -> bool | None:
        """Whether the plan heats now; unknown while there is no plan.

        Without a plan (no indoor temperature yet after a restart) this is
        not "off": showing off made the history look like a short pause.
        """
        plan = self.coordinator.data.plan
        return None if plan is None else plan.heat_now


class SunSensor(PlannerEntity[PlannerCoordinator], BinarySensorEntity):
    """On when the sun warms the building (and the outdoor sensor)."""

    _attr_icon = "mdi:weather-sunny"

    @property
    def is_on(self) -> bool:
        """Whether the sun heats."""
        return self.coordinator.data.sun_heating
