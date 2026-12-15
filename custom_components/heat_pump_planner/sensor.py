"""Sensors: decision, plan, model and prices."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import HeatPumpConfigEntry, PlannerCoordinator, Snapshot
from .entity import PlannerEntity

PARALLEL_UPDATES = 0


def _plan_attrs(c: PlannerCoordinator, d: Snapshot) -> dict[str, Any]:
    plan = d.plan
    if plan is None:
        return {}
    return {
        "heat_now": plan.heat_now,
        "mode_now": plan.mode_now.name.lower() if plan.mode_now is not None else None,
        "next_start": plan.next_start.isoformat() if plan.next_start else None,
        "next_stop": plan.next_stop.isoformat() if plan.next_stop else None,
        "run_peak": None if plan.run_peak is None else round(plan.run_peak, 1),
        "heating_hours": plan.heating_hours,
        "hours": len(plan.steps),
        "forecast_hours": sum(1 for s in plan.steps if s.forecast),
        "lowest": round(min((s.air for s in plan.steps), default=0.0), 1),
        "highest": round(max((s.air for s in plan.steps), default=0.0), 1),
        "cost_24h": round(plan.cost_within(24), 3),
        "infeasible": plan.infeasible,
        "limits": [plan.limits.minimum, plan.limits.target, plan.limits.upper],
        "planned_at": d.plan_at.isoformat() if d.plan_at else None,
        # [start ms, on, air °C, structure °C, price c/kWh, mode, predicted price,
        #  outdoor °C, heat kWh, electricity kWh]
        "plan": [
            [
                int(s.start.timestamp() * 1000),
                s.on,
                round(s.air, 1),
                round(s.mass, 1),
                round(s.price * 100, 2),
                s.mode.name.lower(),
                s.forecast,
                round(s.outdoor, 1),
                round(s.heat_kwh, 2),
                round(s.electricity_kwh, 2),
            ]
            for s in plan.steps
        ],
    }


def _model_attrs(c: PlannerCoordinator, d: Snapshot) -> dict[str, Any]:
    memory = c.store.memory
    p = memory.params
    return {
        "air_capacity_kwh_per_c": round(p.air_capacity, 3),
        "structure_capacity_kwh_per_c": round(p.mass_capacity, 3),
        "coupling_w_per_c": round(p.coupling * 1000, 1),
        "fit_error_c": memory.fit.rmse,
        "fit_hours": memory.fit.hours,
        "fit_accepted": memory.fit.accepted,
        "fitted_at": memory.fit.at.isoformat() if memory.fit.at else None,
        "fit_message": memory.fit.message,
    }


def _decision_attrs(c: PlannerCoordinator, d: Snapshot) -> dict[str, Any]:
    return {
        "action": d.decision.action.value,
        "reason": d.decision.reason.value,
        "setpoint": d.setpoint,
        "lower_limit": round(d.band.lower, 1),
        "target": d.band.target,
        "upper_limit": round(d.band.upper, 1),
        "observing": d.observing,
        "running": d.running,
        "remembered_sensors": list(d.remembered),
    }


@dataclass(frozen=True, kw_only=True)
class PlannerSensorDescription(SensorEntityDescription):
    """How to read a sensor from the snapshot."""

    value: Callable[[PlannerCoordinator, Snapshot], Any]
    attrs: Callable[[PlannerCoordinator, Snapshot], dict[str, Any]] | None = None


SENSORS: tuple[PlannerSensorDescription, ...] = (
    PlannerSensorDescription(
        key="decision",
        value=lambda c, d: d.decision_text,
        attrs=_decision_attrs,
    ),
    PlannerSensorDescription(
        key="plan",
        value=lambda c, d: d.plan_text[:255] or None,
        attrs=_plan_attrs,
    ),
    PlannerSensorDescription(
        key="planned_cost",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="EUR",
        suggested_display_precision=2,
        value=lambda c, d: None if d.plan is None else round(d.plan.cost_within(24), 3),
    ),
    PlannerSensorDescription(
        key="structure_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
        value=lambda c, d: d.mass,
    ),
    PlannerSensorDescription(
        key="outdoor_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
        value=lambda c, d: d.outdoor,
    ),
    PlannerSensorDescription(
        key="humidity_floor",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
        entity_registry_enabled_default=True,
        value=lambda c, d: d.humidity_floor,
    ),
    PlannerSensorDescription(
        key="cop",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value=lambda c, d: d.cop,
    ),
    PlannerSensorDescription(
        key="heat_price",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="c/kWh",
        suggested_display_precision=2,
        value=lambda c, d: (
            None if d.heat_price is None else round(d.heat_price * 100, 3)
        ),
    ),
    PlannerSensorDescription(
        key="heat_loss",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="W/°C",
        suggested_display_precision=1,
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda c, d: round(c.store.memory.params.loss * 1000, 1),
        attrs=_model_attrs,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HeatPumpConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors."""
    coordinator = entry.runtime_data
    async_add_entities(PlannerSensor(coordinator, d) for d in SENSORS)


class PlannerSensor(PlannerEntity, SensorEntity):
    """A value of the planner."""

    entity_description: PlannerSensorDescription
    _unrecorded_attributes = frozenset({"plan"})

    def __init__(
        self, coordinator: PlannerCoordinator, description: PlannerSensorDescription
    ) -> None:
        """Create from a description."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        """Read the value."""
        return self.entity_description.value(self.coordinator, self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Details, if any."""
        if self.entity_description.attrs is None:
            return None
        return self.entity_description.attrs(self.coordinator, self.coordinator.data)
