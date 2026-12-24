from dataclasses import replace
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from custom_components.heat_pump_planner.domain.cop import (
    CopCurve,
    heat_share,
    part_load_factor,
)
from custom_components.heat_pump_planner.domain.fit import (
    Row,
    at_bound,
    fit_params,
    lowest_power,
    make_segments,
    nelder_mead,
    simulation_errors,
)
from custom_components.heat_pump_planner.domain.humidity import (
    dew_point,
    humidity_floor,
)
from custom_components.heat_pump_planner.domain.thermal import (
    DEFAULT_PARAMS,
    ThermalParams,
    advance,
    run_controlled,
)

PARAMS = ThermalParams(air_capacity=1.0, mass_capacity=8.0, loss=0.08, coupling=0.8)


def test_cop_curve_interpolates_and_is_flat_outside() -> None:
    cop = CopCurve()
    assert cop(2) == pytest.approx(3.25)
    assert cop(-7) == pytest.approx(2.77)
    assert cop(1.5) == pytest.approx((3.16 + 3.25) / 2)
    assert cop(-60) == pytest.approx(1.3)
    assert cop(40) == pytest.approx(5.2)
    assert CopCurve(scale=0.5)(2) == pytest.approx(1.625)
    assert list(cop.many([2, -7])) == pytest.approx([3.25, 2.77])
    with pytest.raises(ValueError, match="two points"):
        CopCurve([3.0])


def test_part_load_factor() -> None:
    assert part_load_factor(1.0, 0.25) == pytest.approx(1.0)
    assert part_load_factor(0.0, 0.25) == pytest.approx(1.25)
    assert part_load_factor(2.0, 0.25) == pytest.approx(1.0)
    assert list(part_load_factor(np.array([0.5, 1]), 0.2)) == pytest.approx([1.1, 1])


def test_heat_share_is_the_inverse_of_the_planners_electricity() -> None:
    for share in (0.1, 0.4, 0.8, 1.0):
        power = share / float(part_load_factor(share, 0.5))
        assert float(heat_share(power, 0.5)) == pytest.approx(share)
    assert float(heat_share(0.0, 0.5)) == 0
    assert float(heat_share(1.1, 0.5)) == pytest.approx(1.1)
    assert float(heat_share(0.3, 0.0)) == pytest.approx(0.3)


def test_params_must_be_positive() -> None:
    with pytest.raises(ValueError, match="loss"):
        ThermalParams(1, 1, 0, 1)


def test_cooling_goes_towards_outdoor_and_mass_lags() -> None:
    air, mass = advance(PARAMS, 20.0, 20.0, -10.0, 0.0, 10.0, substeps=60)
    assert -10 < air < 20
    assert mass > air  # the structure keeps its heat longer
    # Without heat for very long, everything reaches the outdoor temperature.
    air, mass = advance(PARAMS, 20.0, 20.0, -10.0, 0.0, 2000.0, substeps=200)
    assert air == pytest.approx(-10, abs=0.01)
    assert mass == pytest.approx(-10, abs=0.01)


def test_steady_state_heat_balances_loss() -> None:
    heat = PARAMS.steady_heat(20, -10)
    assert heat == pytest.approx(2.4)
    air, mass = advance(PARAMS, 20.0, 20.0, -10.0, heat, 500.0, substeps=100)
    assert air == pytest.approx(20, abs=0.01)
    assert mass == pytest.approx(20, abs=0.01)


def test_backward_euler_is_stable_with_long_steps() -> None:
    fast = ThermalParams(0.1, 1.0, 1.0, 10.0)
    air, mass = advance(fast, 20.0, 10.0, 0.0, 0.0, 5.0, substeps=1)
    assert 0 <= air <= 20
    assert 0 <= mass <= 20


def test_controlled_run_reaches_target_and_respects_min_output() -> None:
    result = run_controlled(PARAMS, 15.0, 15.0, -10.0, 17.0, 0.5, 8.0, 1.0)
    assert float(result.air) == pytest.approx(17.0, abs=0.01)
    assert 0 < float(result.output_share) <= 1
    # Above the target the heat pump still gives its lowest output.
    warm = run_controlled(PARAMS, 22.0, 22.0, 10.0, 17.0, 1.5, 5.0, 1.0)
    assert float(warm.heat_kwh) == pytest.approx(1.5)
    assert float(warm.air) > 22.0
    # Not enough power: full output all the time.
    cold = run_controlled(PARAMS, 10.0, 10.0, -30.0, 20.0, 0.1, 1.0, 1.0)
    assert float(cold.heat_kwh) == pytest.approx(1.0)
    assert float(cold.output_share) == pytest.approx(1.0)


