"""What a plain thermostat would have cost, to compare the planner with.

A copy of the building is heated in the model by a thermostat that keeps
the target around the clock, with the same weather, prices and heat pump.
The saving is its cost minus the real one. Heat left in the real building
beyond the copy's is worth what the thermostat paid for its heat, so filling
the building before a dear day does not look like a loss.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Final

from .cop import part_load_factor
from .planner import Machine
from .thermal import ThermalParams, advance, run_controlled

HYSTERESIS: Final = 0.5  # °C above the target where the thermostat stops
MAX_GAP_H: Final = 1.0  # longer without data: start the copy over


@dataclass(slots=True)
class Baseline:
    """The thermostat's building and both running totals."""

    air: float | None = None
    mass: float | None = None
    heating: bool = True
    at: datetime | None = None
    since: datetime | None = None
    cost: float = 0.0  # EUR, thermostat
    kwh: float = 0.0
    heat_kwh: float = 0.0
    actual_cost: float = 0.0  # EUR, measured
    actual_kwh: float = 0.0
    stored_kwh: float = 0.0  # heat in the real building beyond the copy's

    @property
    def saved(self) -> float | None:
        """EUR saved so far, or ``None`` before anything was counted."""
        if self.since is None:
            return None
        heat_price = self.cost / self.heat_kwh if self.heat_kwh > 0 else 0.0
        return self.cost - self.actual_cost + self.stored_kwh * heat_price

    def pause(self) -> None:
        """Stop counting; the copy starts over from the real building."""
        self.at = None

    def update(
        self,
        now: datetime,
        *,
        air: float,
        mass: float,
        outdoor: float,
        target: float,
        price: float,
        power_kw: float,
        params: ThermalParams,
        machine: Machine,
    ) -> None:
        """Count the time since the last update."""
        hours = (now - self.at).total_seconds() / 3600 if self.at else 0.0
        fresh = self.at is None or self.air is None or self.mass is None
        self.at = now
        if fresh or not 0 <= hours <= MAX_GAP_H:
            # Keep the heat difference counted so far: it was already bought.
            lead = self.stored_kwh / (params.air_capacity + params.mass_capacity)
            self.air, self.mass = air - lead, mass - lead
            self.since = self.since or now
            return
        if hours == 0 or self.air is None or self.mass is None:
            return
        if self.air >= target + HYSTERESIS:
            self.heating = False
        elif self.air <= target:
            self.heating = True
        if self.heating:
            top = machine.max_heat(outdoor)
            result = run_controlled(
                params,
                self.air,
                self.mass,
                outdoor,
                target,
                machine.min_share * top,
                top,
                hours,
                substeps=1,
            )
            self.air, self.mass = float(result.air), float(result.mass)
            heat = float(result.heat_kwh)
            cop = machine.cop(outdoor) * float(
                part_load_factor(result.output_share, machine.part_load_bonus)
            )
            used = heat / cop
            used += float(machine.fan_kw(used / hours)) * hours
            self.heat_kwh += heat
            self.kwh += used
            self.cost += used * price
        else:
            new_air, new_mass = advance(
                params, self.air, self.mass, outdoor, 0.0, hours
            )
            self.air, self.mass = float(new_air), float(new_mass)
        self.actual_kwh += power_kw * hours
        self.actual_cost += power_kw * hours * price
        self.stored_kwh = params.air_capacity * (
            air - self.air
        ) + params.mass_capacity * (mass - self.mass)
