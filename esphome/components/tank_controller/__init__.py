"""Charge a tank with a CTC EcoLogic S under BMS control, also when alone."""

import esphome.codegen as cg
import esphome.config_validation as cv
from esphome.const import (
    CONF_ID,
    CONF_TIME_ID,
    DEVICE_CLASS_RUNNING,
    DEVICE_CLASS_TEMPERATURE,
    ENTITY_CATEGORY_DIAGNOSTIC,
    STATE_CLASS_MEASUREMENT,
    UNIT_CELSIUS,
    UNIT_HOUR,
)

from esphome.components import (
    binary_sensor,
    modbus_controller,
    number,
    sensor,
    switch,
    text_sensor,
    time,
)

CODEOWNERS = ["@vanhanit"]
DEPENDENCIES = ["modbus_controller", "time"]
AUTO_LOAD = ["binary_sensor", "number", "sensor", "switch", "text_sensor"]

tank_ns = cg.esphome_ns.namespace("tank_controller")
TankController = tank_ns.class_("TankController", cg.PollingComponent)

# name in YAML: class of the referenced component
REFERENCES = {
    "enable": switch.Switch,
    "tank": sensor.Sensor,
    "supply": sensor.Sensor,
    "outdoor": sensor.Sensor,
    "status": sensor.Sensor,
    "minimum_mild": number.Number,
    "minimum_cold": number.Number,
    "maximum": number.Number,
}
# name in YAML: default, lowest, highest
TUNING = {
    "start_below": (4.0, 1.0, 10.0),
    "stop_above": (1.0, 0.0, 5.0),
    "supply_above": (4.0, 0.0, 10.0),
    "setpoint_scale": (10.0, 1.0, 100.0),
}
TEMPERATURE = {
    "unit_of_measurement": UNIT_CELSIUS,
    "device_class": DEVICE_CLASS_TEMPERATURE,
    "state_class": STATE_CLASS_MEASUREMENT,
    "accuracy_decimals": 1,
}
SENSORS = {
    "target_sensor": sensor.sensor_schema(**TEMPERATURE),
    "setpoint_sensor": sensor.sensor_schema(**TEMPERATURE),
    "strategy_hours_sensor": sensor.sensor_schema(
        unit_of_measurement=UNIT_HOUR,
        accuracy_decimals=0,
        entity_category=ENTITY_CATEGORY_DIAGNOSTIC,
    ),
}
BINARY_SENSORS = {
    "run_sensor": binary_sensor.binary_sensor_schema(device_class=DEVICE_CLASS_RUNNING),
    "confirmed_sensor": binary_sensor.binary_sensor_schema(
        entity_category=ENTITY_CATEGORY_DIAGNOSTIC
    ),
}

TEXT_SENSORS = ("reason_sensor", "link_sensor")

CONFIG_SCHEMA = cv.Schema(
    {
        cv.GenerateID(): cv.declare_id(TankController),
        cv.GenerateID(modbus_controller.CONF_MODBUS_CONTROLLER_ID): cv.use_id(
            modbus_controller.ModbusController
        ),
        cv.GenerateID(CONF_TIME_ID): cv.use_id(time.RealTimeClock),
        cv.Optional("tank_fallback"): cv.use_id(sensor.Sensor),
        cv.Optional("adjust"): cv.use_id(number.Number),
        **{cv.Optional(k): text_sensor.text_sensor_schema() for k in TEXT_SENSORS},
        **{cv.Required(k): cv.use_id(v) for k, v in REFERENCES.items()},
        **{
            cv.Optional(k, default=d): cv.float_range(min=low, max=high)
            for k, (d, low, high) in TUNING.items()
        },
        **{cv.Optional(k): v for k, v in (SENSORS | BINARY_SENSORS).items()},
    }
).extend(cv.polling_component_schema("60s"))


def _validate_interval(config):
    if config["update_interval"].total_milliseconds > 120000:
        raise cv.Invalid("update_interval must be at most 2 min: registers reset at 5")
    return config


FINAL_VALIDATE_SCHEMA = _validate_interval


async def to_code(config):
    """Generate the component."""
    var = cg.new_Pvariable(config[CONF_ID])
    await cg.register_component(var, config)
    modbus = await cg.get_variable(config[modbus_controller.CONF_MODBUS_CONTROLLER_ID])
    cg.add(var.set_modbus(modbus))
    cg.add(var.set_time(await cg.get_variable(config[CONF_TIME_ID])))
    for key in (*REFERENCES, "tank_fallback", "adjust"):
        if key in config:
            cg.add(getattr(var, f"set_{key}")(await cg.get_variable(config[key])))
    for key in TUNING:
        cg.add(getattr(var, f"set_{key}")(config[key]))
    for key in SENSORS:
        if key in config:
            cg.add(getattr(var, f"set_{key}")(await sensor.new_sensor(config[key])))
    for key in BINARY_SENSORS:
        if key in config:
            entity = await binary_sensor.new_binary_sensor(config[key])
            cg.add(getattr(var, f"set_{key}")(entity))
    for key in TEXT_SENSORS:
        if key in config:
            entity = await text_sensor.new_text_sensor(config[key])
            cg.add(getattr(var, f"set_{key}")(entity))
