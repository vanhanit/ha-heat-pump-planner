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
  It is never stopped in a defrost. A supply of 63 °C stops it at once.
- The supply setpoint is the tank target plus `supply_above`.

With `enable` off it calculates and shows everything but writes nothing.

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
  maximum: tank_max
  setpoint_scale: 10                  # 48.0 °C is written as 480
```

In the planner, set *Tank strategy action* to
`esphome.<device>_set_strategy` and leave *Tank setpoint* empty.

## Not confirmed on a real EcoLogic S yet

- **The scale of register 1001.** CTC's list gives none. Other temperatures use
  0.1 °C, hence `setpoint_scale: 10`.
- What the *confirmed* sensor can tell: that the EcoLogic answered the writes,
  not that it follows them. Check the heat pump's status as well.

Switch over in daylight, with somebody at the heat pump:

1. Run some days with `enable` off and compare with what the heat pump does.
2. Turn `enable` on and wait for *confirmed*.
3. Turn on BMS control in the EcoLogic. Check the setpoint it shows.
4. Shut Home Assistant down for 20 minutes and see that the heat pump goes on.

To go back, turn BMS control off in the EcoLogic **first**, then `enable`.
