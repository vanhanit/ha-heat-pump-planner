"""Shift a room thermostat by the plan without taking it from its user.

The planner never decides how warm a room should be: it remembers the
user's own setpoint (``base``) and moves the thermostat a little up or down
from it. When somebody turns the thermostat, that becomes the new base, and
it is left alone until the plan next changes its offset.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import math

SAME = 0.05  # °C


@dataclass(frozen=True, slots=True)
class Thermostat:
    """What is known about one thermostat."""

    base: float  # the user's setpoint
    sent: float  # the last setpoint the planner asked for
    confirmed: bool = True  # the thermostat has shown ``sent``
    held: float | None = None  # offset not applied since the user turned it


def follow(
    known: Thermostat | None,
    current: float,
    offset: float,
    low: float,
    high: float,
    step: float = 0.5,
) -> tuple[Thermostat, float | None]:
    """Return the new state and the setpoint to send, if any.

    ``low`` and ``high`` bound what the planner may ask for. A base outside
    them is the user's choice and is kept.
    """
    state = known or Thermostat(current, current)
    if abs(current - state.sent) < SAME:
        state = replace(state, confirmed=True)
    elif state.confirmed:  # it had obeyed, so somebody else changed it
        state = Thermostat(current, current, held=offset)
    if state.held is not None and abs(state.held - offset) >= SAME:
        state = replace(state, held=None)
    shift = 0.0 if state.held is not None else offset
    wanted = state.base + shift
    wanted = min(max(wanted, min(low, state.base)), max(high, state.base))
    if shift:
        wanted = math.floor(wanted / step + 0.5) * step
    if abs(wanted - state.sent) >= SAME:
        return replace(state, sent=wanted, confirmed=False), wanted
    return state, None if state.confirmed else wanted
