"""Read the house, plan, decide and (when allowed) act, once a minute."""

from __future__ import annotations

from collections.abc import Coroutine
from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
import math
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_ON
from homeassistant.core import (
    HomeAssistant,
    callback,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from .base import BaseCoordinator
from .const import (
    CHANGE_GUARD,
    COMFORT_TIMEOUT,
    CONF_AC_MIN_SETPOINT,
    CONF_AC_OFFSET,
    CONF_COP_SCALE,
    CONF_DOOR,
    CONF_FAN_LOW,
    CONF_FAN_POWER,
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
    CONF_START_LOSS,
    CONF_STRUCTURE,
    DEFAULT_OPTIONS,
    DOMAIN,
    DOOR_OPEN_LONG,
    FAN_ON_WATTS,
    FIT_DAYS,
    FULL_OUTPUT_HOLD,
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
    STRUCTURE_DOOR_WAIT,
    STRUCTURE_FOLLOW_H,
    SUN_HOLD,
)
from .controller import HeatPumpController, Notifier
from .domain.cop import CopCurve, heat_share
from .domain.decision import (
    OFFSET_SETTLED_S,
    Action,
    Band,
    Decision,
    Reason,
    Situation,
    decide,
    fan_wanted,
    learn_offset,
    make_band,
    next_setpoint,
    setpoint_base,
)
from .domain.fit import fit_params, lowest_power, make_segments
from .domain.humidity import dew_point, humidity_floor
from .domain.messages import decision_text, plan_text
from .domain.planner import LOW_OUTPUT, Limits, Machine, Mode, Plan, make_plan
from .domain.thermal import advance
from .domain.timeline import (
    corrected_outdoor,
    sun_is_heating,
)
from .history import STEP, async_history_rows
from .memory import MemoryStore

_LOGGER = logging.getLogger(__name__)

type HeatPumpConfigEntry = ConfigEntry[PlannerCoordinator]

MAX_SETPOINT = 30.0
REGULATING = 1.2  # times the lowest power: the heat pump can still go lower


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
    saved: float | None = None  # EUR against a plain thermostat
    remembered: tuple[str, ...] = ()  # sensors shown by their last value


class PlannerCoordinator(BaseCoordinator[Snapshot]):
    """One heat pump in one building."""

    config_entry: HeatPumpConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry[Any], store: MemoryStore
    ) -> None:
        """Set up from the entry's entities and options."""
        super().__init__(hass, entry, store, DEFAULT_OPTIONS)
        self.cop = CopCurve(scale=float(self.conf[CONF_COP_SCALE]))
        self.controller = HeatPumpController(
            hass,
            self.conf,
            store,
            Notifier(hass, str(self.conf.get(CONF_NOTIFY) or "")),
            self.language,
        )
        self._plan: Plan | None = None
        self._sun_seen: datetime | None = None
        self._high_since: datetime | None = None
        self._low_since: datetime | None = None
        self._limits: Limits | None = None
        self._setpoint_base: float | None = None
        self._door_seen: datetime | None = None
        self._full_since: datetime | None = None
        self._offset_at: datetime | None = None

    @property
    def indoor_entities(self) -> tuple[str, ...]:
        """The indoor temperature sensor."""
        return (self.conf[CONF_INDOOR],)

    @property
    def has_plan(self) -> bool:
        """Whether there is a plan."""
        return self._plan is not None

    @callback
    def _setting_changed(self, key: str, value: Any) -> None:
        if key == SET_COMFORT:
            self.store.memory.comfort_since = dt_util.utcnow() if value else None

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
            self.indoor_entities,
            outdoor,
            self.conf[CONF_POWER],
            now - timedelta(days=FIT_DAYS),
            now,
            self.conf.get(CONF_STRUCTURE),
        )
        segments = make_segments(rows, STEP, self.cop)
        result = await self.hass.async_add_executor_job(
            lambda: fit_params(
                segments,
                memory.params,
                STEP / timedelta(hours=1),
                start_bonus=memory.part_load_bonus,
                start_loss=self._start_loss,
                max_power_kw=float(self.conf[CONF_MAX_POWER]),
            )
        )
        lowest = lowest_power(segments, STEP)
        if lowest is not None:
            memory.lowest_power_kw = round(lowest, 3)
        memory.fit.at = now
        memory.fit.hours = round(result.hours, 1)
        memory.fit.rmse = None if math.isinf(result.rmse) else round(result.rmse, 3)
        memory.fit.accepted = result.accepted
        if result.accepted:
            memory.params = result.params
            memory.part_load_bonus = round(result.part_load_bonus, 3)
            memory.start_loss = round(result.start_loss, 3)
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
        outdoor_raw, weather_temp = self._outdoor(now)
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
        if self._door_open():
            self._door_seen = now
        self._learn_offset(now, indoor, running)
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
        price = self._price_now(now)
        self._update_baseline(now, indoor, mass, outdoor, band.target, price, observing)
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
            saved=memory.baseline.saved,
            remembered=tuple(self._remembered),
        )

    # --- pieces ----------------------------------------------------------------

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

    def _door_open(self) -> bool:
        door = self.conf.get(CONF_DOOR)
        state = self.hass.states.get(door) if door else None
        return state is not None and state.state == STATE_ON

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
        top = float(self.conf[CONF_MAX_POWER])
        share = heat_share(watts / 1000 / top, self.store.memory.part_load_bonus)
        return float(share) * top * self.cop(outdoor)

    @property
    def _start_loss(self) -> float:
        """Share of an hour at full power that a start costs."""
        learned = self.store.memory.start_loss
        return float(self.conf[CONF_START_LOSS]) / 100 if learned is None else learned

    @property
    def _ac_offset(self) -> float:
        """How much warmer the heat pump's own sensor reads than the room."""
        learned = self.store.memory.ac_offset
        return float(self.conf[CONF_AC_OFFSET]) if learned is None else learned

    @property
    def _low_output(self) -> bool:
        """Whether the heat pump holds back."""
        top = float(self.conf[CONF_MAX_POWER]) * 1000
        return self.controller.power_w() < LOW_OUTPUT * top

    def _learn_offset(self, now: datetime, indoor: float | None, running: bool) -> None:
        """Compare the room with the setpoint while the heat pump regulates.

        That is when it holds back but is above its lowest output, with a
        setpoint that has been the same for a while.
        """
        memory = self.store.memory
        previous, self._offset_at = self._offset_at, now
        setpoint = self.controller.climate_attr("temperature")
        lowest = memory.lowest_power_kw
        draught = self._door_seen is not None and (
            now - self._door_seen < STRUCTURE_DOOR_WAIT
        )
        if (
            not running
            or draught
            or indoor is None
            or previous is None
            or lowest is None
            or not isinstance(setpoint, int | float)
            or memory.setpoint_changed is None
            or (now - memory.setpoint_changed).total_seconds() < OFFSET_SETTLED_S
            or not self._low_output
            or self.controller.power_w() < lowest * 1000 * REGULATING
        ):
            return
        memory.ac_offset = learn_offset(
            self._ac_offset,
            option=float(self.conf[CONF_AC_OFFSET]),
            setpoint=float(setpoint),
            indoor=indoor,
            hours=min((now - previous).total_seconds() / 3600, 0.1),
        )
        self.store.save()

    def _machine(self) -> Machine:
        """Return the heat pump, with what was learned about its low output."""
        memory = self.store.memory
        top = float(self.conf[CONF_MAX_POWER])
        share = float(self.conf[CONF_MIN_SHARE]) / 100
        if memory.lowest_power_kw is not None:
            learned = heat_share(memory.lowest_power_kw / top, memory.part_load_bonus)
            share = min(share, float(learned))
        return Machine(
            cop=self.cop,
            max_power_kw=top,
            min_share=share,
            part_load_bonus=memory.part_load_bonus,
            start_loss=self._start_loss,
            min_run_hours=max(1, round(float(self.conf[CONF_MIN_RUN]) / 60)),
            extra_kw=float(self.conf[CONF_FAN_POWER]) / 1000,
            extra_low_share=float(self.conf[CONF_FAN_LOW]) / 100,
        )

    def _update_baseline(
        self,
        now: datetime,
        indoor: float | None,
        mass: float | None,
        outdoor: float | None,
        target: float,
        price: float | None,
        observing: bool,
    ) -> None:
        """Count what a plain thermostat would have cost, while in control."""
        memory = self.store.memory
        if observing:
            memory.baseline.pause()
            return
        if indoor is None or mass is None or outdoor is None or price is None:
            return
        machine = self._machine()
        power_kw = self.controller.power_w() / 1000
        if power_kw * 1000 > RUNNING_WATTS:
            power_kw += self._fan_kw(machine)
        memory.baseline.update(
            now,
            air=indoor,
            mass=mass,
            outdoor=outdoor,
            target=target,
            price=price,
            power_kw=power_kw,
            params=memory.params,
            machine=machine,
        )
        self.store.save()

    def _fan_kw(self, machine: Machine) -> float:
        """Power of the room fan now; its mean when its state is not known."""
        fan = self.controller.fan
        state = self.hass.states.get(fan) if fan else None
        if state is None:
            return float(machine.fan_kw(self.controller.power_w() / 1000))
        return machine.extra_kw if state.state == STATE_ON else 0.0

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
        measured = self._reading(self.conf.get(CONF_STRUCTURE), now)
        draught = (
            self._door_seen is not None and now - self._door_seen < STRUCTURE_DOOR_WAIT
        )
        if measured is not None and not draught:
            follow = 1 - math.exp(-hours / STRUCTURE_FOLLOW_H)
            mass = float(mass) + follow * (measured - float(mass))
        memory.mass, memory.mass_at = float(mass), now
        self.store.save()
        return memory.mass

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
        hours = self._hours(now, outdoor)
        memory = self.store.memory
        limits = Limits(
            minimum=band.lower,
            target=band.target,
            upper=band.upper,
            lowest_hold=float(self.conf[CONF_AC_MIN_SETPOINT]) - self._ac_offset,
        )
        self._limits = limits
        machine = self._machine()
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

    def _setpoint(
        self,
        now: datetime,
        band: Band,
        plan: Plan | None,
        indoor: float | None,
        running: bool,
        comfort: bool,
    ) -> float:
        # The same aim the plan reckons with in this hour. While the plan is
        # off (minimum run time, a rule heating) the lowest output is enough.
        if comfort:
            aim = band.upper
        elif plan is None or self._limits is None or plan.mode_now is None:
            aim = band.target
        else:
            mode = plan.mode_now
            aim = self._limits.aim(mode if mode is not Mode.OFF else Mode.FLOOR)
        lowest = float(self.conf[CONF_AC_MIN_SETPOINT])
        highest = self.controller.climate_attr("max_temp") or MAX_SETPOINT
        step = self.controller.climate_attr("target_temp_step") or 0.5
        base = setpoint_base(aim, self._ac_offset, lowest, float(highest), float(step))
        changed = self.store.memory.setpoint_changed
        current = self.controller.climate_attr("temperature")
        previous, self._setpoint_base = self._setpoint_base, base
        return next_setpoint(
            base=base,
            previous_base=previous,
            highest=float(highest),
            throttled=self._low_output,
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
        elif running and (
            decision.action is Action.HEAT or decision.reason is Reason.MIN_RUN
        ):
            current = controller.climate_attr("temperature")
            if not isinstance(current, int | float) or float(current) != setpoint:
                job = controller.async_set_setpoint(setpoint)
        elif decision.action is Action.OFF and controller.stale_heat:
            job = controller.async_clear_stale()
        elif decision.action is Action.OFF and running and guard:
            job = controller.async_stop(level, text, since_s / 3600)
        if job is None:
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
        """Run the fan while heating; cut the standby power after 5 min off."""
        watts = self.controller.power_w()
        self._high_since = (self._high_since or now) if watts > FAN_ON_WATTS else None
        self._low_since = (self._low_since or now) if watts < IDLE_WATTS else None
        self._full_since = None if self._low_output else (self._full_since or now)
        full = self._full_since and now - self._full_since >= FULL_OUTPUT_HOLD
        fan = self.controller.fan
        fan_state = self.hass.states.get(fan) if fan else None
        if (
            self._high_since
            and now - self._high_since >= POWER_HOLD
            and self.controller.running
            and fan_state is not None
        ):
            on = fan_state.state == STATE_ON
            wanted = fan_wanted(
                on=on,
                since_s=(now - fan_state.last_changed).total_seconds(),
                low_output=not full,
                low_share=float(self.conf[CONF_FAN_LOW]) / 100,
            )
            if wanted and not on:
                return self.controller.async_fan_on()
            if on and not wanted:
                return self.controller.async_fan_off()
        if (
            self._low_since
            and now - self._low_since >= POWER_HOLD
            and not self.controller.running
            and self.controller.plug is not None
            and self.controller.plug_on
        ):
            return self.controller.async_idle_cut(self.controller.notify_level())
        return None
