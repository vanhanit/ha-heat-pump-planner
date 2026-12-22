"""A house: a heat pump that charges a tank, and thermostats in the rooms.

The rooms and the tank are controlled separately, each with its own switch,
and both start switched off. When something is missing (a sensor, prices, a
fresh plan) the rooms get the user's own setpoints and the tank its minimum.
"""

from __future__ import annotations

from collections.abc import Coroutine
from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
import math
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from .base import BaseCoordinator, _number
from .const import (
    CONF_BACKUP,
    CONF_EFFICIENCY,
    CONF_MAX_HEAT,
    CONF_OUTDOOR,
    CONF_POWER,
    CONF_ROOM_HIGH,
    CONF_ROOM_LOW,
    CONF_ROOMS,
    CONF_TANK,
    CONF_TANK_ACTION,
    CONF_TANK_LITRES,
    CONF_TANK_SETPOINT,
    CONF_TAP_KWH,
    CONF_THERMOSTATS,
    DOMAIN,
    FIT_DAYS,
    HEAT_SMOOTHING,
    HOUSE_OPTIONS,
    PLAN_INTERVAL,
    PLAN_MAX_AGE,
    ROOM_SHIFT_INTERVAL,
    SET_COMFORT_WEIGHT,
    SET_CONTROL_ROOMS,
    SET_CONTROL_TANK,
    SET_ROOM_ABOVE,
    SET_ROOM_BELOW,
    SET_TANK_MAXIMUM,
    SET_TANK_MINIMUM,
    STRATEGY_HOURS,
    STRATEGY_INTERVAL,
    TANK_RESEND,
)
from .domain.cop import WaterCop
from .domain.fit import fit_params, make_segments
from .domain.house import HousePlan, Rooms, make_house_plan, tap_heat
from .domain.messages import house_text
from .domain.tank import Tank, WaterHeatPump
from .domain.thermal import HOUSE_PARAMS, advance
from .domain.thermostat import follow
from .domain.timeline import corrected_outdoor
from .history import STEP, async_history_rows
from .memory import Memory, MemoryStore

_LOGGER = logging.getLogger(__name__)

KWH_PER_LITRE = 0.00116  # per °C
STALE = timedelta(hours=12)  # a steady house shows the same value for hours
PRIOR_WEIGHT = 0.02

type HouseConfigEntry = ConfigEntry[HouseCoordinator]


@dataclass(frozen=True, slots=True)
class HouseSnapshot:
    """What the house's entities show."""

    indoor: float | None
    outdoor: float | None
    tank: float | None
    target: float | None  # mean of the users' setpoints
    mass: float | None
    plan: HousePlan | None
    plan_text: str
    plan_at: datetime | None
    room_offset: float | None  # what the plan wants
    tank_target: float | None
    cop: float | None
    heat_price: float | None
    remembered: tuple[str, ...] = ()


def _setpoint(hass: HomeAssistant, entity_id: str) -> tuple[float, float] | None:
    """Return a thermostat's setpoint and step, or None unless it heats."""
    state = hass.states.get(entity_id)
    if state is None or state.state not in ("heat", "auto", "heat_cool"):
        return None
    value = state.attributes.get("temperature")
    step = state.attributes.get("target_temp_step")
    if not isinstance(value, int | float) or not math.isfinite(value):
        return None
    return float(value), float(step) if isinstance(step, int | float) and step else 0.5


async def _set_thermostat(hass: HomeAssistant, entity_id: str, value: float) -> None:
    await hass.services.async_call(
        "climate",
        "set_temperature",
        {"entity_id": entity_id, "temperature": value},
        blocking=True,
    )


async def async_give_back(hass: HomeAssistant, memory: Memory) -> None:
    """Return shifted thermostats to their users' setpoints."""
    for entity_id, known in memory.thermostats.items():
        found = _setpoint(hass, entity_id)
        if found is None or abs(found[0] - known.sent) >= 0.05:
            continue  # off, or changed by its user
        try:
            await _set_thermostat(hass, entity_id, known.base)
        except HomeAssistantError as err:
            _LOGGER.warning("Could not restore %s: %s", entity_id, err)


