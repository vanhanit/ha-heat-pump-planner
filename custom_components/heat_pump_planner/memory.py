"""What the planner remembers across restarts: settings, model and timings."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DEFAULT_SETTINGS, DOMAIN, STORAGE_VERSION
from .domain.baseline import Baseline
from .domain.fit import DEFAULT_BONUS, at_bound
from .domain.thermal import DEFAULT_PARAMS, ThermalParams
from .domain.thermostat import Thermostat

SAVE_DELAY = 5


def _time(value: Any) -> datetime | None:
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    return None


def _float(value: Any) -> float | None:
    return float(value) if isinstance(value, int | float) else None


def _readings(value: Any) -> dict[str, tuple[float, datetime]]:
    result: dict[str, tuple[float, datetime]] = {}
    if not isinstance(value, dict):
        return result
    for entity, item in value.items():
        if not isinstance(item, list) or len(item) != 2:
            continue
        number, at = item[0], _time(item[1])
        if isinstance(number, int | float) and at is not None:
            result[str(entity)] = (float(number), at)
    return result


def _thermostats(value: Any) -> dict[str, Thermostat]:
    result: dict[str, Thermostat] = {}
    for entity, item in (value if isinstance(value, dict) else {}).items():
        try:
            result[str(entity)] = Thermostat(**item)
        except TypeError:
            continue
    return result


def _baseline(value: Any) -> Baseline:
    if not isinstance(value, dict):
        return Baseline()
    try:
        return Baseline(
            **{
                **value,
                "at": _time(value.get("at")),
                "since": _time(value.get("since")),
            }
        )
    except TypeError:
        return Baseline()


@dataclass(slots=True)
class FitInfo:
    """When and how well the model was last learned."""

    at: datetime | None = None
    rmse: float | None = None
    hours: float = 0.0
    accepted: bool = False
    message: str = ""


@dataclass(slots=True)
class Memory:
    """Everything kept between restarts."""

    settings: dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_SETTINGS))
    params: ThermalParams = DEFAULT_PARAMS
    part_load_bonus: float = DEFAULT_BONUS  # learned with the model
    lowest_power_kw: float | None = None  # learned; None: use the option
    start_loss: float | None = None  # learned with the model; None: the option
    ac_offset: float | None = None  # learned; None: use the option
    fit: FitInfo = field(default_factory=FitInfo)
    baseline: Baseline = field(default_factory=Baseline)
    mass: float | None = None  # estimated structure temperature
    mass_at: datetime | None = None
    last_change: datetime | None = None  # last start or stop
    setpoint_changed: datetime | None = None
    comfort_since: datetime | None = None
    # last good value of each sensor and when it was reported
    readings: dict[str, tuple[float, datetime]] = field(default_factory=dict)
    # thermostats the planner has shifted, to give them back to the user
    thermostats: dict[str, Thermostat] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-safe dict."""
        settings = dict(self.settings)
        if isinstance(settings.get("arrival"), datetime):
            settings["arrival"] = settings["arrival"].isoformat()
        fit = asdict(self.fit)
        fit["at"] = self.fit.at.isoformat() if self.fit.at else None
        baseline = asdict(self.baseline)
        for key in ("at", "since"):
            baseline[key] = baseline[key].isoformat() if baseline[key] else None
        return {
            "settings": settings,
            "params": asdict(self.params),
            "part_load_bonus": self.part_load_bonus,
            "lowest_power_kw": self.lowest_power_kw,
            "start_loss": self.start_loss,
            "ac_offset": self.ac_offset,
            "fit": fit,
            "baseline": baseline,
            "mass": self.mass,
            "mass_at": self.mass_at.isoformat() if self.mass_at else None,
            "last_change": self.last_change.isoformat() if self.last_change else None,
            "setpoint_changed": self.setpoint_changed.isoformat()
            if self.setpoint_changed
            else None,
            "comfort_since": self.comfort_since.isoformat()
            if self.comfort_since
            else None,
            "readings": {
                entity: [value, at.isoformat()]
                for entity, (value, at) in self.readings.items()
            },
            "thermostats": {e: asdict(t) for e, t in self.thermostats.items()},
        }

    @classmethod
    def from_dict(
        cls,
        data: dict[str, Any],
        defaults: Mapping[str, Any] = DEFAULT_SETTINGS,
        default_params: ThermalParams = DEFAULT_PARAMS,
    ) -> Memory:
        """Read a stored dict; unknown or broken values fall back to defaults."""
        settings = dict(defaults)
        settings.update(data.get("settings") or {})
        settings["arrival"] = _time(settings.get("arrival"))
        try:
            params = ThermalParams(**data["params"])
        except (KeyError, TypeError, ValueError):
            params = default_params
        if at_bound(params):  # learned before such models were refused
            params = default_params
        fit_data = dict(data.get("fit") or {})
        fit = FitInfo(
            at=_time(fit_data.get("at")),
            rmse=fit_data.get("rmse"),
            hours=float(fit_data.get("hours") or 0.0),
            accepted=bool(fit_data.get("accepted")),
            message=str(fit_data.get("message") or ""),
        )
        bonus, lowest = data.get("part_load_bonus"), data.get("lowest_power_kw")
        return cls(
            settings=settings,
            params=params,
            part_load_bonus=float(bonus)
            if isinstance(bonus, int | float)
            else DEFAULT_BONUS,
            lowest_power_kw=_float(lowest),
            start_loss=_float(data.get("start_loss")),
            ac_offset=_float(data.get("ac_offset")),
            fit=fit,
            baseline=_baseline(data.get("baseline")),
            mass=_float(data.get("mass")),
            mass_at=_time(data.get("mass_at")),
            last_change=_time(data.get("last_change")),
            setpoint_changed=_time(data.get("setpoint_changed")),
            comfort_since=_time(data.get("comfort_since")),
            readings=_readings(data.get("readings")),
            thermostats=_thermostats(data.get("thermostats")),
        )


class MemoryStore:
    """Load and save the memory of one config entry."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        defaults: Mapping[str, Any] = DEFAULT_SETTINGS,
        params: ThermalParams = DEFAULT_PARAMS,
    ) -> None:
        """Use a store file per entry."""
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}", atomic_writes=True
        )
        self._defaults, self._params = defaults, params
        self.memory = Memory(settings=dict(defaults), params=params)

    async def async_load(self) -> Memory:
        """Read the stored memory."""
        data = await self._store.async_load()
        self.memory = Memory.from_dict(data or {}, self._defaults, self._params)
        return self.memory

    def save(self) -> None:
        """Save soon (several changes become one write)."""
        self._store.async_delay_save(self.memory.to_dict, SAVE_DELAY)

    async def async_save_now(self) -> None:
        """Save at once (unload)."""
        await self._store.async_save(self.memory.to_dict())

    async def async_remove(self) -> None:
        """Delete the file."""
        await self._store.async_remove()
