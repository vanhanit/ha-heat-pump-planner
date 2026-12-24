"""Constants of the Heat Pump Planner."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "heat_pump_planner"

# Entities (config entry data)
CONF_NAME: Final = "name"
CONF_CLIMATE: Final = "climate"
CONF_PLUG: Final = "plug"
CONF_POWER: Final = "power"
CONF_FAN: Final = "fan"
CONF_INDOOR: Final = "indoor"
CONF_STRUCTURE: Final = "structure"
CONF_FAN_POWER: Final = "fan_power_w"
CONF_FAN_LOW: Final = "fan_low_output_percent"
CONF_INDOOR_HUMIDITY: Final = "indoor_humidity"
CONF_OUTDOOR: Final = "outdoor"
CONF_WEATHER: Final = "weather"
CONF_PRICE: Final = "price"
CONF_DOOR: Final = "door"
ENTITY_KEYS: Final = (
    CONF_CLIMATE,
    CONF_PLUG,
    CONF_POWER,
    CONF_FAN,
    CONF_INDOOR,
    CONF_STRUCTURE,
    CONF_INDOOR_HUMIDITY,
    CONF_OUTDOOR,
    CONF_WEATHER,
    CONF_PRICE,
    CONF_DOOR,
)

# Tuning (options)
CONF_NOTIFY: Final = "notify_service"
CONF_MAX_POWER: Final = "max_power_kw"
CONF_MIN_SHARE: Final = "min_output_percent"
CONF_START_LOSS: Final = "start_loss_percent"
CONF_MIN_RUN: Final = "min_run_minutes"
CONF_MIN_OFF: Final = "min_off_minutes"
CONF_AC_MIN_SETPOINT: Final = "ac_min_setpoint"
CONF_AC_OFFSET: Final = "ac_sensor_offset"
CONF_PREHEAT_HOURS: Final = "preheat_hours"
CONF_COP_SCALE: Final = "cop_scale"
CONF_POST_RUN: Final = "post_run_minutes"
CONF_SENSOR_MAX_AGE: Final = "sensor_max_age_minutes"

DEFAULT_OPTIONS: Final[dict[str, float | str]] = {
    CONF_NOTIFY: "",
    CONF_MAX_POWER: 1.8,
    CONF_MIN_SHARE: 30,
    CONF_FAN_POWER: 0.0,
    CONF_FAN_LOW: 100,
    CONF_START_LOSS: 20,
    CONF_MIN_RUN: 120,
    CONF_MIN_OFF: 30,
    CONF_AC_MIN_SETPOINT: 16,
    CONF_AC_OFFSET: 1.0,
    CONF_PREHEAT_HOURS: 4,
    CONF_COP_SCALE: 1.0,
    CONF_POST_RUN: 5,
    CONF_SENSOR_MAX_AGE: 90,
}

# Settings changed with the integration's own entities
SET_TARGET: Final = "target"
SET_COMFORT_TEMP: Final = "comfort_temperature"
SET_MINIMUM: Final = "minimum"
SET_UPPER_MARGIN: Final = "upper_margin"
SET_COMFORT_WEIGHT: Final = "comfort_weight"
SET_MAX_HUMIDITY: Final = "max_humidity"
SET_CONTROL: Final = "control"
SET_COMFORT: Final = "comfort"
SET_HUMIDITY_GUARD: Final = "humidity_guard"
SET_ARRIVAL: Final = "arrival"
SET_NOTIFY_LEVEL: Final = "notify_level"

NOTIFY_ERRORS: Final = "errors"
NOTIFY_START_STOP: Final = "start_stop"
NOTIFY_ALL: Final = "all"
NOTIFY_LEVELS: Final = [NOTIFY_ERRORS, NOTIFY_START_STOP, NOTIFY_ALL]

DEFAULT_SETTINGS: Final[dict[str, object]] = {
    SET_TARGET: 12.0,
    SET_COMFORT_TEMP: 20.0,
    SET_MINIMUM: 8.0,
    SET_UPPER_MARGIN: 2.0,
    SET_COMFORT_WEIGHT: 1.0,
    SET_MAX_HUMIDITY: 75.0,
    SET_CONTROL: False,  # observe only until switched on
    SET_COMFORT: False,
    SET_HUMIDITY_GUARD: True,
    SET_ARRIVAL: None,
    SET_NOTIFY_LEVEL: NOTIFY_ERRORS,
}

STORAGE_VERSION: Final = 1

UPDATE_INTERVAL: Final = timedelta(minutes=1)
PLAN_INTERVAL: Final = timedelta(minutes=15)
WEATHER_INTERVAL: Final = timedelta(minutes=30)
FIT_DAYS: Final = 10
STRUCTURE_FOLLOW_H: Final = 3.0  # how slowly the estimate follows the sensor
STRUCTURE_DOOR_WAIT: Final = timedelta(hours=1)  # after the door was open
FULL_OUTPUT_HOLD: Final = timedelta(minutes=15)  # longer than a defrost
DOOR_OPEN_LONG: Final = timedelta(minutes=5)
SUN_HOLD: Final = timedelta(minutes=30)
COMFORT_TIMEOUT: Final = timedelta(hours=12)
CHANGE_GUARD: Final = timedelta(minutes=5)  # between a start and a stop
FAN_ON_WATTS: Final = 50.0
IDLE_WATTS: Final = 10.0
RUNNING_WATTS: Final = 15.0
POWER_HOLD: Final = timedelta(minutes=5)

# --- A house with a water tank and room thermostats ---------------------------
CONF_KIND: Final = "kind"  # entries from before 0.2 have none: air-to-air
KIND_AIR: Final = "air"
KIND_HOUSE: Final = "house"

CONF_THERMOSTATS: Final = "thermostats"
CONF_ROOMS: Final = "rooms"
CONF_TANK: Final = "tank_temperature"
CONF_TANK_SETPOINT: Final = "tank_setpoint"
CONF_TANK_ACTION: Final = "tank_action"  # takes hours ahead, see esphome/
HOUSE_ENTITY_KEYS: Final = (
    CONF_THERMOSTATS,
    CONF_ROOMS,
    CONF_TANK,
    CONF_OUTDOOR,
    CONF_PRICE,
    CONF_WEATHER,
    CONF_POWER,
    CONF_TANK_SETPOINT,
    CONF_TANK_ACTION,
)

CONF_TANK_LITRES: Final = "tank_litres"
CONF_TAP_KWH: Final = "tap_water_kwh"
CONF_BACKUP: Final = "backup_temperature"
CONF_MAX_HEAT: Final = "max_heat_kw"
CONF_EFFICIENCY: Final = "carnot_percent"
CONF_ROOM_LOW: Final = "room_lowest"
CONF_ROOM_HIGH: Final = "room_highest"
HOUSE_OPTIONS: Final[dict[str, float | str]] = {
    CONF_TANK_LITRES: 250,
    CONF_TAP_KWH: 5,
    CONF_BACKUP: 42,
    CONF_MAX_HEAT: 6,
    CONF_EFFICIENCY: 42,
    CONF_ROOM_LOW: 20,
    CONF_ROOM_HIGH: 24,
    CONF_SENSOR_MAX_AGE: 90,
}

SET_CONTROL_ROOMS: Final = "control_rooms"
SET_CONTROL_TANK: Final = "control_tank"
SET_ROOM_BELOW: Final = "room_below"
SET_ROOM_ABOVE: Final = "room_above"
SET_TANK_MINIMUM: Final = "tank_minimum"
SET_TANK_MAXIMUM: Final = "tank_maximum"
HOUSE_SETTINGS: Final[dict[str, object]] = {
    SET_CONTROL_ROOMS: False,  # observe only until switched on
    SET_CONTROL_TANK: False,
    SET_ROOM_BELOW: 0.5,
    SET_ROOM_ABOVE: 0.5,
    SET_TANK_MINIMUM: 48.0,
    SET_TANK_MAXIMUM: 53.0,
    SET_COMFORT_WEIGHT: 1.0,
}
ROOM_SHIFT_INTERVAL: Final = timedelta(minutes=30)  # between offset changes
PLAN_MAX_AGE: Final = timedelta(hours=1)  # an older plan is not acted on
STRATEGY_HOURS: Final = 48
STRATEGY_INTERVAL: Final = timedelta(minutes=15)
TANK_RESEND: Final = timedelta(minutes=5)
HEAT_SMOOTHING: Final = timedelta(hours=3)  # the tank evens out the charging
