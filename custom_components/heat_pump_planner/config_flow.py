"""Set up a heat pump: which entities, and how it behaves."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import Platform
from homeassistant.core import callback
from homeassistant.helpers import selector
import voluptuous as vol

from .const import (
    CONF_AC_MIN_SETPOINT,
    CONF_AC_OFFSET,
    CONF_BACKUP,
    CONF_CLIMATE,
    CONF_COP_SCALE,
    CONF_DOOR,
    CONF_EFFICIENCY,
    CONF_FAN,
    CONF_FAN_LOW,
    CONF_FAN_POWER,
    CONF_INDOOR,
    CONF_INDOOR_HUMIDITY,
    CONF_KIND,
    CONF_MAX_HEAT,
    CONF_MAX_POWER,
    CONF_MIN_OFF,
    CONF_MIN_RUN,
    CONF_MIN_SHARE,
    CONF_NAME,
    CONF_NOTIFY,
    CONF_OUTDOOR,
    CONF_PLUG,
    CONF_POST_RUN,
    CONF_POWER,
    CONF_PREHEAT_HOURS,
    CONF_PRICE,
    CONF_ROOM_HIGH,
    CONF_ROOM_LOW,
    CONF_ROOMS,
    CONF_SENSOR_MAX_AGE,
    CONF_START_LOSS,
    CONF_STRUCTURE,
    CONF_TANK,
    CONF_TANK_ACTION,
    CONF_TANK_LITRES,
    CONF_TANK_SETPOINT,
    CONF_TAP_KWH,
    CONF_THERMOSTATS,
    CONF_WEATHER,
    DEFAULT_OPTIONS,
    DOMAIN,
    ENTITY_KEYS,
    HOUSE_ENTITY_KEYS,
    HOUSE_OPTIONS,
    KIND_AIR,
    KIND_HOUSE,
)

REQUIRED = (CONF_CLIMATE, CONF_POWER, CONF_INDOOR, CONF_PRICE)
HOUSE_REQUIRED = (
    CONF_THERMOSTATS,
    CONF_ROOMS,
    CONF_TANK,
    CONF_OUTDOOR,
    CONF_PRICE,
)


def _entity(domain: str, device_class: str | None = None) -> selector.EntitySelector:
    config = selector.EntitySelectorConfig(domain=domain)
    if device_class:
        config = selector.EntitySelectorConfig(domain=domain, device_class=device_class)
    return selector.EntitySelector(config)


SELECTORS: dict[str, selector.EntitySelector] = {
    CONF_CLIMATE: _entity(Platform.CLIMATE),
    CONF_POWER: _entity(Platform.SENSOR, "power"),
    CONF_INDOOR: _entity(Platform.SENSOR, "temperature"),
    CONF_STRUCTURE: _entity(Platform.SENSOR, "temperature"),
    CONF_PRICE: _entity(Platform.SENSOR),
    CONF_PLUG: _entity(Platform.SWITCH),
    CONF_FAN: _entity(Platform.SWITCH),
    CONF_INDOOR_HUMIDITY: _entity(Platform.SENSOR, "humidity"),
    CONF_OUTDOOR: _entity(Platform.SENSOR, "temperature"),
    CONF_WEATHER: _entity(Platform.WEATHER),
    CONF_DOOR: _entity(Platform.BINARY_SENSOR),
}


HOUSE_SELECTORS: dict[str, Any] = {
    **SELECTORS,
    CONF_THERMOSTATS: selector.EntitySelector(
        selector.EntitySelectorConfig(domain=Platform.CLIMATE, multiple=True)
    ),
    CONF_ROOMS: selector.EntitySelector(
        selector.EntitySelectorConfig(
            domain=Platform.SENSOR, device_class="temperature", multiple=True
        )
    ),
    CONF_TANK: _entity(Platform.SENSOR, "temperature"),
    CONF_TANK_SETPOINT: _entity(Platform.NUMBER),
    CONF_TANK_ACTION: selector.TextSelector(),
}


def entity_schema(values: dict[str, Any], kind: str) -> dict[vol.Marker, Any]:
    """Fields for the entities of a ``kind``, filled with ``values``."""
    house = kind == KIND_HOUSE
    keys = HOUSE_ENTITY_KEYS if house else ENTITY_KEYS
    required = HOUSE_REQUIRED if house else REQUIRED
    selectors: dict[str, Any] = HOUSE_SELECTORS if house else SELECTORS
    fields: dict[vol.Marker, Any] = {}
    for key in keys:
        default = values.get(key)
        marker: vol.Marker
        if key in required:
            marker = (
                vol.Required(key, default=default) if default else vol.Required(key)
            )
        else:
            marker = vol.Optional(key, description={"suggested_value": default})
        fields[marker] = selectors[key]
    return fields


def _box(
    low: float, high: float, step: float, unit: str | None = None
) -> selector.NumberSelector:
    config = selector.NumberSelectorConfig(
        min=low, max=high, step=step, mode=selector.NumberSelectorMode.BOX
    )
    if unit:
        config["unit_of_measurement"] = unit
    return selector.NumberSelector(config)


OPTION_SELECTORS: dict[str, Any] = {
    CONF_NOTIFY: selector.TextSelector(),
    CONF_MAX_POWER: _box(0.2, 20, 0.1, "kW"),
    CONF_MIN_SHARE: _box(5, 90, 5, "%"),
    CONF_FAN_POWER: _box(0, 500, 1, "W"),
    CONF_FAN_LOW: _box(10, 100, 10, "%"),
    CONF_START_LOSS: _box(0, 100, 5, "%"),
    CONF_MIN_RUN: _box(0, 360, 15, "min"),
    CONF_MIN_OFF: _box(0, 240, 5, "min"),
    CONF_AC_MIN_SETPOINT: _box(5, 25, 0.5, "°C"),
    CONF_AC_OFFSET: _box(-10, 10, 0.1, "°C"),
    CONF_PREHEAT_HOURS: _box(0, 24, 1, "h"),
    CONF_COP_SCALE: _box(0.3, 2, 0.05),
    CONF_POST_RUN: _box(0, 30, 1, "min"),
    CONF_SENSOR_MAX_AGE: _box(0, 720, 15, "min"),
}


HOUSE_OPTION_SELECTORS: dict[str, Any] = {
    CONF_TANK_LITRES: _box(50, 3000, 10, "l"),
    CONF_TAP_KWH: _box(0, 30, 0.5, "kWh"),
    CONF_BACKUP: _box(10, 60, 1, "°C"),
    CONF_MAX_HEAT: _box(1, 40, 0.5, "kW"),
    CONF_EFFICIENCY: _box(20, 70, 1, "%"),
    CONF_ROOM_LOW: _box(5, 25, 0.5, "°C"),
    CONF_ROOM_HIGH: _box(15, 30, 0.5, "°C"),
    CONF_SENSOR_MAX_AGE: _box(0, 720, 15, "min"),
}


def options_schema(values: dict[str, Any], kind: str) -> vol.Schema:
    """Fields for the options of a ``kind``, filled with ``values``."""
    house = kind == KIND_HOUSE
    selectors = HOUSE_OPTION_SELECTORS if house else OPTION_SELECTORS
    defaults = HOUSE_OPTIONS if house else DEFAULT_OPTIONS
    fields: dict[vol.Marker, Any] = {}
    for key, field in selectors.items():
        default = values.get(key, defaults[key])
        fields[vol.Optional(key, default=default)] = field
    return vol.Schema(fields)


class HeatPumpPlannerConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add a heat pump."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the kind of heat pump."""
        return self.async_show_menu(step_id="user", menu_options=[KIND_AIR, KIND_HOUSE])

    async def async_step_house(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the entities of a house with a tank."""
        if user_input is not None:
            await self.async_set_unique_id(f"{KIND_HOUSE}_{user_input[CONF_TANK]}")
            self._abort_if_unique_id_configured()
            name = user_input.pop(CONF_NAME)
            return self.async_create_entry(
                title=name, data={CONF_KIND: KIND_HOUSE, **user_input}
            )
        default = "Husvärme" if self.hass.config.language == "sv" else "House heating"
        schema = vol.Schema(
            {
                vol.Required(CONF_NAME, default=default): str,
                **entity_schema({}, KIND_HOUSE),
            }
        )
        return self.async_show_form(step_id=KIND_HOUSE, data_schema=schema)

    async def async_step_air(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the entities of an air-to-air heat pump."""
        if user_input is not None:
            await self.async_set_unique_id(user_input[CONF_CLIMATE])
            self._abort_if_unique_id_configured()
            name = user_input.pop(CONF_NAME)
            return self.async_create_entry(title=name, data=user_input)
        schema = vol.Schema(
            {
                vol.Required(CONF_NAME, default="Smart värme"): str,
                **entity_schema({}, KIND_AIR),
            }
        )
        return self.async_show_form(step_id=KIND_AIR, data_schema=schema)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the entities."""
        entry = self._get_reconfigure_entry()
        if entry.data.get(CONF_KIND) == KIND_HOUSE:
            return await self.async_step_reconfigure_house()
        if user_input is not None:
            return self.async_update_reload_and_abort(entry, data=user_input)
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema(entity_schema(dict(entry.data), KIND_AIR)),
        )

    async def async_step_reconfigure_house(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the entities of a house."""
        entry = self._get_reconfigure_entry()
        if user_input is not None:
            return self.async_update_reload_and_abort(
                entry, data={CONF_KIND: KIND_HOUSE, **user_input}
            )
        return self.async_show_form(
            step_id="reconfigure_house",
            data_schema=vol.Schema(entity_schema(dict(entry.data), KIND_HOUSE)),
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Tune the behaviour."""
        return HeatPumpPlannerOptionsFlow()


class HeatPumpPlannerOptionsFlow(OptionsFlow):
    """Timings, the heat pump's limits and notifications."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show or save the options."""
        if self.config_entry.data.get(CONF_KIND) == KIND_HOUSE:
            return await self.async_step_house()
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=options_schema(dict(self.config_entry.options), KIND_AIR),
        )

    async def async_step_house(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show or save the options of a house."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id=KIND_HOUSE,
            data_schema=options_schema(dict(self.config_entry.options), KIND_HOUSE),
        )
