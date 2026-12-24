# Heat Pump Planner

A Home Assistant integration that runs heat pumps in the cheapest hours:
**air-to-air** heat pumps that heat a room, and an **air-to-water** heat pump
that heats a house through a water tank. It plans up to a week ahead from spot prices, a price
forecast, the weather forecast and a heat model of the building that it
learns from your own history.

Add the integration once per heat pump. Each has its own heat model, limits
and switches. The first sections describe a room with an air-to-air heat pump;
[a house with a tank](#a-house-with-a-tank) follows below.

## What it does

Every minute it:

1. **Reads the house**: indoor temperature and humidity, outdoor temperature
   (corrected when sun shines on the sensor), the heat pump's power draw, the
   door, and the electricity prices.
2. **Plans** (every 15 minutes, or at once when something changes): for each
   coming hour it chooses between *off*, *hold* (keep the target), *store*
   (heat above the target to coast through expensive hours later) and
   *floor* (only keep the minimum). It finds the plan with the lowest cost of
   electricity plus a cost for every degree below the target.
3. **Decides** with a few plain rules that have the last word over the plan:
   the minimum temperature, the humidity guard, an open door, comfort mode,
   minimum run time and pause, and sun heating.
4. **Acts**, only when *Control* is on: socket on, heat mode, setpoint; checks
   with the power meter that the heat pump really started (two attempts,
   then turns everything off and notifies you); stops it and cuts its standby
   power when it is not needed.

Turn *Control* off and it only observes: the *Decision* sensor says what it
would do and why, so you can compare before you let it switch anything.

### The heat model

A building stores heat in two places: the air, which warms and cools in
minutes, and the structure (walls, floor, things inside), which takes many
hours. The planner uses a two-node model of these, with four numbers: the
heat capacity of the air and of the structure, the heat loss to the outdoors
and the coupling between air and structure.

Every night at 03:17 (and two minutes after setup the first time) it fits
these numbers to the last 10 days of 5-minute recorder statistics of indoor
and outdoor temperature and the heat pump's power. A fit is used only when it
predicts the measured indoor temperature well (within 1.2 °C RMS), follows
the history better than the old one, and has no value at its limit. The
*Heat loss* sensor shows the model and how well it fits.

The indoor sensor alone says little about how much heat the structure holds.
Pick a sensor in a slow part of the same building (the lower floor, for
example) as *Structure temperature* if you have one: the model is then fitted
to both. Only its temperature is used, and a draught from an open door counts
little.

The heat pump's efficiency (COP) follows a curve over the outdoor
temperature, by default that of a Panasonic HZ9RKE; scale it with the *COP
factor* option for other models. Running at low output is more efficient (how
much is learned with the model), and every start costs energy: both are part
of the plan.

### Prices and the price forecast

Any sensor with the attributes of the Nord Pool custom integration works
(`raw_today`, `raw_tomorrow` with `start`, `end`, `value`). With the price
sensor of [Electricity Cost Tracker](https://github.com/vanhanit/ha-electricity-cost)
the sensor also carries a `forecast` list for Finland, so the plan reaches
days past the published prices. Predicted prices never replace published
ones.

## Installation

1. HACS → Custom repositories → add `https://github.com/vanhanit/ha-heat-pump-planner`
   as an *Integration*, then install **Heat Pump Planner** and restart.
2. Settings → Devices & services → Add integration → **Heat Pump Planner**.
3. Pick the entities:

   | Field | Needed | What |
   |---|---|---|
   | Heat pump | yes | The climate entity. |
   | Power sensor | yes | Power the heat pump draws (W or kW), e.g. from its smart plug. |
   | Indoor temperature | yes | A sensor in the room, out of the heat pump's air stream. |
   | Electricity price | yes | A Nord Pool style price sensor. |
   | Structure temperature | no | A sensor in a slow part of the building; makes the heat model much surer. |
   | Socket | no | Smart plug; turned off when idle to save standby power. |
   | Room fan | no | Turned on while heating. |
   | Indoor humidity | no | For the humidity guard. |
   | Outdoor temperature | no | Needed to learn the heat model. |
   | Weather | no | Forecast of the outdoor temperature. |
   | Door | no | Heating stops when open for 5 minutes. |

4. It starts **observing**. Watch the *Decision* and *Plan* sensors for a day,
   then turn on *Control*.

The entities can be changed later with *Reconfigure*; timings and the heat
pump's limits under *Configure*.

## Entities

Names are translated (Swedish in brackets).

| Entity | |
|---|---|
| Control (Styrning) | On: switches the heat pump. Off: only observes. |
| Comfort mode (Komfortläge) | Heat to the comfort temperature now; turns itself off after 12 h. |
| Humidity protection (Fuktskydd) | Keep the room warm enough that humidity stays under the maximum. |
| Target temperature (Måltemperatur) | The temperature to keep. |
| Comfort temperature (Komforttemperatur) | For comfort mode and before a planned arrival. |
| Minimum temperature (Lägsta temperatur) | Never below this, whatever the price. |
| Upper margin (Övre marginal) | How many degrees above the target heat may be stored. |
| Comfort weight (Komfortvikt) | How much a degree under the target costs in the plan; 0 = only the minimum counts. |
| Max indoor humidity (Max luftfuktighet inne) | For humidity protection. |
| Planned arrival (Planerad ankomst) | Preheats to the comfort temperature before it. |
| Notifications (Notiser) | Errors only, starts and stops, or everything. |
| Learn heat model (Lär om värmemodellen) | Fit the model now. |
| Decision (Beslut) | What it does (or would do) and why. |
| Plan (Plan) | The plan in words; the attributes hold every hour for charts. |
| Heat by plan (Värm enligt plan) | Whether the plan heats this hour. |
| Saved against thermostat (Sparat mot termostat) | What a plain thermostat at the target would have cost (simulated with the learned model) minus the measured cost, since control was turned on. Heat left in the building counts. |
| Planned cost 24 h, Structure temperature, Outdoor temperature, Humidity protection temperature, COP, Heat price now, Heat loss, Sun heating | What the planner sees. |

### Charting the plan

The *Plan* sensor's `plan` attribute is a list of
`[start ms, heating, air °C, structure °C, price c/kWh, mode, predicted, outdoor °C, heat kWh, electricity kWh]`,
ready for ApexCharts card `data_generator`s.

## Options

| Option | Default | |
|---|---|---|
| Notify service | – | e.g. `notify.mobile_app_phone` |
| Highest power | 1.8 kW | Electricity at full output. |
| Lowest output | 30 % | The inverter cannot run below this share of full heat. A lower value learned from the power meter is used instead. |
| Room fan power | 0 W | The fan runs with the heat pump; counts in the plan and the saving. |
| Room fan time at low output | 100 % | Part of each hour the fan runs while there is little heat to spread. |
| Start loss | 20 % | Energy lost per start, as a share of an hour at full power. Used until it is learned. |
| Minimum run time / pause | 120 / 30 min | |
| Lowest setpoint | 16 °C | The heat pump's lowest setpoint in heat mode. |
| Heat pump sensor offset | 1.0 °C | How much warmer its own sensor reads than the room. Used until it is learned. |
| Preheating | 4 h | Before a planned arrival. |
| COP factor | 1.0 | |
| Post-run fan | 5 min | Fan only after a stop, if the heat pump has a fan mode. |
| Longest time to use a last value | 90 min | Battery sensors report seldom and are unknown after a restart until they report; their last value (kept across restarts) is used this long. The *Decision* sensor lists such sensors in `remembered_sensors`. |

## A house with a tank

Choose *A house, through a water tank* when adding the integration. The heat
pump charges a tank; floor heating and tap water take heat from it. Heat can
be moved in time in two places, each with its own switch, both off at first:

- **Control rooms** shifts the room thermostats a little up before dear hours
  and down during them. Your own setpoint in each room is remembered and
  shifted, never replaced. Turn a thermostat and that becomes the new setpoint;
  it is left alone until the plan next changes. The shift is at most *Rooms may
  be cooler / warmer by* (0.5 °C each), and never asks for less than the lowest
  or more than the highest room setpoint (options, 20 and 24 °C).
- **Control tank** (only with a *Tank setpoint* entity or a *Tank strategy action*) charges the tank hotter
  before dear hours, when the price difference beats the COP lost to hotter
  water, and otherwise keeps it at *Tank minimum*. While the heat pump should
  rest it is asked for the minimum, not switched off, so tap water stays warm.

If a sensor, the prices or the plan is missing for an hour, or when a switch is
turned off, the rooms return to your setpoints and the tank to its minimum.

| Field | Needed | What |
|---|---|---|
| Room thermostats | yes | Climate entities; those that are off are left alone. |
| Room temperatures | yes | One sensor per room; the plan uses the mean. |
| Tank temperature | yes | A tank sensor, or the heat pump's supply or return. |
| Outdoor temperature, Electricity price | yes | |
| Weather | no | Forecast of the outdoor temperature. |
| Heat pump power | no | Needed to learn the heat model. |
| Tank strategy action | no | An ESPHome action that takes the hours ahead, so the controller works without Home Assistant. See [esphome/](esphome/README.md). |
| Tank setpoint | no | A number entity. It is written often, so it must not be stored in the controller's permanent memory. |

| Option | Default | |
|---|---|---|
| Tank volume | 250 l | |
| Tap water heat per day | 5 kWh | |
| Immersion heater starts below | 42 °C | The plan counts heat below this at COP 1. |
| Highest heat output | 6 kW | |
| Heat pump efficiency | 42 % | Share of the Carnot COP reached; sets the COP by outdoor and water temperature. |
| Lowest / highest room setpoint | 20 / 24 °C | |

The rooms are planned as one zone, and the tank after the rooms. The *Plan*
sensor's `plan` attribute lists `[start ms, room setpoint, air °C, tank target
(null: rests), tank °C, price c/kWh, predicted, outdoor °C, floor kWh, tap kWh,
electricity kWh]`.

## Development

```bash
pip install -r requirements_test.txt
```

```bash
ruff format --check . && ruff check . && mypy custom_components && pytest
```

The planning logic in `custom_components/heat_pump_planner/domain/` has no
Home Assistant imports and is tested on its own; the tests under `tests/`
also set the integration up in a test Home Assistant.

## License

MIT
