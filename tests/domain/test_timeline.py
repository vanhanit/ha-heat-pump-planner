from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.heat_pump_planner.domain.timeline import (
    OutdoorForecast,
    PriceSlot,
    corrected_outdoor,
    plan_hours,
    price_scale,
    read_prices,
    sun_is_heating,
)

HEL = ZoneInfo("Europe/Helsinki")
NOW = datetime(2026, 12, 15, 10, 20, tzinfo=UTC)


def quarter_items(start: datetime, count: int, value: float) -> list[dict]:
    return [
        {
            "start": start + timedelta(minutes=15 * n),
            "end": start + timedelta(minutes=15 * (n + 1)),
            "value": value + n * 0.01,
        }
        for n in range(count)
    ]


def test_read_prices_in_cents_with_forecast() -> None:
    today = datetime(2026, 12, 14, 22, tzinfo=UTC)
    attrs = {
        "unit_of_measurement": "c/kWh",
        "raw_today": quarter_items(today, 96, 10.0),
        "raw_tomorrow": [],
        "forecast": [
            # overlaps the last published hour: ignored
            {
                "start": (today + timedelta(hours=23, minutes=45)).isoformat(),
                "end": (today + timedelta(hours=24)).isoformat(),
                "value": 99.0,
            },
            {
                "start": (today + timedelta(hours=24)).isoformat(),
                "end": (today + timedelta(hours=25)).isoformat(),
                "value": 20.0,
            },
            {
                "start": (today + timedelta(hours=25)).isoformat(),
                "end": (today + timedelta(hours=26)).isoformat(),
                "value": 10.0,
            },
            {"start": "junk", "value": 1},
            "junk",
        ],
    }
    slots = read_prices(attrs)
    assert len(slots) == 98
    assert slots[0].price == pytest.approx(0.10)
    assert not slots[95].forecast
    assert slots[95].price == pytest.approx(0.1095)
    # predicted 20 and 10 c, pulled a quarter towards their mean of 15 c
    assert slots[96].forecast
    assert slots[96].price == pytest.approx(0.1875)
    assert slots[97].price == pytest.approx(0.1125)


def test_price_scale() -> None:
    assert price_scale({"unit_of_measurement": "EUR/kWh"}) == 1.0
    assert price_scale({"unit_of_measurement": "c/kWh"}) == 0.01
    assert price_scale({"price_in_cents": True}) == 0.01
    assert price_scale({"unit_of_measurement": "EUR/MWh"}) == 0.001


def test_plan_hours_start_now_and_stop_at_a_gap() -> None:
    start = datetime(2026, 12, 15, 10, tzinfo=UTC)
    slots = [
        PriceSlot(start + timedelta(hours=h), start + timedelta(hours=h + 1), 0.1 * h)
        for h in range(5)
    ] + [PriceSlot(start + timedelta(hours=6), start + timedelta(hours=7), 0.5)]
    out = OutdoorForecast(NOW, -3.0)
    result = plan_hours(slots, out, NOW)
    assert len(result) == 5  # hour 5 has no price
    assert result[0].start == NOW
    assert result[0].hours == pytest.approx(40 / 60)
    assert result[1].start == start + timedelta(hours=1)
    assert result[1].price == pytest.approx(0.1)
    assert all(h.outdoor == -3.0 for h in result)
    # The running hour is skipped when it is nearly over.
    late = NOW.replace(minute=58)
    assert plan_hours(slots, out, late)[0].start == start + timedelta(hours=1)


def test_outdoor_forecast_prefers_measured_then_hourly_then_daily() -> None:
    hourly = [
        {"datetime": "2026-12-15T12:00:00+00:00", "temperature": -8.0},
        {"datetime": "2026-12-15T13:00:00+00:00", "temperature": -9.0},
    ]
    daily = [
        {"datetime": "2026-12-16T00:00:00+00:00", "temperature": 2.0, "templow": -2.0},
        {"datetime": "2026-12-17T00:00:00+00:00", "temperature": 5.0},
    ]
    out = OutdoorForecast(NOW, -5.0, hourly, daily)
    assert out.at(NOW + timedelta(minutes=30)) == -5.0
    assert out.at(datetime(2026, 12, 15, 13, 30, tzinfo=UTC)) == -9.0
    assert out.at(datetime(2026, 12, 15, 17, 30, tzinfo=UTC)) == -9.0  # 4 h back
    assert out.at(datetime(2026, 12, 16, 12, tzinfo=UTC)) == 0.0
    assert out.at(datetime(2026, 12, 17, 12, tzinfo=UTC)) == 5.0
    assert out.at(datetime(2026, 12, 20, tzinfo=UTC)) == -5.0
    assert OutdoorForecast(NOW, None, hourly).at(NOW) == -8.0
    assert OutdoorForecast(NOW, None).at(NOW) is None


def test_corrected_outdoor_and_sun() -> None:
    assert corrected_outdoor(5.0, 1.0) == 2.0
    assert corrected_outdoor(-3.0, 1.0) == -3.0
    assert corrected_outdoor(None, 1.0) == 1.0
    assert corrected_outdoor(4.0, None) == 4.0
    assert sun_is_heating(6.0, 1.0, 20.0)
    assert not sun_is_heating(6.0, 1.0, 2.0)
    assert not sun_is_heating(3.0, 1.0, 20.0)
    assert not sun_is_heating(None, 1.0, 20.0)
