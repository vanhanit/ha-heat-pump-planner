"""A two-part heat model of the building: the air and the heavy structure.

Air (with furniture and the light parts of the building) warms quickly;
the floor slab and walls take hours. Heat goes from the air to outside and
between the air and the structure. Heating the air quickly makes the
structure slowly follow, and the structure gives heat back when the heat
pump is off. A one-part model cannot have both, which is why it misjudged
how much heat a warm garage really needs.

    air_capacity · dAir/dt  = heat − loss · (air − outdoor) − coupling · (air − mass)
    mass_capacity · dMass/dt = coupling · (air − mass)

Units: °C, kWh/°C, kW/°C, kW and hours. Steps use backward Euler, which
stays stable for any step length, so learned values can never make a
simulation blow up. Every function works on numbers and numpy arrays.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

import numpy as np
from numpy.typing import NDArray

type Temps = NDArray[np.float64] | float

SUBSTEPS: Final = 12


@dataclass(frozen=True, slots=True)
class ThermalParams:
    """Heat capacities (kWh/°C) and conductances (kW/°C) of a building."""

    air_capacity: float
    mass_capacity: float
    loss: float
    coupling: float

    def __post_init__(self) -> None:
        """Refuse values that make no physical sense."""
        for name in ("air_capacity", "mass_capacity", "loss", "coupling"):
            if not getattr(self, name) > 0:
                raise ValueError(f"{name} must be positive")

    def steady_heat(self, indoor: float, outdoor: float) -> float:
        """Heat (kW) that keeps ``indoor`` when everything has settled."""
        return max(0.0, self.loss * (indoor - outdoor))


# Fitted to a detached garage with a concrete slab (Dec 2026).
DEFAULT_PARAMS: Final = ThermalParams(
    air_capacity=1.0, mass_capacity=7.8, loss=0.078, coupling=0.82
)
# A house with floor heating on timber joists: 45 kWh a day at 21 °C over the
# outdoors (Dec 2026); little thermal mass, so the rooms react within hours.
HOUSE_PARAMS: Final = ThermalParams(
    air_capacity=2.0, mass_capacity=12.0, loss=0.085, coupling=1.2
)


@dataclass(frozen=True, slots=True)
class _Step:
    """Constants of one backward Euler step of length ``dt``."""

    a_gain: float  # coefficient of the new air temperature
    a_keep: float  # air_capacity / dt
    m_keep: float  # weight of the old mass temperature in the new one
    m_air: float  # weight of the new air temperature in the new mass one
    loss: float
    coupling: float

    @classmethod
    def of(cls, p: ThermalParams, dt: float) -> _Step:
        mass_dt = p.mass_capacity / dt
        m_keep = mass_dt / (mass_dt + p.coupling)
        m_air = p.coupling / (mass_dt + p.coupling)
        a_keep = p.air_capacity / dt
        a_gain = a_keep + p.loss + p.coupling - p.coupling * m_air
        return cls(a_gain, a_keep, m_keep, m_air, p.loss, p.coupling)

    def base(self, air: Temps, mass: Temps, outdoor: Temps) -> Temps:
        """Right-hand side without the heat."""
        return (
            self.a_keep * air + self.loss * outdoor + self.coupling * self.m_keep * mass
        )


def advance(
    params: ThermalParams,
    air: Temps,
    mass: Temps,
    outdoor: Temps,
    heat_kw: Temps,
    hours: float,
    substeps: int = 1,
) -> tuple[Temps, Temps]:
    """Temperatures after ``hours`` of constant ``heat_kw``."""
    step = _Step.of(params, hours / substeps)
    for _ in range(substeps):
        air = (step.base(air, mass, outdoor) + heat_kw) / step.a_gain
        mass = step.m_keep * mass + step.m_air * air
    return air, mass


@dataclass(frozen=True, slots=True)
class HourResult:
    """Where a controlled run ends and what it delivered."""

    air: Temps
    mass: Temps
    heat_kwh: Temps
    output_share: Temps  # mean share of the maximum heat, 0–1


def run_controlled(
    params: ThermalParams,
    air: Temps,
    mass: Temps,
    outdoor: float,
    target: Temps,
    min_heat: float,
    max_heat: float,
    hours: float = 1.0,
    substeps: int = SUBSTEPS,
) -> HourResult:
    """Run the heat pump like its thermostat does, aiming the air at ``target``.

    The heat in each substep is what brings the air to ``target``, but never
    less than ``min_heat`` (an inverter cannot go lower: above the target it
    keeps heating) nor more than ``max_heat``. With both 0 the pump is off.
    """
    dt = hours / substeps
    step = _Step.of(params, dt)
    heat_total: Temps = 0.0
    for _ in range(substeps):
        base = step.base(air, mass, outdoor)
        need = step.a_gain * target - base
        heat = np.clip(need, min_heat, max_heat)
        air = (base + heat) / step.a_gain
        mass = step.m_keep * mass + step.m_air * air
        heat_total = heat_total + heat * dt
    share = heat_total / (max_heat * hours) if max_heat > 0 else heat_total * 0.0
    return HourResult(air, mass, heat_total, share)
