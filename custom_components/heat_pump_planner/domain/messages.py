"""Short texts for decisions and plans, in Swedish and English."""

from __future__ import annotations

from datetime import datetime, timedelta, tzinfo
from typing import Any, Final

from .decision import Action, Decision, Reason
from .house import HousePlan
from .planner import Mode, Plan

TEXTS: Final[dict[str, dict[str, str]]] = {
    "sv": {
        Reason.SENSOR_ERROR: "Ingen innetemperatur – ingen ändring",
        Reason.MINIMUM: "Under lägsta temperatur ({indoor}° < {limit}°)",
        Reason.DOOR_OPEN: "Porten är öppen",
        Reason.ABOVE_UPPER: "Över övre gränsen ({indoor}° ≥ {limit}°)",
        Reason.MIN_RUN: "Minsta gångtid till {until}",
        Reason.MIN_OFF: "Vilotid till {until}",
        Reason.COMFORT: "Komfortläge",
        Reason.PREHEAT: "Förvärmning före ankomst",
        Reason.SUN: "Solen värmer",
        Reason.HUMIDITY: "Fuktskydd – håller minst {limit}°",
        Reason.BELOW_LOWER: "Under undre gränsen ({indoor}° < {limit}°)",
        Reason.NO_PLAN: "Väntar på planen",
        Reason.NO_PRICES_HEAT: "Inga priser – håller målet",
        Reason.NO_PRICES_OFF: "Inga priser – över målet",
        Reason.PLAN_HEAT: "{plan}",
        Reason.PLAN_OFF: "{plan}",
        "observe": "(Bevakar) Skulle {verb}: {text}",
        Action.HEAT: "värma",
        Action.OFF: "stänga av",
        Action.KEEP: "vänta",
        "text_plan_none": "Ingen plan – saknar priser",
        "text_plan_store": "Lagrar värme inför dyrare timmar",
        "text_plan_hold": "Håller {aim}°",
        "text_plan_floor": "Håller lägsta nivån {aim}° (dyra timmar)",
        "text_plan_pause": " – paus {when}",
        "text_plan_off": "Av – nästa värme {when}, lägst {low}°",
        "text_plan_idle": "Ingen värme behövs de närmaste {hours} h (lägst {low}°)",
        "text_plan_infeasible": " ⚠️ klarar inte lägsta temperaturen",
        "house_store": "Rummen lagrar värme ({offset}°)",
        "house_hold": "Rummen håller sina börvärden",
        "house_low": "Rummen sparar ({offset}°)",
        "house_tank": "tanken till {target}°",
        "house_wait": "tanken vilar (minst {target}°)",
        "notify_title": "Smart värme",
        "notify_on": "🔥 Värme PÅ ({setpoint}°)",
        "notify_off": "❄️ Värme AV efter {hours} h",
        "notify_start_failed": (
            "Värmepumpen startade inte (under {watts} W efter två försök). "
            "Uttaget bröts – nytt försök efter vilotiden."
        ),
        "notify_idle_cut": "Värmepumpens uttag och fläkten bröts (standby).",
    },
    "en": {
        Reason.SENSOR_ERROR: "No indoor temperature – no change",
        Reason.MINIMUM: "Below the minimum ({indoor}° < {limit}°)",
        Reason.DOOR_OPEN: "The door is open",
        Reason.ABOVE_UPPER: "Above the upper limit ({indoor}° ≥ {limit}°)",
        Reason.MIN_RUN: "Minimum run time until {until}",
        Reason.MIN_OFF: "Pause until {until}",
        Reason.COMFORT: "Comfort mode",
        Reason.PREHEAT: "Preheating before arrival",
        Reason.SUN: "The sun is heating",
        Reason.HUMIDITY: "Humidity protection – keeping at least {limit}°",
        Reason.BELOW_LOWER: "Below the lower limit ({indoor}° < {limit}°)",
        Reason.NO_PLAN: "Waiting for the plan",
        Reason.NO_PRICES_HEAT: "No prices – holding the target",
        Reason.NO_PRICES_OFF: "No prices – above the target",
        Reason.PLAN_HEAT: "{plan}",
        Reason.PLAN_OFF: "{plan}",
        "observe": "(Observing) Would {verb}: {text}",
        Action.HEAT: "heat",
        Action.OFF: "turn off",
        Action.KEEP: "wait",
        "text_plan_none": "No plan – no prices",
        "text_plan_store": "Storing heat before dearer hours",
        "text_plan_hold": "Holding {aim}°",
        "text_plan_floor": "Holding the lowest level {aim}° (dear hours)",
        "text_plan_pause": " – pause {when}",
        "text_plan_off": "Off – next heat {when}, lowest {low}°",
        "text_plan_idle": "No heat needed for the next {hours} h (lowest {low}°)",
        "text_plan_infeasible": " ⚠️ cannot keep the minimum",
        "house_store": "Rooms store heat ({offset}°)",
        "house_hold": "Rooms hold their setpoints",
        "house_low": "Rooms save ({offset}°)",
        "house_tank": "tank to {target}°",
        "house_wait": "tank rests (at least {target}°)",
        "notify_title": "Heat Pump Planner",
        "notify_on": "🔥 Heat ON ({setpoint}°)",
        "notify_off": "❄️ Heat OFF after {hours} h",
        "notify_start_failed": (
            "The heat pump did not start (under {watts} W after two attempts). "
            "The socket was turned off; a new attempt follows after the pause."
        ),
        "notify_idle_cut": "The heat pump socket and fan were turned off (standby).",
    },
}


