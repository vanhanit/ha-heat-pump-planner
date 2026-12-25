# Changelog

## Unreleased

- `esphome/`: the compressor limit only rises when the tank does not get warmer, and a defrost no longer counts as falling behind.
- `esphome/`: the compressor limit is at least 50 RPS until the heat pump has heated for 5 minutes. It did not start with a limit of 30.
- `esphome/`: the raised compressor limit goes down again step by step when the tank warms fast.
- `esphome/`: no compressor limit is written in the first minute after a restart until the outdoor temperature is read. It gave a short speed peak.
- `esphome/`: a charge is over when the heat pump stops itself and the tank is warm enough. Before, it asked for heat again at once.

## 0.4.0

- Fixed: the room fan was not started while the plan heated (since 0.3.0). It is now looked after in every minute that needs no other command.
- New option *Room fan time at low output*: the fan runs only that part of each hour while the heat pump is at low output, where it is a large share of the electricity. The plan and the savings count it.
- What a start costs is learned with the heat model; the option is the first guess.
- How much warmer the heat pump's own sensor reads than the room is learned while the heat pump regulates; the option is the first guess.
- The lowest output is now the mean of whole hours, so the bursts after each defrost count.
- `esphome/`: the compressor limit follows the outdoor temperature gently (2.5 RPS per degree below 0 °C) instead of being let free at -10 °C, and rises step by step when the tank stays cold. **Breaking**: use `id(tank_ctrl).speed_limit(mild, full)`.
- `esphome/`: rests with the charge pump allowed, one slider for the tank temperature, BMS status and writes shown, measured pump points.

## 0.3.1

- New option *Room fan power*: the fan runs with the heat pump, so its electricity counts in the plan and in *Saved against thermostat*. At low output it is a noticeable share.

## 0.3.0

- The setpoint follows what the plan aims at in the present hour, rounded to the nearest degree. It used the highest temperature of the whole run, rounded up, so the heat pump ran at full power, overshot the upper limit and stopped and started. While the room overshoots, the setpoint is lowered step by step; when the heat pump holds back although the room is too cold, it is raised by at most 2 °C. The setpoint is now also adjusted during the minimum run time.
- New optional sensor *Structure temperature*: a sensor in a slow part of the building. The heat model is fitted to it as well, and the estimate of the structure follows it slowly. Readings during and an hour after an open door are left out of the estimate.
- The model fit also learns how much more efficient the heat pump is at low output, and its lowest steady power. It starts from the default model as well as the present one, and refuses a model whose values end at their limits. Such a model stored earlier is dropped.
- Predicted prices are no longer damped, for a house as well: over Nov–Dec 2026 they were better as they are.
- New sensor *Saved against thermostat*: what a plain thermostat at the target would have cost in the model, minus the measured cost, with stored heat counted.

## 0.2.0

- New kind of heat pump: *a house, through a water tank*. It plans the room thermostats and the tank temperature from prices, weather and a learned heat model, and can control each separately. Both start off (observing).
- Adding the integration first asks what the heat pump heats. Existing entries keep working unchanged.
- `esphome/`: a tank controller for an ESP32 on a CTC EcoLogic S. The planner sends it the hours ahead (*Tank strategy action*); it keeps running by its own rules when Home Assistant or WiFi is away.
- `esphome/`: a charge pump controller that finds the temperature difference with the lowest electricity use, on the ESP alone.

## 0.1.6

- No commands while the heat pump's or the socket's state is unknown (right after a restart), so a running heat pump is never taken for a stopped one.

## 0.1.5

- *Heat by plan* is unknown, not off, while there is no plan yet (after a restart, before the indoor temperature is known). It looked like a short pause in the history.

## 0.1.4

- The plan attribute also holds each hour's outdoor temperature, heat and electricity.

## 0.1.3

- The last value of the indoor, outdoor and humidity sensors is kept, also across restarts, and used while a sensor is unknown, for at most 90 minutes (option). The *Decision* sensor lists such sensors in `remembered_sensors`.

## 0.1.2

- Plans as soon as the indoor or price sensor reports after a restart, and when tomorrow's prices arrive, instead of waiting for the next minute or the 15-minute plan.
- The weather forecast is fetched again once the weather entity exists after a restart (it waited 30 minutes).
- Times a week ahead show the date ("tis 22.12. 08:00").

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
