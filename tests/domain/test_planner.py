from datetime import UTC, datetime, timedelta

import pytest

from custom_components.heat_pump_planner.domain.planner import (
    Limits,
    Machine,
    Mode,
    Plan,
    make_plan,
)
from custom_components.heat_pump_planner.domain.thermal import DEFAULT_PARAMS
from custom_components.heat_pump_planner.domain.timeline import PlanHour

START = datetime(2026, 12, 15, 10, tzinfo=UTC)
LIMITS = Limits(minimum=8, target=17, upper=19, lowest_hold=15)
MACHINE = Machine()


def hours(prices: list[float], outdoor: float = -5.0) -> list[PlanHour]:
    return [
        PlanHour(START + timedelta(hours=i), 1.0, p, outdoor, False)
        for i, p in enumerate(prices)
    ]


def plan(prices: list[float], air: float = 17, mass: float = 17, **kw: object) -> Plan:
    limits = kw.pop("limits", LIMITS)
    outdoor = kw.pop("outdoor", -5.0)
    return make_plan(
        hours(prices, outdoor),  # type: ignore[arg-type]
        air,
        mass,
        DEFAULT_PARAMS,
        limits,  # type: ignore[arg-type]
        MACHINE,
        **kw,  # type: ignore[arg-type]
    )


def test_stores_heat_before_a_price_spike_and_pauses_during_it() -> None:
    prices = [0.10] * 10 + [0.60] * 12 + [0.10] * 20
    result = plan(prices)
    spike = result.steps[10:22]
    assert sum(s.on for s in spike) <= 1
    assert max(s.air for s in result.steps[:10]) >= 18.5  # stored
    assert not result.infeasible
    assert result.cost_within(24) > 0


def test_never_runs_above_the_upper_limit_and_starts_off_when_warm() -> None:
    result = plan([0.10] * 24, air=22, mass=21)
    assert result.steps[0].mode is Mode.OFF
    assert all(s.air <= LIMITS.upper + 0.3 + 1e-6 for s in result.steps if s.on)


def test_running_always_delivers_at_least_the_lowest_output() -> None:
    result = plan([0.10] * 12 + [0.30] * 12 + [0.10] * 12)
    for step in result.steps:
        if step.on:
            lowest = MACHINE.min_share * MACHINE.max_heat(step.outdoor) * step.hours
            assert step.heat_kwh >= lowest - 1e-6
            assert step.electricity_kwh > 0
        else:
            assert step.heat_kwh == 0


def test_keeps_the_minimum_even_when_expensive() -> None:
    limits = Limits(minimum=8, target=10, upper=12, lowest_hold=8.3)
    result = plan([2.0] * 48, air=9, mass=9, outdoor=-20, limits=limits)
    assert min(s.air for s in result.steps) >= 8 - 0.2
    assert not result.infeasible
    assert result.heating_hours > 0


def test_flags_a_plan_that_cannot_keep_the_minimum() -> None:
    weak = Machine(max_power_kw=0.05)
    result = make_plan(
        hours([0.1] * 24, outdoor=-30), 9, 9, DEFAULT_PARAMS, LIMITS, weak
    )
    assert result.infeasible


def test_minimum_run_time() -> None:
    result = plan([0.1, 0.5] * 18, air=16, mass=16)
    runs = []
    length = 0
    for step in result.steps[:-1]:
        if step.on:
            length += 1
        elif length:
            runs.append(length)
            length = 0
    assert runs
    assert min(runs) >= MACHINE.min_run_hours


def test_a_fresh_start_must_keep_running() -> None:
    expensive_now = [1.0] * 3 + [0.1] * 21
    assert plan(expensive_now, running_hours=0.5).steps[0].on
    assert not plan(expensive_now, running_hours=None).steps[0].on


def test_comfort_weight_trades_warmth_for_money() -> None:
    prices = [0.10, 0.30] * 24
    cheap = plan(prices, air=12, mass=12, comfort_weight=0.1)
    warm = plan(prices, air=12, mass=12, comfort_weight=5.0)
    assert cheap.cost_within(48) < warm.cost_within(48)
    avg = lambda p: sum(s.air for s in p.steps) / len(p.steps)  # noqa: E731
    assert avg(cheap) < avg(warm)


def test_plan_properties() -> None:
    result = plan([0.6] * 3 + [0.1] * 21, air=16.5, mass=16.5)
    assert not result.heat_now
    assert result.next_start == START + timedelta(hours=3)
    assert result.next_stop is None
    assert result.run_peak is None
    running = plan([0.1] * 6 + [0.9] * 6 + [0.1] * 12, air=15, mass=15)
    assert running.heat_now
    assert running.next_stop is not None
    assert running.run_peak is not None
    assert running.mode_now in (Mode.HOLD, Mode.STORE, Mode.FLOOR)
    empty = make_plan([], 15, 15, DEFAULT_PARAMS, LIMITS, MACHINE)
    assert empty.steps == ()
    assert not empty.heat_now
    assert empty.mode_now is None


def test_limits() -> None:
    assert LIMITS.aim(Mode.STORE) == 19
    assert LIMITS.aim(Mode.HOLD) == 17
    assert LIMITS.aim(Mode.FLOOR) == 15  # the heat pump cannot hold lower
    assert Limits(8, 17, 19).aim(Mode.FLOOR) == pytest.approx(8.3)
    with pytest.raises(ValueError, match="minimum"):
        Limits(minimum=20, target=17, upper=19)


def test_a_fan_adds_to_the_electricity_of_every_running_hour() -> None:
    def steps(machine: Machine) -> tuple:
        # Far under the minimum: both plans must run in every hour.
        return make_plan(
            hours([0.1] * 3), 7.0, 7.0, DEFAULT_PARAMS, LIMITS, machine
        ).steps

    for without, with_fan in zip(
        steps(Machine()), steps(Machine(extra_kw=0.1)), strict=True
    ):
        assert without.on
        assert with_fan.on
        assert with_fan.heat_kwh == pytest.approx(without.heat_kwh)
        assert with_fan.electricity_kwh - without.electricity_kwh == pytest.approx(0.1)


def test_a_fan_that_rests_at_low_output_uses_less() -> None:
    machine = Machine(max_power_kw=1.8, extra_kw=0.032, extra_low_share=0.3)
    assert float(machine.fan_kw(0.25)) == pytest.approx(0.0096)
    assert float(machine.fan_kw(1.5)) == pytest.approx(0.032)
