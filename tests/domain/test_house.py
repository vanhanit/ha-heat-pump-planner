from datetime import UTC, datetime, timedelta

import pytest

from custom_components.heat_pump_planner.domain.cop import WaterCop
from custom_components.heat_pump_planner.domain.house import (
    Rooms,
    make_house_plan,
    tap_heat,
)
from custom_components.heat_pump_planner.domain.planner import Mode
from custom_components.heat_pump_planner.domain.tank import (
    Tank,
    WaterHeatPump,
)
from custom_components.heat_pump_planner.domain.thermal import ThermalParams
from custom_components.heat_pump_planner.domain.timeline import PlanHour

START = datetime(2026, 12, 22, 0, tzinfo=UTC)
TANK = Tank(capacity=0.35, minimum=47, maximum=55, backup=42)  # ~300 l
PUMP = WaterHeatPump(cop=WaterCop(0.42), max_heat=6.0)
HOUSE = ThermalParams(air_capacity=2.0, mass_capacity=20.0, loss=0.11, coupling=1.5)


def hours(prices: list[float], outdoor: float = 0.0) -> list[PlanHour]:
    return [
        PlanHour(START + timedelta(hours=i), 1.0, p, outdoor, False)
        for i, p in enumerate(prices)
    ]


# --- house ----------------------------------------------------------------------


def test_tap_heat_spreads_the_daily_amount_over_the_day() -> None:
    day = hours([0.1] * 24)
    taps = tap_heat(day, 4.0, UTC)
    assert sum(taps) == pytest.approx(4.0)
    assert taps[7] > taps[3]  # morning showers


def test_house_plan_heats_rooms_ahead_of_a_peak_and_stays_in_the_band() -> None:
    prices = [0.05] * 8 + [0.60] * 4 + [0.05] * 12
    day = hours(prices)
    rooms = Rooms(target=22.0, below=0.5, above=1.0)
    plan = make_house_plan(
        day,
        air=22.0,
        mass=22.0,
        params=HOUSE,
        rooms=rooms,
        tank_temperature=48.0,
        tank=TANK,
        pump=PUMP,
        tap_kwh=tap_heat(day, 4.0, UTC),
    )
    assert len(plan.steps) == 24
    assert all(21.4 <= s.air <= 23.4 for s in plan.steps)
    assert all(21.5 <= s.room_setpoint <= 23.0 for s in plan.steps)
    assert any(s.room_mode is Mode.STORE for s in plan.steps[:8])
    peak = plan.steps[8:12]
    assert sum(s.electricity_kwh for s in peak) < sum(
        s.electricity_kwh for s in plan.steps[:4]
    )
    assert plan.room_setpoint_now is not None
    assert plan.cost_within(24) > 0


def test_house_plan_with_flat_prices_holds_the_target() -> None:
    day = hours([0.2] * 24)
    rooms = Rooms(target=22.0)
    plan = make_house_plan(
        day,
        air=22.0,
        mass=22.0,
        params=HOUSE,
        rooms=rooms,
        tank_temperature=47.0,
        tank=TANK,
        pump=PUMP,
        tap_kwh=tap_heat(day, 4.0, UTC),
    )
    assert all(s.room_setpoint == 22.0 for s in plan.steps[:20])
    assert plan.tank_target_now in (None, 47.0, 48.0)
