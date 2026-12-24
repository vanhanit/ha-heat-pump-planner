"""Learn the heat model from measured history.

The model is simulated over the history with the measured outdoor
temperature and heat-pump power, and its four values are adjusted until
the simulated indoor temperature follows the measured one as closely as
possible (Nelder–Mead on the logarithms, so the values stay positive).

The air alone says little about how much heat the structure holds: very
different capacities follow it almost equally well. A second sensor in a
slow part of the building settles it, so its readings are followed too.
How much better the heat pump is at low output is learned as well, and how
much electricity a start costs before it gives heat. Both are held near
their usual values unless the history clearly says otherwise.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
import math
from typing import Final

import numpy as np
from numpy.typing import NDArray

from .cop import CopCurve, heat_share
from .thermal import DEFAULT_PARAMS, ThermalParams, advance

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
DEFAULT_BONUS: Final = 0.5
BONUS_BOUNDS: Final = (0.05, 1.0)
BONUS_PRIOR: Final = 0.1  # °C² per squared step away from the default
STRUCTURE_CLIP: Final = 2.0  # °C; a draught from a door counts no more than this
DEFAULT_START_LOSS: Final = 0.2
START_LOSS_BOUNDS: Final = (0.01, 0.6)
START_LOSS_PRIOR: Final = 0.3  # °C² per squared step away from the default
LOWEST_SPAN: Final = timedelta(hours=1)  # long enough to hold a defrost


@dataclass(frozen=True, slots=True)
class Row:
    """One measurement interval: mean values over ``[start, start + step)``."""

    start: datetime
    indoor: float | None
    outdoor: float | None
    power_kw: float | None
    structure: float | None = None  # a slow part of the building, optional


@dataclass(frozen=True, slots=True)
class Segment:
    """An unbroken stretch of good measurements."""

    indoor: NDArray[np.float64]
    outdoor: NDArray[np.float64]
    power_kw: NDArray[np.float64]
    cop: NDArray[np.float64]  # at full output
    structure: NDArray[np.float64]  # NaN where not measured
    smooth_steps: int = 0  # spread the heat over this many intervals
    other_heat_kw: float = 0.0  # heat that does not reach the rooms

    def heat_kw(
        self,
        bonus: float = 0.0,
        max_power_kw: float = 1.8,
        start_loss_kw: float = 0.0,
    ) -> NDArray[np.float64]:
        """Heat delivered in each interval.

        ``start_loss_kw`` is what every start uses before any heat comes, as
        kW over one interval.
        """
        power = _without_starts(self.power_kw, start_loss_kw)
        share = heat_share(power / max_power_kw, bonus)
        heat = share * max_power_kw * self.cop
        heat = np.where(self.power_kw > RUNNING_KW, heat, 0.0)
        if self.smooth_steps:
            heat = _moving_mean(heat, self.smooth_steps)
        return np.asarray(np.maximum(heat - self.other_heat_kw, 0.0), dtype=float)


@dataclass(frozen=True, slots=True)
class FitResult:
    """The learned model and how well it follows the history."""

    params: ThermalParams
    rmse: float
    hours: float
    accepted: bool
    part_load_bonus: float = 0.0
    start_loss: float = DEFAULT_START_LOSS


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
            segments.append(
                Segment(
                    np.array([r.indoor for r in current], dtype=float),
                    outdoor,
                    power,
                    cop.many(outdoor),
                    np.array([r.structure for r in current], dtype=float),
                    max(1, round(smooth / step)) if smooth else 0,
                    other_heat_kw,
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


def _without_starts(power: NDArray[np.float64], loss: float) -> NDArray[np.float64]:
    """Take ``loss`` (kW over one interval) off the first power of every run."""
    if loss <= 0:
        return power
    useful = power.copy()
    on = power > RUNNING_KW * 2
    for start in np.flatnonzero(on[1:] & ~on[:-1]) + 1:
        left, i = loss, int(start)
        while left > 0 and i < len(power) and on[i]:
            taken = min(float(useful[i]), left)
            useful[i] -= taken
            left -= taken
            i += 1
    return useful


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


def lowest_power(segments: Sequence[Segment], step: timedelta) -> float | None:
    """Return the mean power (kW) of an hour at the lowest output.

    Over a whole hour, so the bursts after a defrost count: they come with
    every long run in damp cold. ``None`` when the history has too little
    unbroken running to tell.
    """
    span = max(1, round(LOWEST_SPAN / step))
    means: list[float] = []
    for seg in segments:
        p = seg.power_kw
        for i in range(len(p) - span + 1):
            window = p[i : i + span]
            if float(np.min(window)) > RUNNING_KW * 2:
                means.append(float(np.mean(window)))
    if len(means) < span:
        return None
    return float(np.percentile(means, 10))


def at_bound(params: ThermalParams) -> bool:
    """Whether a value ended at its limit: the history could not settle it."""
    for name, (low, high) in BOUNDS.items():
        value = getattr(params, name)
        if value <= low * 1.02 or value >= high * 0.98:
            return True
    return False


def _warm_up_steps(step_hours: float) -> int:
    return math.ceil(WARM_UP.total_seconds() / 3600 / step_hours)


def _simulate(
    params: ThermalParams, seg: Segment, heat: NDArray[np.float64], step_hours: float
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Air and structure temperatures over a segment."""
    air = float(seg.indoor[0])
    # The median of the warm-up: the first reading may be a draught.
    early = seg.structure[: _warm_up_steps(step_hours)]
    early = early[~np.isnan(early)]
    mass = float(np.median(early)) if early.size else air
    airs, masses = [air], [mass]
    for i in range(len(seg.indoor) - 1):
        new_air, new_mass = advance(
            params, air, mass, float(seg.outdoor[i]), float(heat[i]), step_hours
        )
        air, mass = float(new_air), float(new_mass)
        airs.append(air)
        masses.append(mass)
    return np.asarray(airs), np.asarray(masses)


