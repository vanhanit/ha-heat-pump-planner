"""The cheapest way to keep the building warm enough over the coming days.

Dynamic programming over the hours ahead. The state is the air and the
structure temperature (a grid) and how long the heat pump has run (minimum
run time). Each hour the heat pump can be:

- ``OFF``: no heat, the building cools;
- ``HOLD``: aim at the target temperature;
- ``STORE``: aim at the upper limit, to store heat before dearer hours;
- ``FLOOR``: aim at the lowest temperature it can hold (dear hours).

An hour costs the electricity it uses at that hour's price, plus a comfort
penalty for being below the target that grows with the square of the
deficit, plus a start loss each time the heat pump starts. Falling below
the hard minimum, or running above the upper limit, is not allowed. Heat
left in the building at the end is worth what it would cost to make at the
median price, and half of that above the target, since it leaks away.

Running always delivers heat: an inverter has a lowest output, so "on" can
never be a free way to wait (the bug of the YAML version).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import IntEnum
import math
from typing import Final

import numpy as np
from numpy.typing import NDArray

from .cop import CopCurve, part_load_factor
from .thermal import HourResult, ThermalParams, advance, run_controlled
from .timeline import PlanHour

type Grid = NDArray[np.float64]

BIG: Final = 1e6
GRID_STEP: Final = 0.5
OVERSHOOT: Final = 0.3  # °C above the upper limit that a run may reach
SOFT_MARGIN: Final = 0.5  # the comfort penalty starts this far below the target
INFEASIBLE_MARGIN: Final = 0.2
LOW_OUTPUT: Final = 0.4  # below this share of the highest power: low output


class Mode(IntEnum):
    """What the heat pump does in an hour."""

    OFF = 0
    HOLD = 1
    STORE = 2
    FLOOR = 3


ON_MODES: Final = (Mode.HOLD, Mode.STORE, Mode.FLOOR)


@dataclass(frozen=True, slots=True)
class Limits:
    """Temperatures of the plan (indoor air, °C)."""

    minimum: float  # never below (frost or humidity protection)
    target: float  # wanted; below it costs comfort
    upper: float  # never store heat above this
    lowest_hold: float = -math.inf  # the heat pump cannot hold the air lower
    soft_margin: float = SOFT_MARGIN  # no comfort cost this far below the target

    def __post_init__(self) -> None:
        """Keep the limits in order."""
        if not self.minimum <= self.upper:
            raise ValueError("the minimum must not be above the upper limit")

    def aim(self, mode: Mode) -> float:
        """Air temperature the heat pump aims at in ``mode``."""
        if mode is Mode.STORE:
            return self.upper
        if mode is Mode.FLOOR:
            return min(max(self.minimum + 0.3, self.lowest_hold), self.upper)
        return min(max(self.target, self.lowest_hold), self.upper)


@dataclass(frozen=True, slots=True)
class Machine:
    """The heat pump."""

    cop: CopCurve = field(default_factory=CopCurve)
    max_power_kw: float = 1.8  # electricity at full output
    min_share: float = 0.3  # lowest output, share of the maximum heat
    part_load_bonus: float = 0.25
    start_loss: float = 0.2  # share of an hour at full power lost per start
    min_run_hours: int = 2
    extra_kw: float = 0.0  # a room fan that runs along with it
    extra_low_share: float = 1.0  # part of the time the fan runs at low output

    def fan_kw(self, power_kw: Grid | float) -> Grid:
        """Mean power of the room fan while the heat pump uses ``power_kw``."""
        low = np.asarray(power_kw) < LOW_OUTPUT * self.max_power_kw
        return np.asarray(
            self.extra_kw * np.where(low, self.extra_low_share, 1.0), dtype=float
        )

    def max_heat(self, outdoor: float) -> float:
        """Most heat (kW) at ``outdoor`` °C."""
        return self.max_power_kw * self.cop(outdoor)


@dataclass(frozen=True, slots=True)
class PlanStep:
    """One hour of the plan."""

    start: datetime
    hours: float
    mode: Mode
    air: float  # at the end of the hour
    mass: float
    heat_kwh: float
    electricity_kwh: float
    cost: float  # EUR, electricity only
    price: float  # EUR/kWh
    outdoor: float
    forecast: bool

    @property
    def on(self) -> bool:
        """Whether the heat pump runs."""
        return self.mode is not Mode.OFF


@dataclass(frozen=True, slots=True)
class Plan:
    """The chosen hours and what they lead to."""

    steps: tuple[PlanStep, ...]
    infeasible: bool
    limits: Limits

    @property
    def heat_now(self) -> bool:
        """Whether the first hour heats."""
        return bool(self.steps) and self.steps[0].on

    @property
    def mode_now(self) -> Mode | None:
        """Mode of the first hour."""
        return self.steps[0].mode if self.steps else None

    @property
    def next_start(self) -> datetime | None:
        """Start of the first heating hour."""
        return next((s.start for s in self.steps if s.on), None)

    @property
    def next_stop(self) -> datetime | None:
        """Start of the first hour off after heating now."""
        if not self.heat_now:
            return None
        return next((s.start for s in self.steps if not s.on), None)

    @property
    def run_peak(self) -> float | None:
        """Highest air temperature of the run going on now."""
        peak = None
        for step in self.steps:
            if not step.on:
                break
            peak = step.air if peak is None else max(peak, step.air)
        return peak

    @property
    def heating_hours(self) -> int:
        """How many hours heat."""
        return sum(1 for s in self.steps if s.on)

    def cost_within(self, hours: float) -> float:
        """Electricity cost (EUR) of the first ``hours``."""
        total = 0.0
        elapsed = 0.0
        for step in self.steps:
            if elapsed >= hours:
                break
            total += step.cost
            elapsed += step.hours
        return total


@dataclass(frozen=True, slots=True)
class _Outcome:
    air: Grid
    mass: Grid
    heat: Grid
    electricity: Grid
    penalty: Grid  # comfort and limit penalty


class _Model:
    """Hour outcomes for every mode, on grids or single states."""

    def __init__(
        self,
        hours: Sequence[PlanHour],
        params: ThermalParams,
        limits: Limits,
        machine: Machine,
        comfort_weight: float,
    ) -> None:
        self.hours = hours
        self.params = params
        self.limits = limits
        self.machine = machine
        cops = machine.cop.many([h.outdoor for h in hours])
        effective = sorted(h.price / c for h, c in zip(hours, cops, strict=True))
        self.median_heat_price = max(effective[len(effective) // 2], 1e-4)
        # A degree-hour below the target costs as much as the heat lost by
        # keeping one more degree for an hour, times the comfort weight.
        self.comfort_price = comfort_weight * self.median_heat_price * params.loss

    def outcome(self, index: int, mode: Mode, air: Grid, mass: Grid) -> _Outcome:
        hour = self.hours[index]
        limits = self.limits
        if mode is Mode.OFF:
            new_air, new_mass = advance(
                self.params, air, mass, hour.outdoor, 0.0, hour.hours, substeps=4
            )
            zero = np.zeros_like(air)
            result = HourResult(new_air, new_mass, zero, zero)
        else:
            top = self.machine.max_heat(hour.outdoor)
            result = run_controlled(
                self.params,
                air,
                mass,
                hour.outdoor,
                limits.aim(mode),
                self.machine.min_share * top,
                top,
                hour.hours,
            )
        new_air = np.asarray(result.air, dtype=float)
        cop = self.machine.cop(hour.outdoor) * part_load_factor(
            result.output_share, self.machine.part_load_bonus
        )
        electricity = np.asarray(result.heat_kwh / cop, dtype=float)
        if mode is not Mode.OFF:
            fan = self.machine.fan_kw(electricity / hour.hours)
            electricity = electricity + fan * hour.hours
        deficit = np.maximum(limits.target - limits.soft_margin - new_air, 0.0)
        penalty = self.comfort_price * hour.hours * (deficit + 0.5 * deficit**2)
        penalty = penalty + np.where(new_air < limits.minimum, BIG, 0.0)
        if mode is not Mode.OFF:
            penalty = penalty + np.where(new_air > limits.upper + OVERSHOOT, BIG, 0.0)
        return _Outcome(
            new_air,
            np.asarray(result.mass, dtype=float),
            np.asarray(result.heat_kwh, dtype=float) + 0 * new_air,
            electricity + 0 * new_air,
            penalty,
        )

    def start_cost(self, index: int) -> float:
        hour = self.hours[index]
        return self.machine.start_loss * self.machine.max_power_kw * hour.price

    def terminal(self, air: Grid, mass: Grid) -> Grid:
        target = self.limits.target
        missing = self.params.air_capacity * (target - air) + (
            self.params.mass_capacity * (target - mass)
        )
        worth = np.where(missing > 0, missing, 0.5 * missing)
        return np.asarray(worth * self.median_heat_price, dtype=float)


class _Grid:
    """Regular grid of air and structure temperatures, bilinear lookup."""

    def __init__(self, air_range: tuple[float, float], mass_range: tuple[float, float]):
        self.air: Grid = np.arange(
            air_range[0], air_range[1] + 1e-9, GRID_STEP, dtype=np.float64
        )
        self.mass: Grid = np.arange(
            mass_range[0], mass_range[1] + 1e-9, GRID_STEP, dtype=np.float64
        )
        self.A, self.M = np.meshgrid(self.air, self.mass, indexing="ij")

    def lookup(self, values: Grid, air: Grid, mass: Grid) -> Grid:
        def index(axis: Grid, x: Grid) -> tuple[NDArray[np.intp], Grid]:
            pos = np.clip((x - axis[0]) / GRID_STEP, 0.0, len(axis) - 1.000001)
            low = np.floor(pos).astype(np.intp)
            return low, pos - low

        i, fa = index(self.air, np.asarray(air, dtype=float))
        j, fm = index(self.mass, np.asarray(mass, dtype=float))
        return np.asarray(
            values[i, j] * (1 - fa) * (1 - fm)
            + values[i + 1, j] * fa * (1 - fm)
            + values[i, j + 1] * (1 - fa) * fm
            + values[i + 1, j + 1] * fa * fm,
            dtype=float,
        )


def make_plan(
    hours: Sequence[PlanHour],
    air: float,
    mass: float,
    params: ThermalParams,
    limits: Limits,
    machine: Machine,
    *,
    comfort_weight: float = 1.0,
    running_hours: float | None = None,
) -> Plan:
    """Plan the hours ahead from the current air and structure temperatures.

    ``running_hours`` is how long the heat pump has been running, or
    ``None`` when it is off.
    """
    if not hours:
        return Plan((), infeasible=False, limits=limits)
    model = _Model(hours, params, limits, machine, comfort_weight)
    low = min(limits.minimum - 1.0, air - 0.5, mass - 0.5)
    high = max(limits.upper + 1.0, air + 0.5, mass + 0.5)
    grid = _Grid((low, high), (low, high))
    runs = max(1, machine.min_run_hours)  # run states 0 (off) .. runs (free)
    after_start = min(1, runs)

    # values[i][s]: cheapest cost from the start of hour i in run state s
    terminal = model.terminal(grid.A, grid.M)
    values: list[list[Grid]] = [[terminal] * (runs + 1)]
    for index in reversed(range(len(hours))):
        upcoming = values[0]
        off = model.outcome(index, Mode.OFF, grid.A, grid.M)
        off_total = off.penalty + grid.lookup(upcoming[0], off.air, off.mass)
        on = [model.outcome(index, mode, grid.A, grid.M) for mode in ON_MODES]
        price = hours[index].price

        def best_on(
            state: int,
            on: list[_Outcome] = on,
            price: float = price,
            upcoming: list[Grid] = upcoming,
        ) -> Grid:
            totals = [
                o.electricity * price
                + o.penalty
                + grid.lookup(upcoming[state], o.air, o.mass)
                for o in on
            ]
            return np.asarray(np.minimum.reduce(totals), dtype=float)

        current: list[Grid] = []
        for state in range(runs + 1):
            if state == 0:
                start = best_on(after_start) + model.start_cost(index)
                current.append(np.minimum(off_total, start))
            elif state < runs:
                current.append(best_on(state + 1))
            else:
                current.append(np.minimum(off_total, best_on(runs)))
        values.insert(0, current)

    state = 0 if running_hours is None else min(runs, max(1, math.ceil(running_hours)))
    steps: list[PlanStep] = []
    infeasible = False
    now_air, now_mass = np.array([air]), np.array([mass])
    for index, hour in enumerate(hours):
        upcoming = values[index + 1]
        choices: list[tuple[float, Mode, _Outcome, int]] = []
        if state in (0, runs):
            o = model.outcome(index, Mode.OFF, now_air, now_mass)
            total = o.penalty + grid.lookup(upcoming[0], o.air, o.mass)
            choices.append((float(total[0]), Mode.OFF, o, 0))
        next_state = after_start if state == 0 else min(state + 1, runs)
        extra = model.start_cost(index) if state == 0 else 0.0
        for mode in ON_MODES:
            o = model.outcome(index, mode, now_air, now_mass)
            total = (
                o.electricity * hour.price
                + o.penalty
                + extra
                + grid.lookup(upcoming[next_state], o.air, o.mass)
            )
            choices.append((float(total[0]), mode, o, next_state))
        _, mode, o, state = min(choices, key=lambda c: (c[0], c[1]))
        electricity = float(o.electricity[0])
        steps.append(
            PlanStep(
                start=hour.start,
                hours=hour.hours,
                mode=mode,
                air=float(o.air[0]),
                mass=float(o.mass[0]),
                heat_kwh=float(o.heat[0]),
                electricity_kwh=electricity,
                cost=electricity * hour.price,
                price=hour.price,
                outdoor=hour.outdoor,
                forecast=hour.forecast,
            )
        )
        infeasible = infeasible or float(o.air[0]) < limits.minimum - INFEASIBLE_MARGIN
        now_air, now_mass = o.air, o.mass
    return Plan(tuple(steps), infeasible=infeasible, limits=limits)