class HouseCoordinator(BaseCoordinator[HouseSnapshot]):
    """One house with a tank."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, store: MemoryStore
    ) -> None:
        """Set up from the entry's entities and options."""
        super().__init__(hass, entry, store, HOUSE_OPTIONS)
        self._plan: HousePlan | None = None
        self._offset = 0.0
        self._offset_at: datetime | None = None
        self._tank_sent: tuple[float, datetime] | None = None
        self._tank_controlled = False
        self._strategy_sent: tuple[datetime | None, datetime] | None = None

    @property
    def thermostats(self) -> list[str]:
        """The room thermostats."""
        return list(self.conf[CONF_THERMOSTATS])

    @property
    def indoor_entities(self) -> list[str]:
        """The room temperature sensors."""
        return list(self.conf[CONF_ROOMS])

    @property
    def has_plan(self) -> bool:
        """Whether there is a plan."""
        return self._plan is not None

    @property
    def pump(self) -> WaterHeatPump:
        """The heat pump as set in the options."""
        return WaterHeatPump(
            cop=WaterCop(float(self.conf[CONF_EFFICIENCY]) / 100),
            max_heat=float(self.conf[CONF_MAX_HEAT]),
        )

    @property
    def tank(self) -> Tank:
        """The tank as set in the options and settings."""
        backup = float(self.conf[CONF_BACKUP])
        minimum = max(float(self.settings[SET_TANK_MINIMUM]), backup + 1)
        return Tank(
            capacity=float(self.conf[CONF_TANK_LITRES]) * KWH_PER_LITRE,
            minimum=minimum,
            maximum=max(float(self.settings[SET_TANK_MAXIMUM]), minimum),
            backup=backup,
        )

    # --- learning ------------------------------------------------------------

    async def async_fit(self) -> None:
        """Learn the heat model from the last days of recorded history."""
        memory = self.store.memory
        now = dt_util.utcnow()
        memory.fit.at = now
        if not self.conf.get(CONF_POWER):
            memory.fit.message = "The heat pump's power sensor is needed to learn."
            self.store.save()
            return
        rows = await async_history_rows(
            self.hass,
            self.indoor_entities,
            self.conf[CONF_OUTDOOR],
            self.conf[CONF_POWER],
            now - timedelta(days=FIT_DAYS),
            now,
        )
        segments = make_segments(
            rows,
            STEP,
            self.pump.cop.curve(self.tank.minimum + self.pump.supply_above_tank),
            stale=STALE,
            smooth=HEAT_SMOOTHING,
            other_heat_kw=float(self.conf[CONF_TAP_KWH]) / 24,
        )
        result = await self.hass.async_add_executor_job(
            lambda: fit_params(
                segments,
                memory.params,
                STEP / timedelta(hours=1),
                prior=HOUSE_PARAMS,
                prior_weight=PRIOR_WEIGHT,
            )
        )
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
        await self.async_request_refresh()

    # --- the minute ----------------------------------------------------------

    async def _async_update_data(self) -> HouseSnapshot:
        now = dt_util.utcnow()
        self._remembered = []
        rooms = [self._reading(e, now) for e in self.indoor_entities]
        known = [r for r in rooms if r is not None]
        indoor = sum(known) / len(known) if known else None
        outdoor = corrected_outdoor(*self._outdoor(now))
        tank = self._reading(self.conf[CONF_TANK], now)
        target = self._target()
        mass = self._update_mass(now, indoor, outdoor)
        await self._async_plan(now, indoor, mass, outdoor, tank, target)

        plan = self._plan
        if plan and self._plan_at and now - self._plan_at > PLAN_MAX_AGE:
            plan = None  # a sensor or the prices are missing
        offset = tank_target = None
        if plan and plan.room_setpoint_now is not None:
            offset = round(plan.room_setpoint_now - plan.rooms.limits.target, 2)
            # A paused heat pump is asked for the minimum, not for nothing:
            # the tank cools as planned, but never into cold tap water.
            tank_target = plan.tank_target_now or plan.tank.tank.minimum
        self._act(now, plan, offset, tank_target)

        cop = None
        if outdoor is not None:
            supply = (tank_target or self.tank.minimum) + self.pump.supply_above_tank
            cop = self.pump.cop(outdoor, supply)
        price = self._price_now(now)
        return HouseSnapshot(
            indoor=None if indoor is None else round(indoor, 2),
            outdoor=outdoor,
            tank=tank,
            target=None if target is None else round(target, 2),
            mass=None if mass is None else round(mass, 2),
            plan=plan,
            plan_text=house_text(plan, self.language, dt_util.get_default_time_zone()),
            plan_at=self._plan_at,
            room_offset=offset,
            tank_target=tank_target,
            cop=None if cop is None else round(cop, 2),
            heat_price=None if price is None or not cop else price / cop,
            remembered=tuple(self._remembered),
        )

    def _target(self) -> float | None:
        """Mean of the setpoints the users chose, without the plan's shifts."""
        tracked = self.store.memory.thermostats
        bases = []
        for entity_id in self.thermostats:
            found = _setpoint(self.hass, entity_id)
            if entity_id in tracked:
                bases.append(tracked[entity_id].base)
            elif found is not None:
                bases.append(found[0])
        return sum(bases) / len(bases) if bases else None

    def _update_mass(
        self, now: datetime, indoor: float | None, outdoor: float | None
    ) -> float | None:
        memory = self.store.memory
        if indoor is None or outdoor is None:
            return memory.mass
        if memory.mass is None or memory.mass_at is None:
            memory.mass, memory.mass_at = indoor, now
            return indoor
        hours = min((now - memory.mass_at).total_seconds() / 3600, 1.0)
        if hours > 0:
            # The air is measured; heat that keeps it there is not needed.
            keep = memory.params.loss * (indoor - outdoor)
            _, mass = advance(memory.params, indoor, memory.mass, outdoor, keep, hours)
            memory.mass, memory.mass_at = float(mass), now
            self.store.save()
        return memory.mass

    async def _async_plan(
        self,
        now: datetime,
        indoor: float | None,
        mass: float | None,
        outdoor: float | None,
        tank_now: float | None,
        target: float | None,
    ) -> None:
        await self._async_weather(now)
        due = self._plan_at is None or now - self._plan_at >= PLAN_INTERVAL
        if not (due or self._plan_dirty):
            return
        if indoor is None or tank_now is None or target is None or outdoor is None:
            return
        hours = self._hours(now, outdoor)
        if not hours:
            return
        s = self.settings
        rooms = Rooms(
            target=target,
            below=float(s[SET_ROOM_BELOW]),
            above=float(s[SET_ROOM_ABOVE]),
            floor_max_heat=float(self.conf[CONF_MAX_HEAT]),
        )
        tank, pump = self.tank, self.pump
        params = self.store.memory.params
        taps = tap_heat(
            hours, float(self.conf[CONF_TAP_KWH]), dt_util.get_default_time_zone()
        )
        weight = float(s[SET_COMFORT_WEIGHT])
        self._plan = await self.hass.async_add_executor_job(
            lambda: make_house_plan(
                hours,
                air=indoor,
                mass=mass if mass is not None else indoor,
                params=params,
                rooms=rooms,
                tank_temperature=min(max(tank_now, 20.0), 70.0),
                tank=tank,
                pump=pump,
                tap_kwh=taps,
                comfort_weight=weight,
            )
        )
        self._plan_at = now
        self._plan_dirty = False

    # --- acting --------------------------------------------------------------

    def _act(
        self,
        now: datetime,
        plan: HousePlan | None,
        offset: float | None,
        tank_target: float | None,
    ) -> None:
        if self._action and not self._action.done():
            return
        jobs = [
            *self._room_jobs(now, offset),
            *self._strategy_jobs(now, plan),
            *self._tank_jobs(now, tank_target),
        ]
        if jobs:
            self._action = self.config_entry.async_create_background_task(
                self.hass, self._async_run(jobs), f"{DOMAIN} house control"
            )

    async def _async_run(self, jobs: list[Coroutine[Any, Any, None]]) -> None:
        for job in jobs:
            try:
                await job
            except HomeAssistantError as err:
                _LOGGER.warning("House command failed: %s", err)

    def _room_jobs(
        self, now: datetime, wanted: float | None
    ) -> list[Coroutine[Any, Any, None]]:
        control = bool(self.settings[SET_CONTROL_ROOMS])
        memory = self.store.memory
        if not control or wanted is None:
            self._offset, self._offset_at = 0.0, None
        elif wanted != self._offset and (
            self._offset_at is None or now - self._offset_at >= ROOM_SHIFT_INTERVAL
        ):
            self._offset, self._offset_at = wanted, now
        jobs = []
        before = dict(memory.thermostats)
        for entity_id in self.thermostats if control else list(memory.thermostats):
            found = _setpoint(self.hass, entity_id)
            if found is None:
                continue
            state, send = follow(
                memory.thermostats.get(entity_id),
                found[0],
                self._offset,
                float(self.conf[CONF_ROOM_LOW]),
                float(self.conf[CONF_ROOM_HIGH]),
                found[1],
            )
            memory.thermostats[entity_id] = state
            if send is not None:
                jobs.append(_set_thermostat(self.hass, entity_id, send))
            elif not control:
                del memory.thermostats[entity_id]  # back at the user's setpoint
        if memory.thermostats != before:
            self.store.save()
        return jobs

    def _strategy_jobs(
        self, now: datetime, plan: HousePlan | None
    ) -> list[Coroutine[Any, Any, None]]:
        """Hand the hours ahead to a controller that follows them on its own.

        Nothing is sent without a fresh plan: the controller then keeps the
        last one to its end and goes on by its own rules. Turning control off
        clears it.
        """
        name = str(self.conf.get(CONF_TANK_ACTION) or "").strip()
        domain, _, service = name.partition(".")
        if not service or not self.hass.services.has_service(domain, service):
            return []
        if not self.settings[SET_CONTROL_TANK]:
            if self._strategy_sent is None:
                return []
            self._strategy_sent = None
            return [self._send_strategy(domain, service, now, [])]
        if plan is None or not plan.steps:
            return []
        sent = self._strategy_sent
        if sent and (sent[0] == self._plan_at or now - sent[1] < STRATEGY_INTERVAL):
            return []
        self._strategy_sent = (self._plan_at, now)
        start, targets = plan.strategy(STRATEGY_HOURS)
        return [self._send_strategy(domain, service, start, targets)]

    async def _send_strategy(
        self, domain: str, service: str, start: datetime, targets: list[float]
    ) -> None:
        await self.hass.services.async_call(
            domain,
            service,
            {"start": int(start.timestamp()), "step_minutes": 60, "targets": targets},
            blocking=True,
        )

    def _tank_jobs(
        self, now: datetime, wanted: float | None
    ) -> list[Coroutine[Any, Any, None]]:
        entity_id = self.conf.get(CONF_TANK_SETPOINT)
        control = bool(self.settings[SET_CONTROL_TANK])
        released = self._tank_controlled and not control
        self._tank_controlled = control
        if not entity_id or not (control or released):
            return []
        current = _number(self.hass, entity_id)
        if current is None:
            return []
        value = wanted if control and wanted is not None else self.tank.minimum
        state = self.hass.states.get(entity_id)
        attributes = state.attributes if state else {}
        value = min(
            max(value, float(attributes.get("min", value))),
            float(attributes.get("max", value)),
        )
        if abs(current - value) < 0.05:
            return []
        if (
            self._tank_sent
            and self._tank_sent[0] == value
            and now - self._tank_sent[1] < TANK_RESEND
        ):
            return []
        self._tank_sent = (value, now)
        return [self._set_tank(entity_id, value)]

    async def _set_tank(self, entity_id: str, value: float) -> None:
        await self.hass.services.async_call(
            "number",
            "set_value",
            {"entity_id": entity_id, "value": value},
            blocking=True,
        )
