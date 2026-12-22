"""Run a heat pump's charge pump at the temperature difference that costs least."""

import esphome.codegen as cg
import esphome.config_validation as cv
from esphome.const import (
    CONF_ID,
    DEVICE_CLASS_TEMPERATURE_DELTA,
    STATE_CLASS_MEASUREMENT,
    UNIT_CELSIUS,
    UNIT_PERCENT,
)

from esphome.components import number, output, sensor, switch

CODEOWNERS = ["@vanhanit"]
AUTO_LOAD = ["number", "output", "sensor", "switch"]

pump_ns = cg.esphome_ns.namespace("charge_pump")
ChargePump = pump_ns.class_("ChargePump", cg.PollingComponent)

REFERENCES = {
    "enable": switch.Switch,
    "status": sensor.Sensor,
    "command": sensor.Sensor,
    "supply": sensor.Sensor,
    "return": sensor.Sensor,
    "outdoor": sensor.Sensor,
    "slowest": number.Number,
    "max_power": number.Number,
    "max_flow": number.Number,
}
OPTIONAL = {"wire": sensor.Sensor}
OUTPUTS = {"pwm": output.FloatOutput, "relay": output.BinaryOutput}
SENSORS = {
    "command_sensor": sensor.sensor_schema(
        unit_of_measurement=UNIT_PERCENT,
        accuracy_decimals=0,
        state_class=STATE_CLASS_MEASUREMENT,
    ),
    "optimal_sensor": sensor.sensor_schema(
        unit_of_measurement=UNIT_CELSIUS,
        accuracy_decimals=1,
        device_class=DEVICE_CLASS_TEMPERATURE_DELTA,
        state_class=STATE_CLASS_MEASUREMENT,
    ),
}

CONFIG_SCHEMA = cv.All(
    cv.Schema(
        {
            cv.GenerateID(): cv.declare_id(ChargePump),
            **{cv.Required(k): cv.use_id(v) for k, v in REFERENCES.items()},
            **{cv.Optional(k): cv.use_id(v) for k, v in OPTIONAL.items()},
            # Both or none: without the relay nothing gives the wire back.
            **{cv.Inclusive(k, "drive"): cv.use_id(v) for k, v in OUTPUTS.items()},
            cv.Optional("lowest_command", default=30): cv.float_range(min=15, max=100),
            cv.Optional("efficiency", default=0.42): cv.float_range(min=0.2, max=0.7),
            **{cv.Optional(k): v for k, v in SENSORS.items()},
        }
    ).extend(cv.polling_component_schema("10s"))
)


async def to_code(config):
    """Generate the component."""
    var = cg.new_Pvariable(config[CONF_ID])
    await cg.register_component(var, config)
    for key in (*REFERENCES, *OPTIONAL, *OUTPUTS):
        if key in config:
            cg.add(getattr(var, f"set_{key}")(await cg.get_variable(config[key])))
    for key in ("lowest_command", "efficiency"):
        cg.add(getattr(var, f"set_{key}")(config[key]))
    for key in SENSORS:
        if key in config:
            cg.add(getattr(var, f"set_{key}")(await sensor.new_sensor(config[key])))
