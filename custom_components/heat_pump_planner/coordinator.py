"""Read the house, plan, decide and (when allowed) act, once a minute."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
import math
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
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
    CHANGE_GUARD,
    COMFORT_TIMEOUT,
    CONF_AC_MIN_SETPOINT,
    CONF_AC_OFFSET,
    CONF_COP_SCALE,
    CONF_DOOR,
    CONF_INDOOR,
    CONF_INDOOR_HUMIDITY,
    CONF_MAX_POWER,
    CONF_MIN_OFF,
    CONF_MIN_RUN,
    CONF_MIN_SHARE,
    CONF_NOTIFY,
    CONF_OUTDOOR,
    CONF_POWER,
    CONF_PREHEAT_HOURS,
    CONF_PRICE,
    CONF_SENSOR_MAX_AGE,
    CONF_START_LOSS,
    CONF_WEATHER,
    DEFAULT_OPTIONS,
    DOMAIN,
    DOOR_OPEN_LONG,
    FAN_ON_WATTS,
    FIT_DAYS,
    IDLE_WATTS,
    PLAN_INTERVAL,
    POWER_HOLD,
    RUNNING_WATTS,
    SET_ARRIVAL,
    SET_COMFORT,
    SET_COMFORT_TEMP,
    SET_COMFORT_WEIGHT,
    SET_CONTROL,
    SET_HUMIDITY_GUARD,
    SET_MAX_HUMIDITY,
    SET_MINIMUM,
    SET_TARGET,
    SET_UPPER_MARGIN,
    SUN_HOLD,
    UPDATE_INTERVAL,
    WEATHER_INTERVAL,
)
from .controller import HeatPumpController, Notifier
from .domain.cop import CopCurve
from .domain.decision import (
    Action,
    Band,
    Decision,
    Situation,
    decide,
    make_band,
    next_setpoint,
    setpoint_base,
)
from .domain.fit import fit_params, make_segments
from .domain.humidity import dew_point, humidity_floor
from .domain.messages import decision_text, plan_text
from .domain.planner import Limits, Machine, Plan, make_plan
from .domain.thermal import advance
from .domain.timeline import (
    OutdoorForecast,
    corrected_outdoor,
    plan_hours,
    read_prices,
    sun_is_heating,
)
from .history import STEP, async_history_rows
from .memory import MemoryStore

_LOGGER = logging.getLogger(__name__)

type HeatPumpConfigEntry = ConfigEntry[PlannerCoordinator]

MAX_SETPOINT = 30.0
FIT_DELAY_S = 120


@dataclass(frozen=True, slots=True)
class Snapshot:
    """What the entities show."""

    indoor: float | None
    outdoor: float | None
    humidity_floor: float | None
    mass: float | None
    plan: Plan | None
    plan_text: str
    plan_at: datetime | None
    decision: Decision
    decision_text: str
    setpoint: float | None
    band: Band
    sun_heating: bool
    cop: float | None
    heat_price: float | None  # EUR per kWh of heat now
    running: bool
    observing: bool
    remembered: tuple[str, ...] = ()  # sensors shown by their last value


def _number(hass: HomeAssistant, entity_id: str | None) -> float | None:
    state = hass.states.get(entity_id) if entity_id else None
    if state is None:
        return None
    try:
        value = float(state.state)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


class PlannerCoordinator(DataUpdateCoordinator[Snapshot]):
    """One heat pump in one building."""

    config_entry: HeatPumpConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: HeatPumpConfigEntry, store: MemoryStore
    ) -> None:
        """Set up from the entry's entities and options."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {entry.title}",
            update_interval=UPDATE_INTERVAL,
        )
        self.conf: dict[str, Any] = {**DEFAULT_OPTIONS, **entry.data, **entry.options}
        self.store = store
        self.language = hass.config.language or "en"
        self.cop = CopCurve(scale=float(self.conf[CONF_COP_SCALE]))
        self.controller = HeatPumpController(
            hass,
            self.conf,
            store,
            Notifier(hass, str(self.conf.get(CONF_NOTIFY) or "")),
            self.language,
        )
        self._plan: Plan | None = None
        self._plan_at: datetime | None = None
        self._plan_dirty = True
        self._weather_at: datetime | None = None
        self._hourly: list[dict[str, Any]] = []
        self._daily: list[dict[str, Any]] = []
        self._sun_seen: datetime | None = None
        self._high_since: datetime | None = None
        self._low_since: datetime | None = None
        self._action: asyncio.Task[None] | None = None
        self._unsubs: list[CALLBACK_TYPE] = []
        self._remembered: list[str] = []

    # --- settings ----------------------------------------------------------

    @property
    def settings(self) -> dict[str, Any]:
        """The current settings."""
        return self.store.memory.settings

    async def async_set_setting(self, key: str, value: Any) -> None:
        """Change a setting, plan again and decide again."""
        self.settings[key] = value
        if key == SET_COMFORT:
            self.store.memory.comfort_since = dt_util.utcnow() if value else None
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
            for entity in (self.conf.get(CONF_INDOOR), self.conf.get(CONF_PRICE))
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
        if came_back or new_prices or self._plan is None:
            self._plan_dirty = True
            self.hass.async_create_task(self.async_request_refresh())

    async def _async_scheduled_fit(self, _now: Any = None) -> None:
        try:
            await self.async_fit()
        except HomeAssistantError as err:
            _LOGGER.warning("Could not learn the heat model: %s", err)

    # --- learning ------------------------------------------------------------

    async def async_fit(self) -> None:
        """Learn the heat model from the last days of recorded history."""
        memory = self.store.memory
        outdoor = self.conf.get(CONF_OUTDOOR)
        now = dt_util.utcnow()
        if not outdoor:
            memory.fit.message = "An outdoor temperature sensor is needed to learn."
            memory.fit.at = now
            self.store.save()
            return
        rows = await async_history_rows(
            self.hass,
            self.conf[CONF_INDOOR],
            outdoor,
            self.conf[CONF_POWER],
            now - timedelta(days=FIT_DAYS),
            now,
        )
        segments = make_segments(rows, STEP, self.cop)
        result = await self.hass.async_add_executor_job(
            fit_params, segments, memory.params, STEP / timedelta(hours=1)
        )
        memory.fit.at = now
        memory.fit.hours = round(result.hours, 1)
        memory.fit.rmse = None if math.isinf(result.rmse) else round(result.rmse, 3)
        memory.fit.accepted = result.accepted
        if result.accepted:
            memory.params = result.params
            memory.fit.message = "ok"
            self._plan_dirty = True
        elif not segments:
            memory.fit.message = "Not enough history (12 h without gaps needed)."
        else:
            memory.fit.message = "The fit was not better; the old model is kept."
        self.store.save()
        _LOGGER.debug("Heat model fit: %s", result)
        await self.async_request_refresh()

    # --- the minute ----------------------------------------------------------

    async def _async_update_data(self) -> Snapshot:
        now = dt_util.utcnow()
        hass = self.hass
        memory = self.store.memory
        s = self.settings
        self._remembered = []
        indoor = self._reading(self.conf[CONF_INDOOR], now)
        outdoor_raw = self._reading(self.conf.get(CONF_OUTDOOR), now)
        weather_state = (
            hass.states.get(self.conf[CONF_WEATHER])
            if self.conf.get(CONF_WEATHER)
            else None
        )
        weather_temp = (
            weather_state.attributes.get("temperature") if weather_state else None
        )
        weather_temp = (
            float(weather_temp) if isinstance(weather_temp, int | float) else None
        )
        outdoor = corrected_outdoor(outdoor_raw, weather_temp)
        sun = hass.states.get("sun.sun")
        elevation = sun.attributes.get("elevation") if sun else None
        if sun_is_heating(outdoor_raw, weather_temp, elevation):
            self._sun_seen = now
        sun_heating = self._sun_seen is not None and now - self._sun_seen < SUN_HOLD

        hum_floor = self._humidity_floor(indoor)
        guard = hum_floor if s[SET_HUMIDITY_GUARD] else None
        comfort = bool(s[SET_COMFORT])
        if (
            comfort
            and memory.comfort_since
            and now - memory.comfort_since > COMFORT_TIMEOUT
        ):
            s[SET_COMFORT] = comfort = False
            memory.comfort_since = None
            self.store.save()
        preheat = self._preheat(now)
        band = make_band(
            target=float(s[SET_TARGET]),
            comfort_temperature=float(s[SET_COMFORT_TEMP]),
            comfort=comfort or preheat,
            upper_margin=float(s[SET_UPPER_MARGIN]),
            minimum=float(s[SET_MINIMUM]),
            humidity_floor=guard,
        )
        plan_band = make_band(
            target=float(s[SET_TARGET]),
            comfort_temperature=float(s[SET_COMFORT_TEMP]),
            comfort=False,
            upper_margin=float(s[SET_UPPER_MARGIN]),
            minimum=float(s[SET_MINIMUM]),
            humidity_floor=guard,
        )

        running = self.controller.running
        mass = self._update_mass(now, indoor, outdoor)
        await self._async_plan(now, indoor, mass, outdoor, plan_band, running)
        plan = self._plan

        since = (
            (now - memory.last_change).total_seconds() if memory.last_change else 1e9
        )
        situation = Situation(
            indoor=indoor,
            running=running,
            since_change_s=since,
            band=band,
            minimum=float(s[SET_MINIMUM]),
            door_open_long=self._door_open_long(now),
            comfort=comfort,
            preheat=preheat,
            sun_heating=sun_heating,
            plan_ready=plan is not None,
            plan_hours=len(plan.steps) if plan else 0,
            plan_heat_now=bool(plan and plan.heat_now),
            min_run_s=float(self.conf[CONF_MIN_RUN]) * 60,
            min_off_s=float(self.conf[CONF_MIN_OFF]) * 60,
        )
        decision = decide(situation)
        setpoint = self._setpoint(now, band, plan, indoor, running, comfort or preheat)
        observing = not s[SET_CONTROL]
        p_text = (
            plan_text(plan, self.language, dt_util.get_default_time_zone())
            if plan
            else ""
        )
        d_text = decision_text(
            decision,
            self.language,
            dt_util.get_default_time_zone(),
            now,
            plan=p_text,
            observing=observing,
        )
        if not observing and self.controller.known:
            self._act(now, decision, setpoint, running, since, d_text)

        cop = self.cop(outdoor) if outdoor is not None else None
        price = self._price_now(now)
        return Snapshot(
            indoor=indoor,
            outdoor=outdoor,
            humidity_floor=None if hum_floor is None else round(hum_floor, 1),
            mass=None if mass is None else round(mass, 2),
            plan=plan,
            plan_text=p_text,
            plan_at=self._plan_at,
            decision=decision,
            decision_text=d_text,
            setpoint=setpoint,
            band=band,
            sun_heating=sun_heating,
            cop=None if cop is None else round(cop, 2),
            heat_price=None if price is None or not cop else price / cop,
            running=running,
            observing=observing,
            remembered=tuple(self._remembered),
        )

    # --- pieces ----------------------------------------------------------------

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

    def _humidity_floor(self, indoor: float | None) -> float | None:
        humidity = self._reading(self.conf.get(CONF_INDOOR_HUMIDITY), dt_util.utcnow())
        if indoor is None or humidity is None or not 0 < humidity <= 100:
            return None
        return humidity_floor(
            dew_point(indoor, humidity), float(self.settings[SET_MAX_HUMIDITY])
        )

    def _preheat(self, now: datetime) -> bool:
        arrival = self.settings.get(SET_ARRIVAL)
        if not isinstance(arrival, datetime):
            return False
        left = arrival - now
        hours = float(self.conf[CONF_PREHEAT_HOURS])
        return timedelta(0) < left < timedelta(hours=hours)

    def _door_open_long(self, now: datetime) -> bool:
        door = self.conf.get(CONF_DOOR)
        state = self.hass.states.get(door) if door else None
        return (
            state is not None
            and state.state == STATE_ON
            and now - state.last_changed > DOOR_OPEN_LONG
        )

    def _heat_kw(self, outdoor: float | None) -> float:
        watts = self.controller.power_w()
        if watts <= RUNNING_WATTS or outdoor is None:
            return 0.0
        return watts / 1000 * self.cop(outdoor)

    def _update_mass(
        self, now: datetime, indoor: float | None, outdoor: float | None
    ) -> float | None:
        """Follow the structure temperature with the model and measured air."""
        memory = self.store.memory
        if indoor is None:
            return memory.mass
        if memory.mass is None or memory.mass_at is None or outdoor is None:
            memory.mass, memory.mass_at = indoor, now
            return indoor
        hours = min((now - memory.mass_at).total_seconds() / 3600, 1.0)
        if hours <= 0:
            return memory.mass
        _, mass = advance(
            memory.params, indoor, memory.mass, outdoor, self._heat_kw(outdoor), hours
        )
        memory.mass, memory.mass_at = float(mass), now
        self.store.save()
        return memory.mass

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

    async def _async_plan(
        self,
        now: datetime,
        indoor: float | None,
        mass: float | None,
        outdoor: float | None,
        band: Band,
        running: bool,
    ) -> None:
        await self._async_weather(now)
        due = self._plan_at is None or now - self._plan_at >= PLAN_INTERVAL
        if not (due or self._plan_dirty) or indoor is None:
            return
        price_state = self.hass.states.get(self.conf[CONF_PRICE])
        slots = read_prices(price_state.attributes) if price_state else []
        forecast = OutdoorForecast(now, outdoor, self._hourly, self._daily)
        hours = plan_hours(slots, forecast, now)
        memory = self.store.memory
        limits = Limits(
            minimum=band.lower,
            target=band.target,
            upper=band.upper,
            lowest_hold=float(self.conf[CONF_AC_MIN_SETPOINT])
            - float(self.conf[CONF_AC_OFFSET]),
        )
        machine = Machine(
            cop=self.cop,
            max_power_kw=float(self.conf[CONF_MAX_POWER]),
            min_share=float(self.conf[CONF_MIN_SHARE]) / 100,
            start_loss=float(self.conf[CONF_START_LOSS]) / 100,
            min_run_hours=max(1, round(float(self.conf[CONF_MIN_RUN]) / 60)),
        )
        ran = (
            (now - memory.last_change).total_seconds() / 3600
            if running and memory.last_change
            else (0.0 if running else None)
        )
        self._plan = await self.hass.async_add_executor_job(
            lambda: make_plan(
                hours,
                indoor,
                mass if mass is not None else indoor,
                memory.params,
                limits,
                machine,
                comfort_weight=float(self.settings[SET_COMFORT_WEIGHT]),
                running_hours=ran,
            )
        )
        self._plan_at = now
        self._plan_dirty = False

    def _price_now(self, now: datetime) -> float | None:
        state = self.hass.states.get(self.conf[CONF_PRICE])
        if state is None:
            return None
        for slot in read_prices(state.attributes):
            if slot.start <= now < slot.end:
                return slot.price
        return None

    def _setpoint(
        self,
        now: datetime,
        band: Band,
        plan: Plan | None,
        indoor: float | None,
        running: bool,
        comfort: bool,
    ) -> float:
        peak = plan.run_peak if plan else None
        aim = band.upper if comfort or peak is None else min(peak, band.upper)
        lowest = float(self.conf[CONF_AC_MIN_SETPOINT])
        highest = self.controller.climate_attr("max_temp") or MAX_SETPOINT
        step = self.controller.climate_attr("target_temp_step") or 0.5
        base = setpoint_base(
            aim, float(self.conf[CONF_AC_OFFSET]), lowest, float(highest), float(step)
        )
        changed = self.store.memory.setpoint_changed
        current = self.controller.climate_attr("temperature")
        return next_setpoint(
            base=base,
            current=float(current) if isinstance(current, int | float) else None,
            running=running,
            indoor=indoor,
            aim=aim,
            lowest=lowest,
            since_change_s=(now - changed).total_seconds() if changed else 1e9,
            step=max(float(step), 1.0),
        )

    # --- acting ----------------------------------------------------------------

    def _act(
        self,
        now: datetime,
        decision: Decision,
        setpoint: float,
        running: bool,
        since_s: float,
        text: str,
    ) -> None:
        """Start one command in the background, unless one is still busy."""
        if self._action and not self._action.done():
            return
        controller = self.controller
        level = controller.notify_level()
        guard = since_s > CHANGE_GUARD.total_seconds()
        job: Coroutine[Any, Any, Any] | None = None
        if decision.action is Action.HEAT and not running and guard:
            job = controller.async_start(setpoint, level, text)
        elif decision.action is Action.HEAT and running:
            current = controller.climate_attr("temperature")
            if not isinstance(current, int | float) or float(current) != setpoint:
                job = controller.async_set_setpoint(setpoint)
        elif decision.action is Action.OFF and controller.stale_heat:
            job = controller.async_clear_stale()
        elif decision.action is Action.OFF and running and guard:
            job = controller.async_stop(level, text, since_s / 3600)
        else:
            job = self._housekeeping(now)
        if job is not None:
            self._action = self.config_entry.async_create_background_task(
                self.hass, self._async_run(job), f"{DOMAIN} control"
            )

    async def _async_run(self, job: Any) -> None:
        async with self.controller.lock:
            try:
                await job
            except HomeAssistantError as err:
                _LOGGER.warning("Heat pump command failed: %s", err)
        self._plan_dirty = True
        await self.async_request_refresh()

    def _housekeeping(self, now: datetime) -> Coroutine[Any, Any, Any] | None:
        """Fan on after 5 min of heating; cut the standby power after 5 min."""
        watts = self.controller.power_w()
        self._high_since = (self._high_since or now) if watts > FAN_ON_WATTS else None
        self._low_since = (self._low_since or now) if watts < IDLE_WATTS else None
        fan = self.controller.fan
        fan_state = self.hass.states.get(fan) if fan else None
        if (
            self._high_since
            and now - self._high_since >= POWER_HOLD
            and self.controller.running
            and fan_state is not None
            and fan_state.state != STATE_ON
        ):
            return self.controller.async_fan_on()
        if (
            self._low_since
            and now - self._low_since >= POWER_HOLD
            and not self.controller.running
            and self.controller.plug is not None
            and self.controller.plug_on
        ):
            return self.controller.async_idle_cut(self.controller.notify_level())
        return None
