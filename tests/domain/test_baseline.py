"""The thermostat the planner is compared with."""

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.heat_pump_planner.domain.baseline import Baseline
from custom_components.heat_pump_planner.domain.planner import Machine
from custom_components.heat_pump_planner.domain.thermal import ThermalParams

NOW = datetime(2026, 12, 15, tzinfo=UTC)
PARAMS = ThermalParams(2.0, 7.0, 0.09, 0.7)
COMMON = {"outdoor": 0.0, "target": 16.0, "params": PARAMS, "machine": Machine()}


def run(baseline: Baseline, hours: int, start: datetime = NOW, **kw: float) -> datetime:
    values = {"air": 16.0, "mass": 16.0, "price": 0.2, "power_kw": 0.0, **kw}
    for n in range(hours * 60 + 1):
        baseline.update(start + timedelta(minutes=n), **values, **COMMON)
    return start + timedelta(hours=hours)


def test_thermostat_pays_for_the_heat_loss() -> None:
    b = Baseline()
    assert b.saved is None
    run(b, 48)
    assert b.air == pytest.approx(16.2, abs=0.6)
    # 0.09 kW/°C over 16 °C for 48 h is 69 kWh of heat
    assert b.heat_kwh == pytest.approx(69, rel=0.12)
    assert b.cost == pytest.approx(b.kwh * 0.2)
    assert b.actual_cost == 0
    assert b.saved == pytest.approx(b.cost, rel=0.1)


def test_stored_heat_counts() -> None:
    warm, cold = Baseline(), Baseline()
    run(warm, 1)
    run(cold, 1)
    later = NOW + timedelta(hours=1)
    run(warm, 1, later, air=19.0, mass=18.0, power_kw=1.0)
    run(cold, 1, later, power_kw=1.0)
    assert warm.actual_cost == pytest.approx(0.2)
    assert warm.stored_kwh - cold.stored_kwh == pytest.approx(2 * 3 + 7 * 2)
    assert warm.saved is not None
    assert cold.saved is not None
    assert warm.saved > cold.saved


def test_a_gap_is_not_counted_and_keeps_the_saving() -> None:
    b = Baseline()
    end = run(b, 5, air=17.0, mass=17.0, power_kw=0.1)
    before = b.saved
    b.update(
        end + timedelta(hours=6), air=15.0, mass=15.0, price=9, power_kw=9, **COMMON
    )
    assert b.saved == pytest.approx(before)
    b.pause()
    b.update(
        end + timedelta(hours=7), air=14.0, mass=14.0, price=9, power_kw=9, **COMMON
    )
    assert b.saved == pytest.approx(before)
