"""Dew point and the lowest temperature that keeps humidity below a limit.

Magnus formula over water (b = 17.62, c = 243.12 °C), good to about ±0.4 °C
between −45 and +60 °C. Heating does not change how much water the air
holds, so the dew point stays and the relative humidity falls as the air
warms. Warming to ``humidity_floor`` keeps the relative humidity at or
below the limit (rust, mould and condensation protection).
"""

from __future__ import annotations

import math
from typing import Final

B: Final = 17.62
C: Final = 243.12


def dew_point(temperature: float, humidity: float) -> float:
    """Dew point (°C) of air at ``temperature`` °C and ``humidity`` % RH."""
    if not 0 < humidity <= 100:
        raise ValueError("relative humidity must be in (0, 100]")
    gamma = math.log(humidity / 100) + B * temperature / (C + temperature)
    return C * gamma / (B - gamma)


def humidity_floor(dew: float, max_humidity: float) -> float:
    """Lowest air temperature where the humidity is at most ``max_humidity`` %."""
    if not 0 < max_humidity <= 100:
        raise ValueError("relative humidity must be in (0, 100]")
    y = B * dew / (C + dew) - math.log(max_humidity / 100)
    return C * y / (B - y)
