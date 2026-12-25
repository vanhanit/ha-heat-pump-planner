# tank_controller: charge a tank with a CTC EcoLogic S, also when alone

An ESPHome component for an ESP32 on the EcoLogic S Modbus port. Under BMS
control the EcoLogic S leaves the decisions to registers 1000 (start) and 1001
(supply setpoint), which reset after 5 minutes without a write; the heat pump
then stops with an alarm. So the decisions are made on the ESP, every minute,
and Home Assistant only sends advice.

## What it does without help

| Missing | What happens |
|---|---|
| Home Assistant or WiFi | The stored strategy (up to 72 h) is followed to its end, then the local rules. |
| Power, briefly | Settings, switch and strategy are in flash. It carries on with what the heat pump was doing. |
| The time (no network after a restart) | Local rules. |
| Tank sensor for 10 min | The fallback sensor, else the heat pump runs at the lowest setpoint. |
| Outdoor sensor | Assumes it is cold. |

If the ESP itself or its Modbus cable fails, the registers stop and the heat
pump alarms. Nothing on the ESP can prevent that; keep a second heat source on.

## The rules

- The **lowest tank temperature** follows the outdoor temperature in a straight
  line between *minimum mild* (+6 °C) and *minimum cold* (-18 °C). It always
  applies: no strategy can go below it.
- A **strategy** gives a target per hour, limited to *maximum*. `0` means rest:
  only the lowest temperature is kept.
- Charging starts `start_below` under the target (1 °C under when a strategy
  raises it) and stops `stop_above` over it. At least 15 min on and 10 min off.
  When the heat pump itself stops and the tank is above the start temperature, the charge is over.
  It is never stopped in a defrost. A supply of 63 °C stops it at once.
- The supply setpoint is the tank target plus `supply_above`.
- `id(tank_ctrl).speed_limit(mild, full)` gives a speed for register 1002: `mild` from 0 °C
  up, and 2.5 RPS more per degree below. When a charge leaves the tank in its lower half
  for 40 minutes and it warms less than 1 °C in 20 minutes, the limit rises by 5 RPS, and
  again every 20 minutes, up to `full`. When it warms more than 2 °C in 20 minutes the limit
  goes down 5 RPS again, but not below where it began. A defrost starts the count over. Call it from the YAML that writes 1002.
  While the compressor stands still, defrosts, and for the first 5 minutes of heating after
  that, the limit is at least 50 RPS, also when `full` is lower: the heat pump does not start
  with 30 or 35, and gives no alarm.
  On the real one 24 to 45 RPS gave a COP of 2.7 to 2.8, and 60 to 70 RPS 2.3.

With `enable` off it calculates and shows everything but writes nothing. With it on,
every write is logged, and `link_sensor` tells how it goes: `off`, `waiting`,
`answered` or `no_answer`.

## Required around it

- `reboot_timeout: 0s` under both `wifi:` and `api:`. The defaults restart the
  ESP every 15 minutes when Home Assistant or WiFi is away.
- An `enable` switch with `restore_mode: RESTORE_DEFAULT_OFF`, not `ALWAYS_OFF`.
- An `sntp` time, so the clock does not depend on Home Assistant.

```yaml
api:
  reboot_timeout: 0s
  actions:
    - action: set_strategy
      variables: {start: int, step_minutes: int, targets: "float[]"}
      then:
        - lambda: 'id(tank_ctrl).set_strategy(start, step_minutes, targets);'

tank_controller:
  id: tank_ctrl
  time_id: net_time
  enable: bms_control
  tank: tank_temperature
  tank_fallback: return_temperature   # optional
  supply: supply_temperature
  outdoor: outdoor_temperature
  status: heat_pump_status            # register 62017
  minimum_mild: tank_min_mild         # numbers
  minimum_cold: tank_min_cold
  adjust: tank_adjust                 # optional: moves both, for one slider in Home Assistant
  maximum: tank_max
  setpoint_scale: 10                  # 48.0 °C is written as 480
```

In the planner, set *Tank strategy action* to
`esphome.<device>_set_strategy` and leave *Tank setpoint* empty.

## Seen on a real EcoLogic S

- **1001 is the supply temperature in 0.1 °C** ("Börvärde framledning" in the Swedish
  manual), not a pump speed. 530 shows as 53.0 °C.
- **Write 1002 too**, or the EcoLogic shows the warning E200 for as long as BMS control
  is on. This component doesn't write it. The scale is **0.1 RPS**: 1200 is 120 RPS,
  and 120 slows the compressor to its lowest speed.
