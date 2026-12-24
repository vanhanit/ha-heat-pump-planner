"""What to do right now: rules first, then the plan.

The rules, in order (the first that matches wins):

1. No indoor temperature: change nothing.
2. Below the minimum temperature: heat.
3. Door open for a while: off.
4. Above the upper limit (+0.5 °C): off.
5. Minimum run time not reached: keep running.
6. Minimum pause not reached: stay off.
7. Comfort mode or preheating before arrival: heat up to the comfort band.
8. The sun heats the building: off while above the lower limit.
9. Below the lower limit (humidity protection or minimum): heat.
10. No plan yet: change nothing; no prices: hold the target.
11. The plan: heat or pause.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
import math
from typing import Any, Final

UPPER_MARGIN: Final = 0.5
COMFORT_BAND: Final = 0.5
COMFORT_LOW: Final = 0.3
LOWER_BELOW_TARGET: Final = 0.5
SETPOINT_WAIT_S: Final = 1200
SETPOINT_BAND: Final = 0.5
MAX_TRIM_UP: Final = 2.0  # °C above the base setpoint
FAN_PERIOD_S: Final = 3600  # one interval on and one off at low output
OFFSET_SETTLED_S: Final = 3600  # the setpoint has been the same this long
OFFSET_FOLLOW_H: Final = 24.0  # how slowly the learned offset follows
OFFSET_RANGE: Final = 3.0  # °C from the option at most


class Action(StrEnum):
    """What the controller does."""

    HEAT = "heat"
    OFF = "off"
    KEEP = "keep"


class Reason(StrEnum):
    """Why; also the key of the message shown to the user."""

    SENSOR_ERROR = "sensor_error"
    MINIMUM = "minimum"
    DOOR_OPEN = "door_open"
    ABOVE_UPPER = "above_upper"
    MIN_RUN = "min_run"
    MIN_OFF = "min_off"
    COMFORT = "comfort"
    PREHEAT = "preheat"
    SUN = "sun"
    HUMIDITY = "humidity"
    BELOW_LOWER = "below_lower"
    NO_PLAN = "no_plan"
    NO_PRICES_HEAT = "no_prices_heat"
    NO_PRICES_OFF = "no_prices_off"
    PLAN_HEAT = "plan_heat"
    PLAN_OFF = "plan_off"


@dataclass(frozen=True, slots=True)
class Band:
    """Temperatures the rules use (indoor air, °C)."""

    target: float  # the comfort temperature in comfort mode
    lower: float
    upper: float
    humidity_floor: float | None = None

    @property
    def humidity_rules(self) -> bool:
        """Whether humidity protection sets the lower limit."""
        return self.humidity_floor is not None and (
            self.humidity_floor >= self.lower - 0.05
        )


def make_band(
    *,
    target: float,
    comfort_temperature: float,
    comfort: bool,
    upper_margin: float,
    minimum: float,
    humidity_floor: float | None = None,
) -> Band:
    """Return the band around the target, or around the comfort temperature."""
    if comfort:
        wanted = comfort_temperature
        upper = wanted + COMFORT_BAND
        lower = wanted - COMFORT_LOW
    else:
        wanted = target
        upper = target + upper_margin
        lower = min(minimum, target - LOWER_BELOW_TARGET)
    if humidity_floor is not None:
        lower = max(lower, humidity_floor)
    lower = min(lower, upper - 1.0)
    return Band(wanted, lower, upper, humidity_floor)


@dataclass(frozen=True, slots=True)
class Situation:
    """Everything the rules look at."""

    indoor: float | None
    running: bool
    since_change_s: float
    band: Band
    minimum: float
    door_open_long: bool = False
    comfort: bool = False
    preheat: bool = False
    sun_heating: bool = False
    plan_ready: bool = True
    plan_hours: int = 0
    plan_heat_now: bool = False
    min_run_s: float = 7200
    min_off_s: float = 1800


@dataclass(frozen=True, slots=True)
class Decision:
    """The action, why, and values for the message."""

    action: Action
    reason: Reason
    values: dict[str, Any] = field(default_factory=dict)


def decide(s: Situation) -> Decision:  # noqa: PLR0911, PLR0912 - one return per rule
    """Apply the rules in order."""
    band = s.band
    indoor = s.indoor
    if indoor is None or not math.isfinite(indoor):
        return Decision(Action.KEEP, Reason.SENSOR_ERROR)
    values: dict[str, Any] = {"indoor": round(indoor, 1)}
    if indoor < s.minimum:
        return Decision(Action.HEAT, Reason.MINIMUM, values | {"limit": s.minimum})
    if s.door_open_long:
        return Decision(Action.OFF, Reason.DOOR_OPEN, values)
    if indoor >= band.upper + UPPER_MARGIN:
        limit = round(band.upper + UPPER_MARGIN, 1)
        return Decision(Action.OFF, Reason.ABOVE_UPPER, values | {"limit": limit})
    if s.running and s.since_change_s < s.min_run_s:
        left = s.min_run_s - s.since_change_s
        return Decision(Action.KEEP, Reason.MIN_RUN, values | {"seconds_left": left})
    if not s.running and s.since_change_s < s.min_off_s:
        left = s.min_off_s - s.since_change_s
        return Decision(Action.KEEP, Reason.MIN_OFF, values | {"seconds_left": left})
    if (s.comfort or s.preheat) and indoor < band.upper:
        reason = Reason.PREHEAT if s.preheat and not s.comfort else Reason.COMFORT
        return Decision(Action.HEAT, reason, values)
    if s.sun_heating and indoor > band.lower:
        return Decision(Action.OFF, Reason.SUN, values)
    if indoor < band.lower:
        reason = Reason.HUMIDITY if band.humidity_rules else Reason.BELOW_LOWER
        limit = round(band.lower, 1)
        return Decision(Action.HEAT, reason, values | {"limit": limit})
    if not s.plan_ready:
        return Decision(Action.KEEP, Reason.NO_PLAN, values)
    if s.plan_hours == 0:
        if indoor < band.target:
            return Decision(Action.HEAT, Reason.NO_PRICES_HEAT, values)
        return Decision(Action.OFF, Reason.NO_PRICES_OFF, values)
    if s.plan_heat_now:
        return Decision(Action.HEAT, Reason.PLAN_HEAT, values)
    return Decision(Action.OFF, Reason.PLAN_OFF, values)


def setpoint_base(
    aim: float, offset: float, lowest: float, highest: float, step: float
) -> float:
    """Heat pump setpoint for an air temperature of ``aim``.

    The heat pump regulates on its own sensor, which shows ``offset`` °C
    more than the room. Rounded to the nearest step: rounding up made the
    room overshoot the plan and the heat pump stop and start.
    """
    step = step if step > 0 else 0.5
    rounded = math.floor((aim + offset) / step + 0.5) * step
    return min(max(rounded, lowest), highest)


def fan_wanted(*, on: bool, since_s: float, low_output: bool, low_share: float) -> bool:
    """Whether the room fan runs while the heat pump heats.

    At low output there is little heat to spread, and the fan would be a
    large part of the electricity: it then runs ``low_share`` of each hour.
    """
    if not low_output or low_share >= 1:
        return True
    if on:
        return since_s < low_share * FAN_PERIOD_S
    return since_s >= (1 - low_share) * FAN_PERIOD_S


def learn_offset(
    offset: float, *, option: float, setpoint: float, indoor: float, hours: float
) -> float:
    """Follow how much warmer the heat pump's own sensor reads than the room.

    To be used while the heat pump regulates: its own sensor is then at the
    ``setpoint``, and what the room shows below that is the offset.
    """
    seen = setpoint - indoor
    offset += (1 - math.exp(-hours / OFFSET_FOLLOW_H)) * (seen - offset)
    return min(max(offset, option - OFFSET_RANGE), option + OFFSET_RANGE)


def next_setpoint(
    *,
    base: float,
    previous_base: float | None,
    current: float | None,
    running: bool,
    indoor: float | None,
    aim: float,
    lowest: float,
    highest: float,
    since_change_s: float,
    throttled: bool = False,
    step: float = 1.0,
    wait_s: float = SETPOINT_WAIT_S,
) -> float:
    """Trim the setpoint until the room follows the aim.

    Down while the room overshoots, so the heat pump lowers its output
    itself instead of stopping and starting. Up when the room stays too cold
    although the heat pump holds back (``throttled``): its own sensor then
    reads too warm. One step at a time, ``wait_s`` apart. A new aim starts
    over from its base.
    """
    if not running or indoor is None or current is None or base != previous_base:
        return base
    if since_change_s < wait_s:
        return current
    if indoor > aim + SETPOINT_BAND:
        return max(current - step, lowest)
    if indoor < aim - SETPOINT_BAND:
        if current < base:
            return min(current + step, base)
        if throttled:
            return min(current + step, base + MAX_TRIM_UP, highest)
    return current
