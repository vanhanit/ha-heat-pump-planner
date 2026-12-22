"""What every planner shares: settings, sensors, weather, prices, learning time."""

from __future__ import annotations

from abc import abstractmethod
import asyncio
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
import logging
import math
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HomeAssistant,
    callback,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_change,
)
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .const import (
    CONF_OUTDOOR,
    CONF_PRICE,
    CONF_SENSOR_MAX_AGE,
    CONF_WEATHER,
    DOMAIN,
    UPDATE_INTERVAL,
    WEATHER_INTERVAL,
)
from .domain.timeline import (
    OutdoorForecast,
    PlanHour,
    plan_hours,
    read_prices,
)
from .memory import MemoryStore

_LOGGER = logging.getLogger(__name__)

FIT_DELAY_S = 120


def _number(hass: HomeAssistant, entity_id: str | None) -> float | None:
    state = hass.states.get(entity_id) if entity_id else None
    if state is None:
        return None
    try:
        value = float(state.state)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


class BaseCoordinator[SnapshotT](DataUpdateCoordinator[SnapshotT]):
    """The parts that do not depend on the kind of heat pump."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        store: MemoryStore,
        defaults: Mapping[str, Any],
    ) -> None:
        """Set up from the entry's entities and options."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {entry.title}",
            update_interval=UPDATE_INTERVAL,
        )
        self.conf: dict[str, Any] = {**defaults, **entry.data, **entry.options}
        self.store = store
        self.language = hass.config.language or "en"
        self._plan_at: datetime | None = None
        self._plan_dirty = True
        self._weather_at: datetime | None = None
        self._hourly: list[dict[str, Any]] = []
        self._daily: list[dict[str, Any]] = []
        self._action: asyncio.Task[None] | None = None
        self._unsubs: list[CALLBACK_TYPE] = []
        self._remembered: list[str] = []

    @property
    @abstractmethod
    def indoor_entities(self) -> Sequence[str]:
        """The indoor temperature sensors."""

    @property
    @abstractmethod
    def has_plan(self) -> bool:
        """Whether there is a plan."""

    @abstractmethod
    async def async_fit(self) -> None:
        """Learn the heat model from the recorded history."""

    @callback
    def _setting_changed(self, key: str, value: Any) -> None:
        """React to a changed setting before it is saved."""

    # --- settings ----------------------------------------------------------

    @property
    def settings(self) -> dict[str, Any]:
        """The current settings."""
        return self.store.memory.settings

    async def async_set_setting(self, key: str, value: Any) -> None:
        """Change a setting, plan again and decide again."""
        self.settings[key] = value
        self._setting_changed(key, value)
        self.store.save()
        self._plan_dirty = True
        await self.async_request_refresh()

    # --- life cycle ----------------------------------------------------------

    @callback
    def async_start(self) -> None:
        """Learn the model daily, and soon if it was never learned."""
        self._unsubs.append(
            async_track_time_change(
                self.hass, self._async_scheduled_fit, hour=3, minute=17, second=0
            )
        )
        watched = [
            entity
            for entity in (*self.indoor_entities, self.conf.get(CONF_PRICE))
            if entity
        ]
        self._unsubs.append(
            async_track_state_change_event(
                self.hass, watched, self._async_input_changed
            )
        )
        fit = self.store.memory.fit
        if fit.at is None or dt_util.utcnow() - fit.at > timedelta(days=1):
            self._unsubs.append(
                async_call_later(self.hass, FIT_DELAY_S, self._async_scheduled_fit)
            )

    async def async_shutdown(self) -> None:
        """Stop timers and a running action."""
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._action and not self._action.done():
            self._action.cancel()
        await super().async_shutdown()

    @callback
    def _async_input_changed(self, event: Event[EventStateChangedData]) -> None:
        """Plan at once when a sensor comes back or new prices arrive.

        After a restart the indoor sensor and the price sensor can take a
        while to report; without this the planner waited a full minute.
        """
        old, new = event.data["old_state"], event.data["new_state"]
        if new is None or new.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return
        came_back = old is None or old.state in (STATE_UNAVAILABLE, STATE_UNKNOWN)
        new_prices = (
            event.data["entity_id"] == self.conf.get(CONF_PRICE)
            and old is not None
            and old.attributes.get("raw_tomorrow") != new.attributes.get("raw_tomorrow")
        )
        if came_back or new_prices or not self.has_plan:
            self._plan_dirty = True
            self.hass.async_create_task(self.async_request_refresh())

    async def _async_scheduled_fit(self, _now: Any = None) -> None:
        try:
            await self.async_fit()
        except HomeAssistantError as err:
            _LOGGER.warning("Could not learn the heat model: %s", err)

    # --- inputs --------------------------------------------------------------

    def _outdoor(self, now: datetime) -> tuple[float | None, float | None]:
        """Return the outdoor sensor's value and the weather service's."""
        weather = self.conf.get(CONF_WEATHER)
        state = self.hass.states.get(weather) if weather else None
        value = state.attributes.get("temperature") if state else None
        return (
            self._reading(self.conf.get(CONF_OUTDOOR), now),
            float(value) if isinstance(value, int | float) else None,
        )

    def _hours(self, now: datetime, outdoor: float | None) -> list[PlanHour]:
        """Prices and outdoor temperatures ahead."""
        state = self.hass.states.get(self.conf[CONF_PRICE])
        slots = read_prices(state.attributes) if state else []
        forecast = OutdoorForecast(now, outdoor, self._hourly, self._daily)
        return plan_hours(slots, forecast, now)

    def _reading(self, entity_id: str | None, now: datetime) -> float | None:
        """Return the sensor's value, or its last value while not too old.

        Battery sensors report seldom, and after a restart they are unknown
        until they report again. Their last value is kept (also across
        restarts) and used until it is older than the maximum age.
        """
        if not entity_id:
            return None
        readings = self.store.memory.readings
        value = _number(self.hass, entity_id)
        if value is not None:
            state = self.hass.states.get(entity_id)
            at = state.last_reported if state is not None else now
            if readings.get(entity_id) != (value, at):
                readings[entity_id] = (value, at)
                self.store.save()
            return value
        last = readings.get(entity_id)
        max_age = timedelta(minutes=float(self.conf[CONF_SENSOR_MAX_AGE]))
        if last is None or now - last[1] > max_age:
            return None
        self._remembered.append(entity_id)
        return last[0]

    async def _async_weather(self, now: datetime) -> None:
        weather = self.conf.get(CONF_WEATHER)
        if not weather or (
            self._weather_at and now - self._weather_at < WEATHER_INTERVAL
        ):
            return
        if self.hass.states.get(weather) is None:
            return  # not set up yet after a restart: try again next minute
        self._weather_at = now
        for kind in ("hourly", "daily"):
            try:
                response = await self.hass.services.async_call(
                    "weather",
                    "get_forecasts",
                    {"entity_id": weather, "type": kind},
                    blocking=True,
                    return_response=True,
                )
            except HomeAssistantError as err:
                _LOGGER.debug("No %s forecast from %s: %s", kind, weather, err)
                continue
            entity = (response or {}).get(weather)
            forecast = entity.get("forecast") if isinstance(entity, dict) else None
            if not isinstance(forecast, list):
                forecast = []
            if kind == "hourly":
                self._hourly = [item for item in forecast if isinstance(item, dict)]
            else:
                self._daily = [item for item in forecast if isinstance(item, dict)]
            self._plan_dirty = True

    def _price_now(self, now: datetime) -> float | None:
        state = self.hass.states.get(self.conf[CONF_PRICE])
        if state is None:
            return None
        for slot in read_prices(state.attributes):
            if slot.start <= now < slot.end:
                return slot.price
        return None
