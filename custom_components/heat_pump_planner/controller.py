"""Switch the heat pump: socket, mode, setpoint and fan.

The heat pump's own state cannot be trusted (its Wi-Fi part has its own
power and may show "heat" while the socket is off), so a start counts only
when the socket's power meter shows that it really draws power.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
import logging
from typing import Any, Final

from homeassistant.const import STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import (
    CONF_CLIMATE,
    CONF_FAN,
    CONF_PLUG,
    CONF_POST_RUN,
    CONF_POWER,
    NOTIFY_ALL,
    NOTIFY_ERRORS,
    NOTIFY_START_STOP,
    RUNNING_WATTS,
    SET_NOTIFY_LEVEL,
)
from .domain.messages import text as message
from .history import power_scale
from .memory import MemoryStore

_LOGGER = logging.getLogger(__name__)

PLUG_BOOT_S: Final = 10.0  # the heat pump connects after the socket is on
START_WAIT_S: Final = 60.0  # per attempt, for the power to rise
RETRY_PAUSE_S: Final = 15.0
POLL_S: Final = 1.0
POST_RUN_FAN: Final = "high"
ACTIVE_MODES: Final = frozenset({"heat", "cool", "heat_cool", "dry", "fan_only"})
LEVELS: Final = {NOTIFY_ERRORS: 0, NOTIFY_START_STOP: 1, NOTIFY_ALL: 2}


class Notifier:
    """Send phone notifications at or below the chosen level."""

    def __init__(self, hass: HomeAssistant, service: str) -> None:
        """Use a notify service such as ``notify.mobile_app_phone``."""
        self.hass = hass
        name = service.strip()
        self._service = name.split(".", 1)[1] if name.startswith("notify.") else name

    async def async_send(
        self, level: str, chosen: str, message: str, title: str | None = None
    ) -> None:
        """Send ``message`` if ``level`` is wanted by the ``chosen`` level."""
        if not self._service or LEVELS[level] > LEVELS.get(chosen, 0):
            return
        data: dict[str, Any] = {"message": message}
        if title:
            data["title"] = title
        try:
            await self.hass.services.async_call(
                "notify", self._service, data, blocking=False
            )
        except Exception as err:
            _LOGGER.warning("Could not notify %s: %s", self._service, err)


class HeatPumpController:
    """Commands to the heat pump, its socket and the fan."""

    def __init__(
        self,
        hass: HomeAssistant,
        conf: Mapping[str, Any],
        memory: MemoryStore,
        notifier: Notifier,
        language: str = "en",
    ) -> None:
        """Use the entities of ``conf``."""
        self.hass = hass
        self.language = language
        self.climate: str = conf[CONF_CLIMATE]
        self.plug: str | None = conf.get(CONF_PLUG)
        self.power: str = conf[CONF_POWER]
        self.fan: str | None = conf.get(CONF_FAN)
        self.post_run_minutes = float(conf.get(CONF_POST_RUN) or 0)
        self.memory = memory
        self.notifier = notifier
        self.lock = asyncio.Lock()

    # --- reading -----------------------------------------------------------

    def power_w(self) -> float:
        """Power the heat pump draws now, W (0 if unknown)."""
        state = self.hass.states.get(self.power)
        if state is None:
            return 0.0
        try:
            value = float(state.state)
        except ValueError:
            return 0.0
        return value * power_scale(state.attributes.get("unit_of_measurement")) * 1000

    def _is(self, entity_id: str | None, value: str) -> bool:
        state = self.hass.states.get(entity_id) if entity_id else None
        return state is not None and state.state == value

    @property
    def plug_on(self) -> bool:
        """Whether the socket is on (always, without a socket)."""
        return self.plug is None or self._is(self.plug, STATE_ON)

    @property
    def running(self) -> bool:
        """Whether the heat pump heats: heat mode and the socket on."""
        return self._is(self.climate, "heat") and self.plug_on

    @property
    def stale_heat(self) -> bool:
        """Heat mode shown although the socket is off."""
        return self._is(self.climate, "heat") and not self.plug_on

    @property
    def known(self) -> bool:
        """Whether the heat pump's and the socket's states are known.

        Right after a restart they are unknown for a while; acting then
        would treat a running heat pump as stopped.
        """
        for entity_id in (self.climate, self.plug):
            if entity_id is None:
                continue
            state = self.hass.states.get(entity_id)
            if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                return False
        return True

    def climate_attr(self, name: str) -> Any:
        """Return an attribute of the heat pump."""
        state = self.hass.states.get(self.climate)
        return state.attributes.get(name) if state else None

    # --- commands ----------------------------------------------------------

    async def _call(self, domain: str, service: str, data: dict[str, Any]) -> None:
        await self.hass.services.async_call(domain, service, data, blocking=True)

    async def _climate(self, service: str, **data: Any) -> bool:
        try:
            await self._call("climate", service, {"entity_id": self.climate, **data})
        except Exception as err:
            _LOGGER.warning("%s.%s failed: %s", self.climate, service, err)
            return False
        return True

    async def _switch(self, entity_id: str | None, on: bool) -> None:
        if entity_id is None:
            return
        service = "turn_on" if on else "turn_off"
        await self._call("switch", service, {"entity_id": entity_id})

    async def _wait_for_power(self, seconds: float) -> bool:
        waited = 0.0
        while waited < seconds:
            if self.power_w() > RUNNING_WATTS:
                return True
            await asyncio.sleep(POLL_S)
            waited += POLL_S
        return self.power_w() > RUNNING_WATTS

    def _changed(self) -> None:
        now = dt_util.utcnow()
        self.memory.memory.last_change = now
        self.memory.memory.setpoint_changed = now
        self.memory.save()

    async def async_start(self, setpoint: float, level: str, text: str) -> bool:
        """Start heating at ``setpoint``; two attempts, checked by power."""
        if self.plug is not None and not self.plug_on:
            await self._switch(self.plug, True)
            await asyncio.sleep(PLUG_BOOT_S)
        started = False
        for attempt in range(2):
            if attempt:
                await self._climate("set_hvac_mode", hvac_mode="off")
                await asyncio.sleep(RETRY_PAUSE_S)
            await self._climate(
                "set_temperature", hvac_mode="heat", temperature=setpoint
            )
            if await self._wait_for_power(START_WAIT_S):
                started = True
                break
        self._changed()
        if not started:
            await self._climate("set_hvac_mode", hvac_mode="off")
            await self._switch(self.plug, False)
            await self.notifier.async_send(
                NOTIFY_ERRORS,
                level,
                self._text("notify_start_failed", watts=f"{RUNNING_WATTS:.0f}"),
                self._text("notify_title"),
            )
            return False
        await self.notifier.async_send(
            NOTIFY_START_STOP,
            level,
            text,
            self._text("notify_on", setpoint=f"{setpoint:g}"),
        )
        return True

    async def async_stop(self, level: str, text: str, ran_hours: float) -> None:
        """Stop heating; blow out the leftover heat first if the pump can."""
        modes = self.climate_attr("hvac_modes") or []
        if self.post_run_minutes > 0 and "fan_only" in modes:
            previous = self.climate_attr("fan_mode")
            await self._climate("set_hvac_mode", hvac_mode="fan_only")
            fan_modes = self.climate_attr("fan_modes") or []
            if POST_RUN_FAN in fan_modes:
                await self._climate("set_fan_mode", fan_mode=POST_RUN_FAN)
            await asyncio.sleep(self.post_run_minutes * 60)
            if previous and previous != POST_RUN_FAN:
                await self._climate("set_fan_mode", fan_mode=previous)
        await self._climate("set_hvac_mode", hvac_mode="off")
        await self._switch(self.fan, False)
        self._changed()
        await self.notifier.async_send(
            NOTIFY_START_STOP,
            level,
            text,
            self._text("notify_off", hours=f"{ran_hours:.1f}"),
        )

    async def async_set_setpoint(self, setpoint: float) -> None:
        """Change the setpoint while running."""
        if await self._climate("set_temperature", temperature=setpoint):
            self.memory.memory.setpoint_changed = dt_util.utcnow()
            self.memory.save()

    async def async_clear_stale(self) -> None:
        """Turn off a heat mode left on while the socket is off."""
        await self._climate("set_hvac_mode", hvac_mode="off")

    async def async_fan_on(self) -> None:
        """Turn the room fan on while heating."""
        if self.fan is not None and not self._is(self.fan, STATE_ON):
            await self._switch(self.fan, True)

    async def async_fan_off(self) -> None:
        """Pause the room fan while heating at low output."""
        await self._switch(self.fan, False)

    async def async_idle_cut(self, level: str) -> None:
        """Cut the standby power: socket and fan off while the pump is off."""
        state = self.hass.states.get(self.climate)
        if state is not None and state.state in ACTIVE_MODES:
            return
        if self.plug is None or not self.plug_on:
            return
        await self._switch(self.plug, False)
        await self._switch(self.fan, False)
        await self.notifier.async_send(NOTIFY_ALL, level, self._text("notify_idle_cut"))

    def _text(self, key: str, **values: Any) -> str:
        return message(key, self.language, **values)

    def notify_level(self) -> str:
        """Return the chosen notification level."""
        return str(self.memory.memory.settings.get(SET_NOTIFY_LEVEL, NOTIFY_ERRORS))