- With BMS control off in the EcoLogic, a written start is answered but ignored.
- A written stop also **stops the charge pump, and with it the frost protection** (CTC:
  the pump runs all the time below +2 °C outdoors). So when the compressor stands still
  the component writes a start again, with a setpoint of 30 °C.
- A written stop is obeyed: the compressor stood still within 35 seconds.
- What the *confirmed* sensor can tell: that the EcoLogic answered the writes,
  not that it follows them. Check the heat pump's status as well.

Switch over in daylight, with somebody at the heat pump:

1. Run some days with `enable` off and compare with what the heat pump does.
2. Turn `enable` on and wait for *confirmed*.
3. Turn on BMS control in the EcoLogic. Check the setpoint it shows.
4. Shut Home Assistant down for 20 minutes and see that the heat pump goes on.

To go back, turn BMS control off in the EcoLogic **first**, then `enable`.

# charge_pump: the charge pump at the best temperature difference

The EcoLogic S runs the charge pump at 25 % while waiting, 100 % in a defrost
and otherwise at one fixed speed (38 % here). That speed suits the compressor's
lowest output, but not the half hour after a defrost, when the compressor runs three
times as fast and the temperature difference reaches 12 °C.

`charge_pump` calculates the difference that costs the least electricity,
compressor and pump together, and the pump speed that gives it. It uses only
values on the ESP. No Modbus register can set the pump speed (62107 is
read-only), so to act on it the ESP must drive the pump's iPWM wire.

- **Heating:** adjusts every 30 s, faster up than down, never under
  `lowest_command`. After a defrost it starts at 100 % and comes down.
- **Defrost, waiting, alarm, lost Modbus:** the relay lets go and the heat
  pump's own signal reaches the pump. The defrost's 100 % does not depend on the ESP.
- **Signs of a defrost**, any one is enough: the status, the command on Modbus,
  the command on the wire (`wire`), or a supply colder than the return. The last
  one gives 100 % even if all the others are wrong.

Without `pwm` and `relay` it only shows what it would do.

`curve` describes the pump with measured points, at least two. Read the flow from
the pump's iPWM output and the power from a meter at each command the heat pump uses:

```yaml
charge_pump:
  id: pump_ctrl
  curve:   # Wilo Para 25/8-75 on an EcoLogic S
    - {command: 25, flow: 1.3, power: 3}
    - {command: 38, flow: 8.2, power: 6}
    - {command: 100, flow: 35, power: 71}
```

Don't calculate them from the pump's data sheet. The EcoLogic's signal has slow edges,
so the pump sees another duty than the one asked for. A clean signal from the ESP gives
another curve: measure again before it drives the pump. In lambdas, `id(pump_ctrl).pump()`
has `flow(command)` and `power(flow)`.

## Wiring, when it should drive the pump

Switch off the power first. Between the EcoLogic and the Wilo Para:

- A **changeover relay** on the PWM input wire (brown), made for small signals
  (a few mA): the contacts of a common 10 A relay card need more current than
  this to stay reliable. It must be off while the ESP starts. At rest it connects the
  EcoLogic's wire to the pump, so a dead or restarting ESP changes nothing.
- A **transistor stage** for the ESP's signal: the pump wants 4 to 24 V, the ESP
  gives 3.3 V. Wilo recommends 24 V, a 2.2 kohm pull-up and 100 ohm in series.
  The transistor inverts, so set `inverted: true` on the PWM output.
- An **optocoupler** from the EcoLogic's wire, before the relay, to an ESP input,
  so the ESP sees what the EcoLogic asks for also while it drives the pump.
  Measure the voltage first; it can be 24 V and the ESP takes 3.3 V.
- **Common** (blue or grey) joined to the ESP's ground. Cable at most 3 m.

On iPWM1 a constantly low wire is full speed and a constantly high one stops the
pump. Pull the transistor's base up, so that a silent ESP means full speed.

```yaml
output:
  - {platform: ledc, id: pump_pwm, pin: {number: GPIO5, inverted: true}, frequency: 1000Hz}
  - {platform: gpio, id: pump_relay, pin: GPIO6}
sensor:
  - platform: duty_cycle
    id: ecologic_pump
    name: "EcoLogic pump command"
    pin: GPIO7
    update_interval: 1s
    filters:
      - lambda: "return 100.0f - x;"   # leave out if the optocoupler inverts
charge_pump:
  # ...
  wire: ecologic_pump
  pwm: pump_pwm
  relay: pump_relay
```
