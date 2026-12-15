"""Heat Pump Planner: run a heat pump in the cheapest hours, planned ahead."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import HeatPumpConfigEntry, PlannerCoordinator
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


async def async_setup_entry(hass: HomeAssistant, entry: HeatPumpConfigEntry) -> bool:
    """Set up one heat pump."""
    store = MemoryStore(hass, entry.entry_id)
    await store.async_load()
    coordinator = PlannerCoordinator(hass, entry, store)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    coordinator.async_start()
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_reload(hass: HomeAssistant, entry: HeatPumpConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: HeatPumpConfigEntry) -> bool:
    """Unload; keep what was learned."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        coordinator = entry.runtime_data
        await coordinator.async_shutdown()
        await coordinator.store.async_save_now()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: HeatPumpConfigEntry) -> None:
    """Delete the learned model and settings."""
    await MemoryStore(hass, entry.entry_id).async_remove()
