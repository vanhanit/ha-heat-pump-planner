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
DOOR_OPEN_LONG: Final = timedelta(minutes=5)
SUN_HOLD: Final = timedelta(minutes=30)
COMFORT_TIMEOUT: Final = timedelta(hours=12)
CHANGE_GUARD: Final = timedelta(minutes=5)  # between a start and a stop
FAN_ON_WATTS: Final = 50.0
IDLE_WATTS: Final = 10.0
RUNNING_WATTS: Final = 15.0
POWER_HOLD: Final = timedelta(minutes=5)
