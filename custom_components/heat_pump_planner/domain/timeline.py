"""The hours to plan: price and outdoor temperature for each.

Prices come from any sensor with the attributes of the custom Nord Pool
integration (``raw_today``, ``raw_tomorrow``) and, when it has one, a
``forecast`` list in the same form (Electricity Cost Tracker). Predictions
exaggerate peaks and dips, so predicted prices are pulled a quarter of the
way towards their mean. Outdoor temperatures come from the measured value
for the first hour, then the hourly and finally the daily weather forecast.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import math
from typing import Any, Final

HOUR: Final = timedelta(hours=1)
FORECAST_SHRINK: Final = 0.75
MAX_HOURS: Final = 168
NEAREST_HOURLY: Final = 5  # hours back to look for an hourly forecast


@dataclass(frozen=True, slots=True)
class PriceSlot:
    """A price in EUR/kWh for ``[start, end)``."""

    start: datetime
    end: datetime
    price: float
    forecast: bool = False


@dataclass(frozen=True, slots=True)
class PlanHour:
    """One step of the plan; the first may be shorter than an hour."""

    start: datetime
    hours: float
    price: float  # EUR/kWh
    outdoor: float  # °C
    forecast: bool  # the price is predicted, not published


def _moment(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, str):
        try:
            moment = datetime.fromisoformat(value)
        except ValueError:
            return None
    else:
        return None
    return moment.astimezone(UTC) if moment.tzinfo else None


def price_scale(attributes: Mapping[str, Any]) -> float:
    """Factor from the sensor's unit to EUR/kWh."""
    unit = str(attributes.get("unit_of_measurement", "")).lower()
    if attributes.get("price_in_cents") is True or unit.startswith(("c/", "snt")):
        return 0.01
    if "mwh" in unit:
        return 0.001
    return 1.0


def read_prices(attributes: Mapping[str, Any]) -> list[PriceSlot]:
    """All published and predicted prices of a Nord Pool style sensor."""
    scale = price_scale(attributes)
    slots: dict[datetime, PriceSlot] = {}
    for key, predicted in (
        ("raw_today", False),
        ("raw_tomorrow", False),
        ("forecast", True),
    ):
        for item in attributes.get(key) or []:
            if not isinstance(item, Mapping):
                continue
            start, end = _moment(item.get("start")), _moment(item.get("end"))
            value = item.get("value")
            if start is None or not isinstance(value, int | float):
                continue
            if end is None or end <= start:
                end = start + HOUR
            if predicted and start in slots:
                continue  # a prediction never replaces a published price
            slots[start] = PriceSlot(start, end, float(value) * scale, predicted)
    ordered = [slots[key] for key in sorted(slots)]
    return _shrink_forecast(ordered)


def _shrink_forecast(slots: list[PriceSlot]) -> list[PriceSlot]:
    predicted = [s.price for s in slots if s.forecast]
    if not predicted:
        return slots
    mean = sum(predicted) / len(predicted)
    return [
        PriceSlot(s.start, s.end, mean + FORECAST_SHRINK * (s.price - mean), True)
        if s.forecast
        else s
        for s in slots
    ]


class OutdoorForecast:
    """Outdoor temperature at any time, from measurement and weather forecast."""

    def __init__(
        self,
        now: datetime,
        measured: float | None,
        hourly: Iterable[Mapping[str, Any]] = (),
        daily: Iterable[Mapping[str, Any]] = (),
    ) -> None:
        """Index the forecasts by hour and by day (UTC)."""
        self._now = now.astimezone(UTC)
        self._hourly: dict[datetime, float] = {}
        for item in hourly:
            start, temp = _moment(item.get("datetime")), item.get("temperature")
            if start is not None and isinstance(temp, int | float):
                self._hourly[start.replace(minute=0, second=0, microsecond=0)] = float(
                    temp
                )
        self._daily: list[tuple[datetime, float]] = []
        for item in daily:
            start, high = _moment(item.get("datetime")), item.get("temperature")
            low = item.get("templow")
            if start is None or not isinstance(high, int | float):
                continue
            mean = (high + low) / 2 if isinstance(low, int | float) else high
            self._daily.append((start, float(mean)))
        self._daily.sort()
        first = next(iter(sorted(self._hourly.items())), None)
        self._measured = measured if measured is not None else (first and first[1])

    def at(self, moment: datetime) -> float | None:
        """Best guess of the outdoor temperature at ``moment``."""
        moment = moment.astimezone(UTC)
        if moment < self._now + HOUR and self._measured is not None:
            return float(self._measured)
        hour = moment.replace(minute=0, second=0, microsecond=0)
        for back in range(NEAREST_HOURLY + 1):
            if (temp := self._hourly.get(hour - back * HOUR)) is not None:
                return temp
        for start, temp in reversed(self._daily):
            if start <= moment < start + timedelta(days=1):
                return temp
        return float(self._measured) if self._measured is not None else None


def plan_hours(
    slots: Sequence[PriceSlot],
    outdoor: OutdoorForecast,
    now: datetime,
    max_hours: int = MAX_HOURS,
) -> list[PlanHour]:
    """Hourly steps from now on, as far as prices go (no gaps)."""
    now = now.astimezone(UTC)
    first = now.replace(minute=0, second=0, microsecond=0)
    hours: list[PlanHour] = []
    for index in range(max_hours):
        start = first + index * HOUR
        end = start + HOUR
        if index == 0 and end - now < timedelta(minutes=3):
            continue  # the running hour is nearly over
        begin = max(start, now)
        weight = 0.0
        total = 0.0
        predicted = False
        for slot in slots:
            overlap = (min(slot.end, end) - max(slot.start, begin)).total_seconds()
            if overlap > 0:
                weight += overlap
                total += slot.price * overlap
                predicted = predicted or slot.forecast
        length = (end - begin).total_seconds()
        if weight < length * 0.99:
            break
        temp = outdoor.at(begin + (end - begin) / 2)
        if temp is None or not math.isfinite(total):
            break
        hours.append(PlanHour(begin, length / 3600, total / weight, temp, predicted))
    return hours


SUN_GAIN: Final = 3.0  # °C the outdoor sensor reads above the forecast
SUN_ELEVATION: Final = 5.0


def corrected_outdoor(sensor: float | None, weather: float | None) -> float | None:
    """Outdoor temperature without the sun warming the sensor.

    The sensor may read at most 1 °C above the weather service; at night
    and in clouds the sensor is the better value and is used as it is.
    """
    if sensor is not None and weather is not None:
        return min(sensor, weather + 1.0)
    return sensor if sensor is not None else weather


def sun_is_heating(
    sensor: float | None, weather: float | None, elevation: float | None
) -> bool:
    """Whether the sun clearly warms the outdoor sensor (and the building)."""
    if sensor is None or weather is None or elevation is None:
        return False
    return sensor - weather > SUN_GAIN and elevation > SUN_ELEVATION
