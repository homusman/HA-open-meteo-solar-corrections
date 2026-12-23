"""Export tuning and numerical health without input identifiers or forecasts."""

from dataclasses import asdict


async def async_get_config_entry_diagnostics(hass, entry):
    coordinator = entry.runtime_data
    data = coordinator.data
    return {
        "settings": asdict(coordinator.settings),
        "status": data.status if data else "Waiting for forecast",
        "diagnostics": data.diagnostics if data else {},
        "factor": data.factor if data else 1.0,
        "daily_models": data.daily_models if data else {},
    }