def test_controlled_run_works_on_grids() -> None:
    air = np.array([[10.0, 15.0], [18.0, 20.0]])
    result = run_controlled(PARAMS, air, air, -5.0, 17.0, 0.3, 4.0, 1.0)
    assert np.shape(result.air) == (2, 2)
    assert np.all(np.asarray(result.heat_kwh) >= 0.3 - 1e-9)


def test_dew_point_and_humidity_floor_round_trip() -> None:
    dew = dew_point(10.0, 80.0)
    assert dew == pytest.approx(6.7, abs=0.1)
    assert humidity_floor(dew, 80.0) == pytest.approx(10.0, abs=1e-6)
    assert humidity_floor(dew, 60.0) > 10.0
    with pytest.raises(ValueError, match="relative humidity"):
        dew_point(10, 0)
    with pytest.raises(ValueError, match="relative humidity"):
        humidity_floor(5, 120)


def test_nelder_mead_finds_a_minimum() -> None:
    best = nelder_mead(lambda x: float((x[0] - 1) ** 2 + (x[1] + 2) ** 2), np.zeros(2))
    assert best == pytest.approx([1, -2], abs=1e-3)


MAX_KW = 1.8


def _history(
    params: ThermalParams,
    hours: int,
    step: timedelta,
    *,
    bonus: float = 0.0,
    start_loss: float = 0.0,
) -> list[Row]:
    """Measured history of a building with ``params``, heated in bursts."""
    cop = CopCurve()
    start = datetime(2026, 12, 1, tzinfo=UTC)
    rows = []
    air = mass = 15.0
    n = int(timedelta(hours=hours) / step)
    for i in range(n):
        moment = start + i * step
        outdoor = -5 + 5 * np.sin(i * step.total_seconds() / 3600 / 24 * 2 * np.pi)
        into = (i * step) % timedelta(hours=14)
        power = 0.0
        if into < timedelta(hours=3):
            power = 1.5
        elif timedelta(hours=6) <= into < timedelta(hours=10):
            power = 0.25
        rows.append(
            Row(
                moment,
                round(float(air), 2),
                float(outdoor),
                power,
                round(float(mass), 2),
            )
        )
        useful = power
        if power and not (rows[-2].power_kw if len(rows) > 1 else 0):
            useful -= start_loss * MAX_KW / (step / timedelta(hours=1))
        heat = float(heat_share(useful / MAX_KW, bonus)) * MAX_KW * cop(float(outdoor))
        air, mass = advance(params, air, mass, outdoor, heat, step / timedelta(hours=1))
    return rows


STEP = timedelta(minutes=15)


def test_fit_learns_the_model_and_the_low_output_from_history() -> None:
    segments = make_segments(_history(PARAMS, 96, STEP, bonus=0.7), STEP, CopCurve())
    assert len(segments) == 1
    result = fit_params(
        segments, DEFAULT_PARAMS, 0.25, start_bonus=0.5, max_power_kw=MAX_KW
    )
    assert result.accepted
    assert result.rmse < 0.1
    assert result.params.loss == pytest.approx(PARAMS.loss, rel=0.1)
    assert result.params.mass_capacity == pytest.approx(8.0, rel=0.2)
    assert 0.5 < result.part_load_bonus < 0.75  # held near its usual 0.5
    assert simulation_errors(result.params, segments, 0.25).size > 0
    assert lowest_power(segments, STEP) == pytest.approx(0.25)


def test_fit_learns_what_a_start_costs() -> None:
    def learned(loss: float) -> float:
        rows = _history(PARAMS, 96, STEP, bonus=0.5, start_loss=loss)
        rows = [replace(r, power_kw=1.5 if r.power_kw else 0.0) for r in rows]
        segments = make_segments(rows, STEP, CopCurve())
        return fit_params(
            segments, PARAMS, 0.25, start_bonus=0.5, max_power_kw=MAX_KW
        ).start_loss

    assert learned(0.02) < learned(0.2)