def _errors(
    params: ThermalParams,
    segments: Sequence[Segment],
    step_hours: float,
    bonus: float,
    max_power_kw: float,
    start_loss: float = 0.0,
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Errors of the air and of the structure, after the warm-up."""
    skip = _warm_up_steps(step_hours)
    # A share of an hour at full power, as kW over one interval.
    start_kw = start_loss * max_power_kw / step_hours
    air_errors, mass_errors = [np.empty(0)], [np.empty(0)]
    for seg in segments:
        airs, masses = _simulate(
            params, seg, seg.heat_kw(bonus, max_power_kw, start_kw), step_hours
        )
        air_errors.append((airs - seg.indoor)[skip:])
        slow = (masses - seg.structure)[skip:]
        mass_errors.append(slow[~np.isnan(slow)])
    return np.concatenate(air_errors), np.concatenate(mass_errors)


def simulation_errors(
    params: ThermalParams,
    segments: Sequence[Segment],
    step_hours: float,
    bonus: float = 0.0,
    max_power_kw: float = 1.8,
    start_loss: float = 0.0,
) -> NDArray[np.float64]:
    """Return simulated minus measured indoor temperature, after the warm-up."""
    return _errors(params, segments, step_hours, bonus, max_power_kw, start_loss)[0]


def _clipped(value: float, bounds: tuple[float, float]) -> float:
    return float(min(max(value, bounds[0]), bounds[1]))


def _to_params(x: NDArray[np.float64]) -> ThermalParams:
    return ThermalParams(
        **{
            name: _clipped(value, BOUNDS[name])
            for name, value in zip(FIELDS, np.exp(x[: len(FIELDS)]), strict=True)
        }
    )


def fit_params(
    segments: Sequence[Segment],
    start: ThermalParams,
    step_hours: float,
    max_iterations: int = 600,
    *,
    prior: ThermalParams | None = None,
    prior_weight: float = 0.0,
    start_bonus: float | None = None,
    start_loss: float = DEFAULT_START_LOSS,
    max_power_kw: float = 1.8,
) -> FitResult:
    """Find the model that best follows the measured history.

    A house kept at a steady temperature says little about how much heat it
    stores. ``prior_weight`` (°C² per squared log unit) then keeps the values
    the history cannot tell near ``prior``.

    With ``start_bonus`` the better COP at low output and the loss of a start
    (first guess ``start_loss``) are learned too.
    Without a prior the search starts from the present model and from the
    default one, so a model that has gone astray does not hold the next one
    back, and a model at its limits is refused.
    """
    hours = sum(len(s.indoor) for s in segments) * step_hours
    if not segments:
        return FitResult(start, math.inf, 0.0, False, start_bonus or 0.0, start_loss)

    def bonus_of(x: NDArray[np.float64]) -> float:
        if start_bonus is None:
            return 0.0
        return _clipped(float(np.exp(x[-2])), BONUS_BOUNDS)

    def loss_of(x: NDArray[np.float64]) -> float:
        if start_bonus is None:
            return 0.0
        return _clipped(float(np.exp(x[-1])), START_LOSS_BOUNDS)

    def cost(x: NDArray[np.float64]) -> float:
        bonus, loss = bonus_of(x), loss_of(x)
        air, slow = _errors(
            _to_params(x), segments, step_hours, bonus, max_power_kw, loss
        )
        if not air.size:
            return math.inf
        total = float(np.mean(air**2))
        if start_bonus is not None:
            total += BONUS_PRIOR * (bonus - DEFAULT_BONUS) ** 2
            total += START_LOSS_PRIOR * (loss - DEFAULT_START_LOSS) ** 2
        if slow.size:
            total += float(np.mean(np.clip(slow, -STRUCTURE_CLIP, STRUCTURE_CLIP) ** 2))
        return total

    def guess(
        params: ThermalParams, bonus: float | None, loss: float = DEFAULT_START_LOSS
    ) -> NDArray[np.float64]:
        values = [getattr(params, name) for name in FIELDS]
        if bonus is not None:
            values += [max(bonus, BONUS_BOUNDS[0]), max(loss, START_LOSS_BOUNDS[0])]
        return np.log(values)

    centre = guess(prior or start, None)

    def objective(x: NDArray[np.float64]) -> float:
        pull = float(np.sum((x[: len(FIELDS)] - centre) ** 2))
        return cost(x) + prior_weight * pull

    present = guess(start, start_bonus, start_loss)
    guesses = [present]
    if prior is None and start != DEFAULT_PARAMS:
        guesses.append(
            guess(DEFAULT_PARAMS, None if start_bonus is None else DEFAULT_BONUS)
        )
    found = [nelder_mead(objective, x, max_iterations=max_iterations) for x in guesses]
    best = min(found, key=objective)
    params, bonus, loss = _to_params(best), bonus_of(best), loss_of(best)
    errors = simulation_errors(params, segments, step_hours, bonus, max_power_kw, loss)
    rmse = math.sqrt(float(np.mean(errors**2))) if errors.size else math.inf
    accepted = (
        rmse <= MAX_RMSE
        and (prior is not None or not at_bound(params))
        and objective(best) <= objective(present) + 1e-9
    )
    return FitResult(params, rmse, hours, accepted, bonus, loss)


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
