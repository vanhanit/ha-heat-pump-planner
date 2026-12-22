"""Common base of the planner's entities."""

from __future__ import annotations

from typing import Any

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .base import BaseCoordinator
from .const import DOMAIN


class PlannerEntity[C: BaseCoordinator[Any]](CoordinatorEntity[C]):
    """An entity of the planner's device."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: C, key: str) -> None:
        """Name the entity by ``key`` (translation key and unique id)."""
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Heat Pump Planner",
            model="Price planner",
        )
