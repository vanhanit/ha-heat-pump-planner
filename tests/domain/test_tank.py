from datetime import UTC, datetime, timedelta

import pytest

from custom_components.heat_pump_planner.domain.cop import WaterCop
from custom_components.heat_pump_planner.domain.tank import (
    Tank,
    TankMode,
    WaterHeatPump,
    make_tank_plan,
)
from custom_components.heat_pump_planner.domain.timeline import PlanHour

START = datetime(2026, 12, 22, 0, tzinfo=UTC)
TANK = Tank(capacity=0.35, minimum=47, maximum=55, backup=42)  # ~300 l
PUMP = WaterHeatPump(cop=WaterCop(0.42), max_heat=6.0)


def hours(prices: list[float], outdoor: float = 0.0) -> list[PlanHour]:
    return [
        PlanHour(START + timedelta(hours=i), 1.0, p, outdoor, False)
        for i, p in enumerate(prices)
    ]


# --- COP of a water heat pump --------------------------------------------------


def test_water_cop_matches_the_measured_ecoair_and_falls_with_supply() -> None:
    cop = WaterCop(0.42)
    assert cop(1.0, 50.0) == pytest.approx(2.77, abs=0.05)
    assert cop(1.0, 53.0) < cop(1.0, 50.0) < cop(1.0, 45.0)
    assert cop(10.0, 50.0) > cop(-10.0, 50.0)
    assert 1.0 <= cop(-30, 60) <= cop(15, 25) <= 7.0


def test_water_cop_curve_follows_the_outdoor_temperature() -> None:
    curve = WaterCop(0.42).curve(50.0)
    assert curve(0.0) == pytest.approx(WaterCop(0.42)(0.0, 50.0), rel=1e-6)


def test_water_cop_rejects_impossible_efficiency() -> None:
    with pytest.raises(ValueError, match="efficiency"):
        WaterCop(1.2)


# --- tank -----------------------------------------------------------------------


def test_flat_prices_keep_the_tank_at_its_minimum() -> None:
    plan = make_tank_plan(hours([0.2] * 24), [2.0] * 24, 47.0, TANK, PUMP)
    temps = [s.tank for s in plan.steps]
    assert min(temps) >= TANK.minimum - 0.3
    assert max(temps) <= TANK.minimum + 0.6  # no storing without a reason


def test_charges_before_a_price_peak_and_blocks_during_it() -> None:
    prices = [0.05] * 6 + [0.60] * 3 + [0.05] * 15
    plan = make_tank_plan(hours(prices), [2.0] * 24, 47.0, TANK, PUMP)
    before = plan.steps[5]
    peak = plan.steps[6:9]
    assert before.tank == pytest.approx(TANK.maximum)  # stored heat
    # ~300 l between 47 and 55 °C holds 2.8 kWh: under 1.5 h of the demand.
    assert sum(s.heat_kwh for s in peak) < 6.0 - 2.5
    assert peak[0].mode is TankMode.BLOCK
    assert min(s.tank for s in plan.steps) >= TANK.backup


def test_small_price_differences_do_not_pay_for_hot_water() -> None:
    prices = [0.19, 0.20, 0.21, 0.22] * 6
    plan = make_tank_plan(hours(prices), [2.0] * 24, 47.0, TANK, PUMP)
    assert max(s.tank for s in plan.steps) <= TANK.minimum + 1.5


def test_a_cold_tank_is_charged_and_the_immersion_heater_avoided() -> None:
    plan = make_tank_plan(hours([0.3] * 6), [2.0] * 6, 43.0, TANK, PUMP)
    assert plan.steps[0].mode is TankMode.CHARGE
    assert plan.steps[0].heat_kwh > 2.0
    assert plan.steps[-1].tank >= TANK.minimum - 0.3
    assert all(s.cop is None or s.cop > 1.5 for s in plan.steps)


def test_demand_must_match_the_hours() -> None:
    with pytest.raises(ValueError, match="demand"):
        make_tank_plan(hours([0.1] * 3), [1.0], 47.0, TANK, PUMP)


def test_tank_rejects_temperatures_out_of_order() -> None:
    with pytest.raises(ValueError, match="backup"):
        Tank(capacity=0.3, minimum=40, maximum=55, backup=42)
