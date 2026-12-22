"""When to charge the water tank, and how hot.

An air-to-water heat pump that charges a tank can store heat as water
temperature: charge hotter in cheap hours, let the tank cool in dear ones.
But hotter water costs efficiency, so storing only pays when the price
difference beats the lost COP. This module plans that trade-off over the
hours ahead with dynamic programming over the tank temperature.

Each hour the heat pump either is *blocked* (no heat) or aims the tank at
one of the allowed temperatures. The tank loses the heat the house and the
tap water take (``demand``) plus a small standing loss. The plan never lets
the tank fall below ``backup`` (where the immersion heater would take over
at COP 1, which is charged as such) and penalises every degree below
``minimum`` (the coldest that still gives good tap water).

Units: °C, kWh, kW, hours, EUR.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import IntEnum
from typing import Final

import numpy as np
from numpy.typing import NDArray

from .cop import WaterCop
from .timeline import PlanHour

GRID_STEP: Final = 0.25
BIG: Final = 1e6
TAP_PENALTY: Final = 0.5  # EUR per degree-hour below the minimum (tap water)


class TankMode(IntEnum):
    """What the heat pump does in an hour."""

    BLOCK = 0  # no heat; the tank cools
    CHARGE = 1  # aim the tank at the hour's temperature


@dataclass(frozen=True, slots=True)
class Tank:
    """The storage tank and the temperatures it may have."""

    capacity: float  # kWh per °C (litres * 0.00116)
    minimum: float = 47.0  # coldest top temperature with good tap water
    maximum: float = 55.0  # hottest it may be charged
    backup: float = 42.0  # the immersion heater starts below this
    standing_loss: float = 0.003  # kW per °C above the room it stands in
    room: float = 20.0
    step: float = 1.0  # °C between the allowed charge temperatures

    def __post_init__(self) -> None:
        """Keep the temperatures in order."""
        if not self.capacity > 0:
            raise ValueError("capacity must be positive")
        if not self.backup < self.minimum <= self.maximum:
            raise ValueError("need backup < minimum <= maximum")

    def targets(self) -> list[float]:
        """Temperatures the heat pump may aim the tank at."""
        count = round((self.maximum - self.minimum) / self.step)
        return [self.minimum + i * self.step for i in range(count + 1)]


@dataclass(frozen=True, slots=True)
class WaterHeatPump:
    """The heat pump that charges the tank."""

    cop: WaterCop
    max_heat: float = 6.0  # kW at full speed
    supply_above_tank: float = 3.0  # the supply is this much warmer than the tank


@dataclass(frozen=True, slots=True)
class TankStep:
    """One hour of the tank plan."""

    start: object
    hours: float
    mode: TankMode
    target: float | None  # what the heat pump aims at; None when blocked
    tank: float  # temperature at the end of the hour
    heat_kwh: float
    electricity_kwh: float  # heat pump and, if needed, immersion heater
    cost: float
    price: float
    cop: float | None


@dataclass(frozen=True, slots=True)
class TankPlan:
    """The chosen hours."""

    steps: tuple[TankStep, ...]
    tank: Tank

    @property
    def target_now(self) -> float | None:
        """Charge temperature for the first hour; None when blocked."""
        return self.steps[0].target if self.steps else None

    def cost_within(self, hours: float) -> float:
        """Electricity cost (EUR) of the first ``hours``."""
        total, elapsed = 0.0, 0.0
        for step in self.steps:
            if elapsed >= hours:
                break
            total += step.cost
            elapsed += step.hours
        return total


@dataclass(frozen=True, slots=True)
class _Result:
    tank: NDArray[np.float64]
    heat: NDArray[np.float64]
    electricity: NDArray[np.float64]
    penalty: NDArray[np.float64]


class _Model:
    def __init__(
        self,
        hours: Sequence[PlanHour],
        demand: Sequence[float],
        tank: Tank,
        pump: WaterHeatPump,
    ) -> None:
        self.hours, self.demand, self.tank, self.pump = hours, demand, tank, pump
        mid = (tank.minimum + tank.maximum) / 2 + pump.supply_above_tank
        effective = sorted(h.price / pump.cop(h.outdoor, mid) for h in hours)
        self.median_heat_price = max(effective[len(effective) // 2], 1e-4)

    def step(
        self, index: int, temp: NDArray[np.float64], target: float | None
    ) -> _Result:
        hour, tank, pump = self.hours[index], self.tank, self.pump
        need = self.demand[index] + tank.standing_loss * (temp - tank.room) * hour.hours
        if target is None:
            heat = np.zeros_like(temp)
        else:
            wanted = (target - temp) * tank.capacity + need
            heat = np.clip(wanted, 0.0, pump.max_heat * hour.hours)
        after = temp + (heat - need) / tank.capacity
        supply = np.maximum(temp, after) + pump.supply_above_tank
        cop = np.array([pump.cop(hour.outdoor, s) for s in np.ravel(supply)])
        electricity = heat / cop.reshape(np.shape(heat))
        # Below the backup temperature the immersion heater tops up at COP 1.
        short = np.maximum(tank.backup - after, 0.0) * tank.capacity
        electricity = electricity + short
        after = np.maximum(after, tank.backup)
        penalty = TAP_PENALTY * np.maximum(tank.minimum - after, 0.0) * hour.hours
        return _Result(after, heat + short, electricity, penalty)

    def terminal(self, temp: NDArray[np.float64]) -> NDArray[np.float64]:
        """Worth of the heat left: what it costs to make; less above the minimum."""
        missing = (self.tank.minimum - temp) * self.tank.capacity
        worth = np.where(missing > 0, missing, 0.5 * missing)
        return np.asarray(worth * self.median_heat_price, dtype=float)


def make_tank_plan(
    hours: Sequence[PlanHour],
    demand: Sequence[float],
    temperature: float,
    tank: Tank,
    pump: WaterHeatPump,
) -> TankPlan:
    """Plan the tank from its ``temperature`` now.

    ``demand`` is the heat (kWh) taken from the tank in each hour, by the
    floor heating and the tap water.
    """
    if len(demand) != len(hours):
        raise ValueError("one demand value per hour is needed")
    if not hours:
        return TankPlan((), tank)
    model = _Model(hours, demand, tank, pump)
    low = min(tank.backup, temperature) - 0.5
    high = max(tank.maximum, temperature) + 0.5
    grid = np.arange(low, high + 1e-9, GRID_STEP, dtype=np.float64)
    choices: list[float | None] = [None, *tank.targets()]

    values: list[NDArray[np.float64]] = [model.terminal(grid)]
    for index in reversed(range(len(hours))):
        upcoming = values[0]
        price = hours[index].price
        totals = []
        for target in choices:
            r = model.step(index, grid, target)
            future = np.interp(r.tank, grid, upcoming)
            totals.append(r.electricity * price + r.penalty + future)
        values.insert(0, np.asarray(np.minimum.reduce(totals), dtype=float))

    steps: list[TankStep] = []
    temp = np.array([temperature], dtype=float)
    for index, hour in enumerate(hours):
        best: tuple[float, int, float | None, _Result] | None = None
        for order, target in enumerate(choices):
            r = model.step(index, temp, target)
            total = float(
                r.electricity[0] * hour.price
                + r.penalty[0]
                + np.interp(r.tank, grid, values[index + 1])[0]
            )
            # Ties go to the cooler choice: same cost, better for the machine.
            if best is None or total < best[0] - 1e-9:
                best = (total, order, target, r)
        assert best is not None
        _, _, target, r = best
        heat = float(r.heat[0])
        electricity = float(r.electricity[0])
        steps.append(
            TankStep(
                start=hour.start,
                hours=hour.hours,
                mode=TankMode.BLOCK if target is None else TankMode.CHARGE,
                target=target,
                tank=float(r.tank[0]),
                heat_kwh=heat,
                electricity_kwh=electricity,
                cost=electricity * hour.price,
                price=hour.price,
                cop=heat / electricity if electricity > 1e-9 else None,
            )
        )
        temp = r.tank
    return TankPlan(tuple(steps), tank)