def _texts(language: str) -> dict[str, str]:
    return TEXTS.get(language.split("-", maxsplit=1)[0].lower(), TEXTS["en"])


def text(key: str, language: str, **values: Any) -> str:
    """Return a fixed text (notifications), filled with ``values``."""
    return _texts(language)[key].format(**values)


WEEKDAYS: Final = {
    "sv": ("mån", "tis", "ons", "tor", "fre", "lör", "sön"),
    "en": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
}


def _when(moment: datetime, tz: tzinfo, language: str, ref: datetime) -> str:
    """``HH:MM`` today, else the weekday and ``HH:MM``, in the language."""
    local = moment.astimezone(tz)
    clock = local.strftime("%H:%M")
    days_ahead = (local.date() - ref.astimezone(tz).date()).days
    if days_ahead == 0:
        return clock
    days = WEEKDAYS.get(language.split("-", maxsplit=1)[0].lower(), WEEKDAYS["en"])
    day = days[local.weekday()]
    if days_ahead >= 6:  # the same weekday could be read as this week
        day += f" {local.day}.{local.month}."
    return f"{day} {clock}"


def plan_text(plan: Plan, language: str, tz: tzinfo) -> str:
    """One line about the plan."""
    t = _texts(language)
    if not plan.steps:
        return t["text_plan_none"]
    low = round(min(s.air for s in plan.steps), 1)
    if plan.heat_now:
        mode = plan.mode_now
        if mode is Mode.STORE:
            text = t["text_plan_store"]
        else:
            aim = round(plan.limits.aim(mode or Mode.HOLD), 1)
            text = (
                t["text_plan_floor"] if mode is Mode.FLOOR else t["text_plan_hold"]
            ).format(aim=aim)
        if plan.next_stop:
            text += t["text_plan_pause"].format(
                when=_when(plan.next_stop, tz, language, plan.steps[0].start)
            )
    elif plan.next_start:
        text = t["text_plan_off"].format(
            when=_when(plan.next_start, tz, language, plan.steps[0].start), low=low
        )
    else:
        text = t["text_plan_idle"].format(hours=len(plan.steps), low=low)
    if plan.infeasible:
        text += t["text_plan_infeasible"]
    return text


def decision_text(
    decision: Decision,
    language: str,
    tz: tzinfo,
    now: datetime,
    *,
    plan: str = "",
    observing: bool = False,
) -> str:
    """Return the reason shown to the user, at most 255 characters."""
    t = _texts(language)
    values: dict[str, Any] = dict(decision.values) | {"plan": plan}
    if "seconds_left" in values:
        values["until"] = (
            (now + timedelta(seconds=values["seconds_left"]))
            .astimezone(tz)
            .strftime("%H:%M")
        )
    text = t[decision.reason].format(**values)
    if observing:
        text = t["observe"].format(verb=t[decision.action], text=text)
    return text[:255]


def house_text(plan: HousePlan | None, language: str, tz: tzinfo) -> str:
    """One line about the house's hour, and when the rooms change next."""
    t = _texts(language)
    if plan is None or not plan.steps:
        return t["text_plan_none"]
    first = plan.steps[0]
    offset = round(first.room_setpoint - plan.rooms.limits.target, 1)
    key = "house_store" if offset > 0 else "house_low" if offset < 0 else "house_hold"
    text = t[key].format(offset=f"{offset:+}")
    change = next(
        (s.start for s in plan.steps if s.room_setpoint != first.room_setpoint), None
    )
    if change:
        text += f" → {_when(change, tz, language, first.start)}"
    target = first.tank_target
    text += ", " + t["house_wait" if target is None else "house_tank"].format(
        target=f"{plan.tank.tank.minimum if target is None else target:g}"
    )
    return text[:255]
