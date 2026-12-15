from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.heat_pump_planner.domain.decision import (
    Action,
    Reason,
    Situation,
    decide,
    make_band,
    next_setpoint,
    setpoint_base,
)
from custom_components.heat_pump_planner.domain.messages import (
    decision_text,
    plan_text,
)
from custom_components.heat_pump_planner.domain.planner import (
    Limits,
    Machine,
    make_plan,
)
from custom_components.heat_pump_planner.domain.thermal import DEFAULT_PARAMS
from custom_components.heat_pump_planner.domain.timeline import PlanHour

HEL = ZoneInfo("Europe/Helsinki")
BAND = make_band(
    target=17, comfort_temperature=22, comfort=False, upper_margin=2, minimum=8
)


def situation(indoor: float | None = 16.0, **kw: object) -> Situation:
    values: dict[str, object] = {
        "indoor": indoor,
        "running": False,
        "since_change_s": 99999,
        "band": BAND,
        "minimum": 8,
        "plan_hours": 24,
    }
    values.update(kw)
    return Situation(**values)  # type: ignore[arg-type]


def test_band() -> None:
    assert (BAND.target, BAND.lower, BAND.upper) == (17, 8, 19)
    comfort = make_band(
        target=17, comfort_temperature=22, comfort=True, upper_margin=2, minimum=8
    )
    assert (comfort.target, comfort.lower, comfort.upper) == (22, 21.5, 22.5)
    humid = make_band(
        target=17,
        comfort_temperature=22,
        comfort=False,
        upper_margin=2,
        minimum=8,
        humidity_floor=12.0,
    )
    assert humid.lower == 12.0
    assert humid.humidity_rules
    assert not BAND.humidity_rules
    capped = make_band(
        target=10,
        comfort_temperature=22,
        comfort=False,
        upper_margin=1,
        minimum=8,
        humidity_floor=30.0,
    )
    assert capped.lower == 10.0  # never above the upper limit minus 1


@pytest.mark.parametrize(
    ("kw", "action", "reason"),
    [
        ({"indoor": None}, Action.KEEP, Reason.SENSOR_ERROR),
        ({"indoor": 7.0, "door_open_long": True}, Action.HEAT, Reason.MINIMUM),
        ({"door_open_long": True}, Action.OFF, Reason.DOOR_OPEN),
        (
            {"indoor": 19.6, "running": True, "since_change_s": 60},
            Action.OFF,
            Reason.ABOVE_UPPER,
        ),
        ({"running": True, "since_change_s": 60}, Action.KEEP, Reason.MIN_RUN),
        ({"since_change_s": 60}, Action.KEEP, Reason.MIN_OFF),
        ({"comfort": True, "sun_heating": True}, Action.HEAT, Reason.COMFORT),
        ({"preheat": True}, Action.HEAT, Reason.PREHEAT),
        ({"sun_heating": True}, Action.OFF, Reason.SUN),
        ({"indoor": 7.9, "minimum": 7}, Action.HEAT, Reason.BELOW_LOWER),
        ({"plan_ready": False}, Action.KEEP, Reason.NO_PLAN),
        ({"plan_hours": 0}, Action.HEAT, Reason.NO_PRICES_HEAT),
        ({"plan_hours": 0, "indoor": 18.0}, Action.OFF, Reason.NO_PRICES_OFF),
        ({"plan_heat_now": True}, Action.HEAT, Reason.PLAN_HEAT),
        ({}, Action.OFF, Reason.PLAN_OFF),
    ],
)
def test_rules_in_order(kw: dict, action: Action, reason: Reason) -> None:
    decision = decide(situation(**kw))
    assert (decision.action, decision.reason) == (action, reason)


def test_humidity_reason() -> None:
    band = make_band(
        target=17,
        comfort_temperature=22,
        comfort=False,
        upper_margin=2,
        minimum=8,
        humidity_floor=12.0,
    )
    decision = decide(situation(indoor=11.0, band=band))
    assert decision.reason is Reason.HUMIDITY
    assert decision.values["limit"] == 12.0


def test_setpoint() -> None:
    assert setpoint_base(17.2, 1.0, 16, 30, 1.0) == 19
    assert setpoint_base(10, 1.0, 16, 30, 1.0) == 16
    assert setpoint_base(17.0, 1.0, 16, 30, 0.5) == 18.5
    assert setpoint_base(40, 1.0, 16, 30, 0) == 30
    common = {"base": 19.0, "lowest": 16.0, "aim": 17.0, "running": True}
    assert next_setpoint(current=19, indoor=18, since_change_s=2000, **common) == 18
    assert next_setpoint(current=19, indoor=18, since_change_s=60, **common) == 19
    assert next_setpoint(current=17, indoor=15, since_change_s=60, **common) == 19
    assert next_setpoint(current=17, indoor=16.4, since_change_s=2000, **common) == 18
    assert next_setpoint(current=17, indoor=17, since_change_s=2000, **common) == 17
    assert next_setpoint(current=19, indoor=17, since_change_s=2000, **common) == 19
    off = {**common, "running": False}
    assert next_setpoint(current=17, indoor=17, since_change_s=0, **off) == 19


def test_texts() -> None:
    now = datetime(2026, 12, 15, 10, tzinfo=UTC)
    decision = decide(situation(running=True, since_change_s=3600))
    sv = decision_text(decision, "sv", HEL, now)
    assert sv == "Minsta gångtid till 13:00"
    en = decision_text(decision, "en-GB", HEL, now, observing=True)
    assert en == "(Observing) Would wait: Minimum run time until 13:00"
    assert decision_text(decide(situation()), "fi", HEL, now, plan="P") == "P"

    hours = [
        PlanHour(now + timedelta(hours=i), 1.0, p, -5.0, False)
        for i, p in enumerate([0.6] * 3 + [0.1] * 21)
    ]
    limits = Limits(8, 17, 19, 15)
    result = make_plan(hours, 16.5, 16.5, DEFAULT_PARAMS, limits, Machine())
    assert plan_text(result, "sv", HEL).startswith("Av – nästa värme 15:00")
    on = make_plan(hours[3:], 15, 15, DEFAULT_PARAMS, limits, Machine())
    assert plan_text(on, "en", HEL).startswith(("Holding", "Storing"))
    empty = make_plan([], 15, 15, DEFAULT_PARAMS, limits, Machine())
    assert plan_text(empty, "sv", HEL) == "Ingen plan – saknar priser"


def test_later_days_are_named_in_the_language() -> None:
    from datetime import UTC, datetime

    from custom_components.heat_pump_planner.domain.messages import _when

    ref = datetime(2026, 12, 15, 10, tzinfo=UTC)
    friday = datetime(2026, 12, 18, 3, tzinfo=UTC)
    assert _when(friday, HEL, "sv", ref) == "fre 05:00"
    assert _when(friday, HEL, "en", ref) == "Fri 05:00"
    assert _when(ref, HEL, "sv", ref) == "12:00"


def test_a_week_ahead_has_the_date() -> None:
    from datetime import UTC, datetime

    from custom_components.heat_pump_planner.domain.messages import _when

    ref = datetime(2026, 12, 15, 10, tzinfo=UTC)
    assert _when(datetime(2026, 12, 22, 6, tzinfo=UTC), HEL, "sv", ref) == (
        "tis 22.12. 08:00"
    )
