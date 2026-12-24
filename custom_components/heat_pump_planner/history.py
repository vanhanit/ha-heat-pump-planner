"""Measured history for learning the heat model (recorder statistics)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.core import HomeAssistant
from homeassistant.helpers.recorder import get_instance
from homeassistant.util import dt as dt_util

from .domain.fit import Row

STEP = timedelta(minutes=5)
POWER_SCALE = {"w": 0.001, "kw": 1.0, "mw": 1000.0}


def power_scale(unit: str | None) -> float:
    """Factor from the power sensor's unit to kW (W if unknown)."""
    return POWER_SCALE.get((unit or "w").lower(), 0.001)


def _means(rows: list[dict[str, Any]], scale: float = 1.0) -> dict[datetime, float]:
    result = {}
    for row in rows:
        start, mean = row.get("start"), row.get("mean")
        if mean is None or start is None:
            continue
        moment = (
            dt_util.utc_from_timestamp(start)
            if isinstance(start, int | float)
            else start
        )
        result[moment] = float(mean) * scale
    return result


async def async_history_rows(
    hass: HomeAssistant,
    indoor: Sequence[str],
    outdoor: str,
    power: str,
    start: datetime,
    end: datetime,
    structure: str | None = None,
) -> list[Row]:
    """5-minute means of the temperatures and the heat-pump power.

    Indoor is the mean of the ``indoor`` sensors. Those without any history
    in the period are left out; the others must all have a value, or the mean
    would jump when one drops out.
    """
    ids = {*indoor, outdoor, power}
    if structure:
        ids.add(structure)
    stats: dict[str, list[Any]] = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        start,
        end,
        ids,
        "5minute",
        None,
        {"mean"},
    )
    state = hass.states.get(power)
    scale = power_scale(state.attributes.get("unit_of_measurement") if state else None)
    rooms = [m for m in (_means(stats.get(i, [])) for i in indoor) if m]
    common = set.intersection(*(set(m) for m in rooms)) if rooms else set()
    indoor_m = {t: sum(m[t] for m in rooms) / len(rooms) for t in common}
    outdoor_m = _means(stats.get(outdoor, []))
    power_m = _means(stats.get(power, []), scale)
    structure_m = _means(stats.get(structure, [])) if structure else {}
    moments = sorted(set(indoor_m) | set(outdoor_m) | set(power_m))
    return [
        Row(m, indoor_m.get(m), outdoor_m.get(m), power_m.get(m), structure_m.get(m))
        for m in moments
    ]