def test_fit_recovers_from_a_model_gone_astray() -> None:
    """Seen in use: the structure ended at its limit and stayed there."""
    segments = make_segments(_history(PARAMS, 96, STEP, bonus=0.5), STEP, CopCurve())
    astray = ThermalParams(5.05, 200.0, 0.116, 0.252)
    result = fit_params(segments, astray, 0.25, start_bonus=0.5, max_power_kw=MAX_KW)
    assert result.accepted
    assert result.params.mass_capacity == pytest.approx(8.0, rel=0.2)


def test_a_model_at_its_limit_is_refused() -> None:
    assert at_bound(ThermalParams(5.05, 200.0, 0.116, 0.252))
    assert not at_bound(DEFAULT_PARAMS)


def test_a_draught_at_the_structure_sensor_does_little_harm() -> None:
    rows = _history(PARAMS, 96, STEP, bonus=0.5)
    rows = [
        replace(r, structure=(r.structure or 0) - 15) if i % 48 < 2 else r
        for i, r in enumerate(rows)
    ]
    segments = make_segments(rows, STEP, CopCurve())
    result = fit_params(
        segments, DEFAULT_PARAMS, 0.25, start_bonus=0.5, max_power_kw=MAX_KW
    )
    assert result.accepted
    assert result.params.mass_capacity == pytest.approx(8.0, rel=0.25)


def test_fit_works_without_a_structure_sensor() -> None:
    rows = [replace(r, structure=None) for r in _history(PARAMS, 96, STEP, bonus=0.5)]
    segments = make_segments(rows, STEP, CopCurve())
    result = fit_params(
        segments, DEFAULT_PARAMS, 0.25, start_bonus=0.5, max_power_kw=MAX_KW
    )
    assert result.accepted
    assert result.rmse < 0.1


def test_lowest_power_needs_steady_running() -> None:
    rows = [
        replace(r, power_kw=1.5 * (i % 2))
        for i, r in enumerate(_history(PARAMS, 24, STEP))
    ]
    assert lowest_power(make_segments(rows, STEP, CopCurve()), STEP) is None
    # A burst after a defrost every hour belongs to the lowest output.
    rows = [replace(r, power_kw=1.0 if i % 4 == 0 else 0.2) for i, r in enumerate(rows)]
    assert lowest_power(make_segments(rows, STEP, CopCurve()), STEP) == pytest.approx(
        0.4
    )


def test_segments_split_at_gaps_and_stuck_sensors() -> None:
    rows = _history(PARAMS, 60, STEP)
    # A 1-hour gap after 20 h and a sensor stuck for 3 h after 40 h.
    rows = rows[:80] + rows[84:]
    stuck = rows[156].indoor
    rows = [
        replace(r, indoor=stuck) if 156 <= i < 168 else r for i, r in enumerate(rows)
    ]
    segments = make_segments(rows, STEP, CopCurve())
    assert [len(s.indoor) for s in segments] == [80, 76, 68]
    assert fit_params([], DEFAULT_PARAMS, 0.25).accepted is False


def test_a_prior_keeps_what_a_steady_house_cannot_tell() -> None:
    step = timedelta(minutes=15)
    rows = [
        Row(r.start, 22.0 + 0.1 * (i % 2), 0.0, 0.55)
        for i, r in enumerate(_history(PARAMS, 96, step))
    ]
    segments = make_segments(rows, step, CopCurve())
    result = fit_params(segments, PARAMS, 0.25, prior=PARAMS, prior_weight=0.02)
    assert result.accepted
    heat = 0.55 * CopCurve()(0.0)
    assert result.params.loss == pytest.approx(heat / 22.05, rel=0.05)
    assert result.params.mass_capacity == pytest.approx(PARAMS.mass_capacity, rel=0.3)


def test_heat_in_bursts_is_spread_and_tap_water_left_out() -> None:
    step = timedelta(minutes=15)
    rows = [
        Row(r.start, r.indoor, 0.0, 2.0 if i % 8 < 4 else 0.0)
        for i, r in enumerate(_history(PARAMS, 48, step))
    ]
    (segment,) = make_segments(
        rows, step, CopCurve(), smooth=timedelta(hours=2), other_heat_kw=0.2
    )
    mean = CopCurve()(0.0)  # half of the time 2 kW
    assert segment.heat_kw()[20:] == pytest.approx(mean - 0.2)
