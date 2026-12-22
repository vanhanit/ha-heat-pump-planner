"""A house heated from a water tank: room setpoints and tank charging.

The heat pump charges a tank; floor heating and tap water take heat from
it; room thermostats decide how much heat each room gets. Two things can
move heat in time:

- the **rooms** (air and structure): run the thermostats a little warmer
  before dear hours and a little cooler during them, within the comfort
  band the user allows;
- the **tank**: charge hotter before dear hours, let it cool during them,
  at the price of a lower COP while it is hot.

Planning both at once would need a three-dimensional state. Instead the
rooms are planned first with the two-node heat model (the planner of
``planner.py``), pricing heat at the COP of a tank kept at its minimum,
which gives the heat the floor takes each hour. The tank plan then decides
how to make that heat, plus the tap water, as cheaply as possible.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Final

from .planner import Limits, Machine, Mode, Plan, make_plan
from .tank import Tank, TankMode, TankPlan, WaterHeatPump, make_tank_plan
from .thermal import ThermalParams
from .timeline import PlanHour

# Weight of the daily tap water heat by hour of day: morning and evening
# peaks, a little in between.
TAP_PROFILE: Final[tuple[float, ...]] = (
    0.01, 0.01, 0.01, 0.01, 0.01, 0.02, 0.08, 0.10, 0.06, 0.03, 0.03, 0.03,
    0.03, 0.03, 0.03, 0.03, 0.04, 0.06, 0.08, 0.09, 0.08, 0.06, 0.03, 0.01,
)  # fmt: skip


@dataclass(frozen=True, slots=True)
class Rooms:
    """What the room thermostats may do."""

    target: float  # the wanted room temperature
    below: float = 0.5  # how far under the target the plan may let rooms go
    above: float = 1.0  # how far over the target heat may be stored
    floor_max_heat: float = 6.0  # kW the floor heating can give

    def limits(self) -> Limits:
        """Temperatures for the room plan."""
        return Limits(
            minimum=self.target - self.below,
            target=self.target,
            upper=self.target + self.above,
            soft_margin=0.0,  # people notice; every tenth below the target counts
        )

    def setpoint(self, mode: Mode) -> float:
        """Thermostat setpoint for a planned hour."""
        if mode is Mode.STORE:
            return self.target + self.above
        if mode in (Mode.FLOOR, Mode.OFF):
            return self.target - self.below
        return self.target


@dataclass(frozen=True, slots=True)
class HouseStep:
    """One hour of the house plan."""

    start: datetime
    hours: float
    room_mode: Mode
    room_setpoint: float
    air: float
    tank_mode: TankMode
    tank_target: float | None
    tank: float
    floor_heat_kwh: float
    tap_heat_kwh: float
    electricity_kwh: float
    cost: float
    price: float
    outdoor: float
    forecast: bool


@dataclass(frozen=True, slots=True)
class HousePlan:
    """The rooms and the tank, hour by hour."""

    steps: tuple[HouseStep, ...]
    rooms: Plan
    tank: TankPlan

    @property
    def room_setpoint_now(self) -> float | None:
        """Thermostat setpoint for this hour."""
        return self.steps[0].room_setpoint if self.steps else None

    @property
    def tank_target_now(self) -> float | None:
        """Charge temperature for this hour; None means block the heat pump."""
        return self.steps[0].tank_target if self.steps else None

    def strategy(self, hours: int) -> tuple[datetime, list[float]]:
        """Return the first full hour and the tank targets from it, 0 for rest.

        For a controller that keeps the plan and follows it on its own.
        """
        start = self.steps[0].start.replace(minute=0, second=0, microsecond=0)
        targets = [0.0 if s.tank_target is None else s.tank_target for s in self.steps]
        return start, targets[:hours]

    def cost_within(self, hours: float) -> float:
        """Electricity cost (EUR) of the first ``hours``."""
        return self.tank.cost_within(hours)


def tap_heat(hours: Sequence[PlanHour], daily_kwh: float, zone: tzinfo) -> list[float]:
    """Tap water heat (kWh) taken in each hour, from a typical day."""
    total = sum(TAP_PROFILE)
    return [
        daily_kwh * TAP_PROFILE[h.start.astimezone(zone).hour] / total * h.hours
        for h in hours
    ]


def make_house_plan(
    hours: Sequence[PlanHour],
    *,
    air: float,
    mass: float,
    params: ThermalParams,
    rooms: Rooms,
    tank_temperature: float,
    tank: Tank,
    pump: WaterHeatPump,
    tap_kwh: Sequence[float],
    comfort_weight: float = 1.0,
) -> HousePlan:
    """Plan the room setpoints and the tank charging."""
    supply = tank.minimum + pump.supply_above_tank
    floor = Machine(
        cop=pump.cop.curve(supply),
        # The floor's heat in electricity at the tank's COP: the room plan
        # needs electricity to price it, and kW of heat to limit it.
        max_power_kw=rooms.floor_max_heat / pump.cop(0.0, supply),
        min_share=0.0,  # thermostats switch; no lowest output
        part_load_bonus=0.0,
        start_loss=0.0,
        min_run_hours=1,
    )
    room_plan = make_plan(
        hours, air, mass, params, rooms.limits(), floor, comfort_weight=comfort_weight
    )
    floor_heat = [s.heat_kwh for s in room_plan.steps]
    demand = [f + t for f, t in zip(floor_heat, tap_kwh, strict=True)]
    tank_plan = make_tank_plan(hours, demand, tank_temperature, tank, pump)
    steps = tuple(
        HouseStep(
            start=h.start,
            hours=h.hours,
            room_mode=r.mode,
            room_setpoint=rooms.setpoint(r.mode),
            air=r.air,
            tank_mode=t.mode,
            tank_target=t.target,
            tank=t.tank,
            floor_heat_kwh=r.heat_kwh,
            tap_heat_kwh=tap,
            electricity_kwh=t.electricity_kwh,
            cost=t.cost,
            price=h.price,
            outdoor=h.outdoor,
            forecast=h.forecast,
        )
        for h, r, t, tap in zip(
            hours, room_plan.steps, tank_plan.steps, tap_kwh, strict=True
        )
    )
    return HousePlan(steps, room_plan, tank_plan)
