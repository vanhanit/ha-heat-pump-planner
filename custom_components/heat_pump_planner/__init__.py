"""Heat Pump Planner: run a heat pump in the cheapest hours, planned ahead."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .base import BaseCoordinator
from .const import CONF_KIND, HOUSE_SETTINGS, KIND_HOUSE
from .coordinator import PlannerCoordinator
from .domain.thermal import HOUSE_PARAMS
from .house import HouseCoordinator, async_give_back
from .memory import MemoryStore

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.DATETIME,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]

HOUSE_PLATFORMS = [Platform.BUTTON, Platform.NUMBER, Platform.SENSOR, Platform.SWITCH]

type AnyEntry = ConfigEntry[BaseCoordinator[Any]]


def _is_house(entry: AnyEntry) -> bool:
    return entry.data.get(CONF_KIND) == KIND_HOUSE


def _store(hass: HomeAssistant, entry: AnyEntry) -> MemoryStore:
    if _is_house(entry):
        return MemoryStore(hass, entry.entry_id, HOUSE_SETTINGS, HOUSE_PARAMS)
    return MemoryStore(hass, entry.entry_id)


def _platforms(entry: AnyEntry) -> list[Platform]:
    return HOUSE_PLATFORMS if _is_house(entry) else PLATFORMS


async def async_setup_entry(hass: HomeAssistant, entry: AnyEntry) -> bool:
    """Set up one heat pump or house."""
    store = _store(hass, entry)
    await store.async_load()
    coordinator: BaseCoordinator[Any] = (
        HouseCoordinator(hass, entry, store)
        if _is_house(entry)
        else PlannerCoordinator(hass, entry, store)
    )
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    coordinator.async_start()
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    await hass.config_entries.async_forward_entry_setups(entry, _platforms(entry))
    return True


async def _async_reload(hass: HomeAssistant, entry: AnyEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: AnyEntry) -> bool:
    """Unload; keep what was learned."""
    unloaded = await hass.config_entries.async_unload_platforms(
        entry, _platforms(entry)
    )
    if unloaded:
        coordinator = entry.runtime_data
        await coordinator.async_shutdown()
        await coordinator.store.async_save_now()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: AnyEntry) -> None:
    """Delete the learned model and settings; give thermostats back."""
    store = _store(hass, entry)
    if _is_house(entry):
        await async_give_back(hass, await store.async_load())
    await store.async_remove()
