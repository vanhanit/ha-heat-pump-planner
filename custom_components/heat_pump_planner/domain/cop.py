"""Coefficient of performance: heat out per electricity in, by outdoor temperature.

The default curve is the Panasonic CS/CU-HZ9RKE at full output with 20 °C
inside, measured at +2 (3.25), −7 (2.77) and −15 °C (2.47) including
defrosting, smoothed and extended below −15 °C. Running at low output is
more efficient; ``part_load_factor`` adds up to ``part_load_bonus`` to the
COP when the heat pump gives only part of its maximum heat.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

import numpy as np
from numpy.typing import ArrayLike, NDArray

COP_FIRST_TEMP: Final = -35.0
DEFAULT_COP_CURVE: Final[tuple[float, ...]] = (
    1.3, 1.36, 1.42, 1.48, 1.54, 1.6, 1.66, 1.72, 1.78, 1.84,
    1.9, 1.96, 2.02, 2.08, 2.14, 2.2, 2.26, 2.31, 2.37, 2.42,
    2.47, 2.51, 2.55, 2.59, 2.62, 2.66, 2.69, 2.73, 2.77, 2.81,
    2.85, 2.89, 2.93, 2.98, 3.03, 3.09, 3.16, 3.25, 3.42, 3.71,
    4.05, 4.37, 4.6, 4.75, 4.87, 4.98, 5.09, 5.2,
)  # fmt: skip


class CopCurve:
    """COP by outdoor temperature, one value per °C from −35 °C up."""

    def __init__(
        self,
        values: Sequence[float] = DEFAULT_COP_CURVE,
        first_temp: float = COP_FIRST_TEMP,
        scale: float = 1.0,
    ) -> None:
        """Use ``values`` from ``first_temp``, each multiplied by ``scale``."""
        if len(values) < 2:
            raise ValueError("a COP curve needs at least two points")
        self._temps = first_temp + np.arange(len(values), dtype=float)
        self._values = np.asarray(values, dtype=float) * scale

    def __call__(self, outdoor: float) -> float:
        """COP at full output; flat outside the curve."""
        return float(np.interp(outdoor, self._temps, self._values))

    def many(self, outdoor: ArrayLike) -> NDArray[np.float64]:
        """COP for several outdoor temperatures."""
        result = np.interp(np.asarray(outdoor, dtype=float), self._temps, self._values)
        return np.asarray(result, dtype=float)


def heat_share(power_share: ArrayLike, bonus: float) -> NDArray[np.float64]:
    """Share of the maximum heat given at ``power_share`` of the highest power.

    The inverse of the planner's electricity use: with a better COP at low
    output, a small share of the power gives a larger share of the heat.
    """
    share = np.clip(np.asarray(power_share, dtype=float), 0.0, None)
    # Above the nominal highest power the heat simply follows the power.
    result = np.where(share < 1.0, share * (1.0 + bonus) / (1.0 + share * bonus), share)
    return np.asarray(result, dtype=float)


def part_load_factor(fraction: ArrayLike, bonus: float) -> NDArray[np.float64] | float:
    """How much better the COP is at ``fraction`` (0–1) of the maximum heat."""
    share = np.clip(np.asarray(fraction, dtype=float), 0.0, 1.0)
    result = 1.0 + bonus * (1.0 - share)
    return float(result) if result.ndim == 0 else result


KELVIN: Final = 273.15
WATER_COP_LOW: Final = 1.0
WATER_COP_HIGH: Final = 7.0


class WaterCop:
    """COP of an air-to-water heat pump by outdoor and supply temperature.

    A heat pump reaches a share (``efficiency``) of the Carnot limit
    ``T_supply / (T_supply − T_outdoor)`` in kelvin. The share is nearly
    constant over the working range, so one number learned from measured
    heat and electricity describes the machine. A CTC EcoAir 614M charging
    a tank at 50 °C with +1 °C outside reached 0.42 (Dec 2026).

    Hotter water costs: at 50 °C supply and 0 °C outside each degree
    lowers the COP by about 2.5 %. Measured hourly values fell faster
    (about 5 % per degree) because the heat pump also ran its compressor
    harder near the stop temperature.
    """

    def __init__(self, efficiency: float = 0.42) -> None:
        """Use ``efficiency``, the share of the Carnot COP reached."""
        if not 0 < efficiency < 1:
            raise ValueError("efficiency must be between 0 and 1")
        self.efficiency = efficiency

    def __call__(self, outdoor: float, supply: float) -> float:
        """COP when heating water to ``supply`` °C at ``outdoor`` °C."""
        return float(self.many(outdoor, np.asarray(supply, dtype=float)))

    def many(self, outdoor: float, supply: NDArray[np.float64]) -> NDArray[np.float64]:
        """COP for several supply temperatures."""
        lift = np.maximum(supply - outdoor, 5.0)
        cop = self.efficiency * (supply + KELVIN) / lift
        return np.asarray(np.clip(cop, WATER_COP_LOW, WATER_COP_HIGH), dtype=float)

    def curve(self, supply: float, scale: float = 1.0) -> CopCurve:
        """Return the COP over outdoor temperature at a fixed ``supply``."""
        count = len(DEFAULT_COP_CURVE)
        values = [self(COP_FIRST_TEMP + i, supply) for i in range(count)]
        return CopCurve(values, COP_FIRST_TEMP, scale)
