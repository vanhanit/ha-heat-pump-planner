# Changelog

## 0.1.1

- Weekdays in the plan text in the user's language; times today without a weekday.
- "Upper limit" renamed "Upper margin" (Övre marginal).

## 0.1.0

First release: replaces the "Smart värme" YAML package.

- Two-node heat model (air and structure) learned nightly from recorder statistics.
- Plans up to 7 days with published prices and the price forecast of Electricity Cost Tracker.
- An hour of heating that delivers no heat now costs its electricity, so the plan no longer keeps the heat pump on in expensive hours.
- Stored heat above the target counts at half its value at the end of the plan.
- Starts are checked with the power meter; standby power is cut when idle.
- Observe mode, comfort mode, planned arrival, humidity guard, door and sun handling.
- Swedish and English translations.
