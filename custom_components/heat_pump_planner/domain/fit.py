"""Learn the heat model from measured history.

The model is simulated over the history with the measured outdoor
temperature and heat-pump power, and its four values are adjusted until
the simulated indoor temperature follows the measured one as closely as
possible (Nelder–Mead on the logarithms, so the values stay positive).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
import math
from typing import Final

import numpy as np
from numpy.typing import NDArray

from .cop import CopCurve
from .thermal import ThermalParams, advance

RUNNING_KW: Final = 0.015  # above this the heat pump is heating
STALE_SPAN: Final = timedelta(hours=2)  # a sensor stuck this long is offline
MIN_SEGMENT: Final = timedelta(hours=12)
WARM_UP: Final = timedelta(hours=3)  # the structure's start value is a guess
MAX_RMSE: Final = 1.2  # °C; a worse fit is not used
BOUNDS: Final = {
    "air_capacity": (0.1, 20.0),
    "mass_capacity": (0.5, 200.0),
    "loss": (0.005, 2.0),
    "coupling": (0.01, 20.0),
}
FIELDS: Final = tuple(BOUNDS)


@dataclass(frozen=True, slots=True)
class Row:
    """One measurement interval: mean values over ``[start, start + step)``."""

    start: datetime
    indoor: float | None
    outdoor: float | None
    power_kw: float | None


@dataclass(frozen=True, slots=True)
class Segment:
    """An unbroken stretch of good measurements."""

    indoor: NDArray[np.float64]
    outdoor: NDArray[np.float64]
    heat_kw: NDArray[np.float64]


@dataclass(frozen=True, slots=True)
class FitResult:
    """The learned model and how well it follows the history."""

    params: ThermalParams
    rmse: float
    hours: float
    accepted: bool


def make_segments(
    rows: Sequence[Row],
    step: timedelta,
    cop: CopCurve,
    *,
    stale: timedelta = STALE_SPAN,
    smooth: timedelta | None = None,
    other_heat_kw: float = 0.0,
) -> list[Segment]:
    """Cut the history at gaps and where the indoor sensor was stuck.

    ``smooth`` spreads the heat over that long, for a heat pump that charges
    a tank in bursts while the floor heats evenly. ``other_heat_kw`` is the
    mean heat that does not reach the rooms (tap water).
    """
    good = _drop_stale(rows, step, stale)
    segments: list[Segment] = []
    current: list[Row] = []

    def close() -> None:
        if len(current) * step >= MIN_SEGMENT:
            outdoor = np.array([r.outdoor for r in current], dtype=float)
            power = np.array([r.power_kw for r in current], dtype=float)
            heat = np.where(power > RUNNING_KW, power * cop.many(outdoor), 0.0)
            if smooth:
                heat = _moving_mean(heat, max(1, round(smooth / step)))
            heat = np.maximum(heat - other_heat_kw, 0.0)
            segments.append(
                Segment(
                    np.array([r.indoor for r in current], dtype=float), outdoor, heat
                )
            )
        current.clear()

    for row in good:
        if row is None:
            close()
            continue
        if current and row.start - current[-1].start != step:
            close()
        current.append(row)
    close()
    return segments


def _moving_mean(values: NDArray[np.float64], count: int) -> NDArray[np.float64]:
    """Mean of the last ``count`` values (fewer at the start)."""
    total = np.cumsum(np.concatenate(([0.0], values)))
    end = np.arange(1, len(values) + 1)
    begin = np.maximum(end - count, 0)
    return np.asarray((total[end] - total[begin]) / (end - begin), dtype=float)


def _drop_stale(
    rows: Sequence[Row], step: timedelta, stale: timedelta
) -> list[Row | None]:
    """Rows with all values; ``None`` where a gap or a stuck sensor is."""
    result: list[Row | None] = []
    run = max(2, int(stale / step))
    ordered = sorted(rows, key=lambda r: r.start)
    index = 0
    while index < len(ordered):
        row = ordered[index]
        same = index
        while (
            same + 1 < len(ordered)
            and ordered[same + 1].indoor == row.indoor
            and ordered[same + 1].start - ordered[same].start == step
        ):
            same += 1
        if row.indoor is not None and same - index + 1 >= run:
            result.append(None)
            index = same + 1
            continue
        if None in (row.indoor, row.outdoor, row.power_kw):
            result.append(None)
        else:
            result.append(row)
        index += 1
    return result


def simulation_errors(
    params: ThermalParams, segments: Sequence[Segment], step_hours: float
) -> NDArray[np.float64]:
    """Return simulated minus measured indoor temperature, after the warm-up."""
    skip = math.ceil(WARM_UP.total_seconds() / 3600 / step_hours)
    errors: list[float] = []
    for seg in segments:
        air: float = float(seg.indoor[0])
        mass: float = air
        for i in range(len(seg.indoor) - 1):
            new_air, new_mass = advance(
                params, air, mass, seg.outdoor[i], seg.heat_kw[i], step_hours
            )
            air, mass = float(new_air), float(new_mass)
            if i + 1 >= skip:
                errors.append(air - float(seg.indoor[i + 1]))
    return np.asarray(errors, dtype=float)


def _to_params(x: NDArray[np.float64]) -> ThermalParams:
    values = {}
    for name, value in zip(FIELDS, np.exp(x), strict=True):
        low, high = BOUNDS[name]
        values[name] = float(min(max(value, low), high))
    return ThermalParams(**values)


def fit_params(
    segments: Sequence[Segment],
    start: ThermalParams,
    step_hours: float,
    max_iterations: int = 600,
    *,
    prior: ThermalParams | None = None,
    prior_weight: float = 0.0,
) -> FitResult:
    """Find the model that best follows the measured history.

    A house kept at a steady temperature says little about how much heat it
    stores. ``prior_weight`` (°C² per squared log unit) then keeps the values
    the history cannot tell near ``prior``.
    """
    hours = sum(len(s.indoor) for s in segments) * step_hours
    if not segments:
        return FitResult(start, math.inf, 0.0, accepted=False)

    def cost(x: NDArray[np.float64]) -> float:
        errors = simulation_errors(_to_params(x), segments, step_hours)
        return float(np.mean(errors**2)) if errors.size else math.inf

    x0 = np.log([getattr(start, name) for name in FIELDS])
    centre = np.log([getattr(prior or start, name) for name in FIELDS])

    def objective(x: NDArray[np.float64]) -> float:
        return cost(x) + prior_weight * float(np.sum((x - centre) ** 2))

    best = nelder_mead(objective, x0, max_iterations=max_iterations)
    params = _to_params(best)
    rmse = math.sqrt(cost(best))
    accepted = rmse <= MAX_RMSE and objective(best) <= objective(x0) + 1e-9
    return FitResult(params, rmse, hours, accepted)


def nelder_mead(
    cost: Callable[[NDArray[np.float64]], float],
    x0: NDArray[np.float64],
    *,
    step: float = 0.4,
    max_iterations: int = 600,
    tolerance: float = 1e-7,
) -> NDArray[np.float64]:
    """Minimise ``cost`` without derivatives, starting at ``x0``."""
    n = len(x0)
    simplex = [np.array(x0, dtype=float)]
    for i in range(n):
        point = np.array(x0, dtype=float)
        point[i] += step
        simplex.append(point)
    values = [cost(p) for p in simplex]
    for _ in range(max_iterations):
        order = np.argsort(values)
        simplex = [simplex[i] for i in order]
        values = [values[i] for i in order]
        if abs(values[-1] - values[0]) < tolerance:
            break
        centroid = np.mean(simplex[:-1], axis=0)
        worst = simplex[-1]
        reflected = centroid + (centroid - worst)
        r_value = cost(reflected)
        if values[0] <= r_value < values[-2]:
            simplex[-1], values[-1] = reflected, r_value
            continue
        if r_value < values[0]:
            expanded = centroid + 2 * (centroid - worst)
            e_value = cost(expanded)
            if e_value < r_value:
                simplex[-1], values[-1] = expanded, e_value
            else:
                simplex[-1], values[-1] = reflected, r_value
            continue
        contracted = centroid + 0.5 * (worst - centroid)
        c_value = cost(contracted)
        if c_value < values[-1]:
            simplex[-1], values[-1] = contracted, c_value
            continue
        best = simplex[0]
        simplex = [best + 0.5 * (p - best) for p in simplex]
        values = [values[0], *(cost(p) for p in simplex[1:])]
    return simplex[int(np.argmin(values))]
