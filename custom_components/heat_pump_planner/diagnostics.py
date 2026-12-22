"""Diagnostics: the settings, the learned model and the latest plan."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.core import HomeAssistant

from .coordinator import HeatPumpConfigEntry
from .house import HouseCoordinator


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: HeatPumpConfigEntry
) -> dict[str, Any]:
    """Return what is needed to understand a decision."""
    coordinator = entry.runtime_data
    if isinstance(coordinator, HouseCoordinator):
        return {
            "entities": dict(entry.data),
            "options": dict(entry.options),
            "memory": coordinator.store.memory.to_dict(),
            "text": coordinator.data.plan_text,
            "plan": [asdict(s) for s in coordinator.data.plan.steps]
            if coordinator.data.plan
            else None,
        }
    snapshot = coordinator.data
    plan = snapshot.plan if snapshot else None
    return {
        "entities": dict(entry.data),
        "options": dict(entry.options),
        "memory": coordinator.store.memory.to_dict(),
        "decision": (
            {
                "action": snapshot.decision.action,
                "reason": snapshot.decision.reason,
                "text": snapshot.decision_text,
                "setpoint": snapshot.setpoint,
                "band": asdict(snapshot.band),
                "observing": snapshot.observing,
            }
            if snapshot
            else None
        ),
        "plan": (
            [
                {
                    "start": step.start.isoformat(),
                    "mode": step.mode,
                    "heat_kwh": round(step.heat_kwh, 3),
                    "electricity_kwh": round(step.electricity_kwh, 3),
                    "cost": round(step.cost, 4),
                    "air": round(step.air, 2),
                    "mass": round(step.mass, 2),
                    "price": step.price,
                    "outdoor": step.outdoor,
                    "forecast": step.forecast,
                }
                for step in plan.steps
            ]
            if plan
            else None
        ),
    }
