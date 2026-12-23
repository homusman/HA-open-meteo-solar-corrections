"""Bounded, read-only Recorder import; numerical forecast states, not large attributes."""

from datetime import timedelta

from homeassistant.components.recorder.history import get_significant_states
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.helpers import entity_registry as er

from .const import BLOCK, ENERGY, FORECASTS, HISTORY_FORECAST
from .daily import energy_kwh, hourly_daily_energy
from .model import instant


def select_today_source(hass, inputs, today, timezone):
    """Infer Today from the source's original date keys, not list selection order."""
    if inputs.get(HISTORY_FORECAST):
        return inputs[HISTORY_FORECAST]
    for entity_id in inputs[FORECASTS]:
        state = hass.states.get(entity_id)
        if state is None or not state.attributes.get("watts"):
            continue
        try:
            days = {instant(key).astimezone(timezone).date() for key in state.attributes["watts"]}
            if days == {today}:
                return entity_id
        except (ValueError, TypeError):
            continue
    return None


def _history_sync(hass, inputs, source, start, now, tz, forecast_unit):
    stats = statistics_during_period(
        hass, start - timedelta(days=1), now, {inputs[ENERGY]}, "hour", {"energy": "kWh"}, {"sum", "state"}
    )
    ids = [entity for entity in (source, inputs.get(BLOCK)) if entity]
    states = (
        get_significant_states(
            hass, start, now, ids, include_start_time_state=True, significant_changes_only=False, no_attributes=True
        )
        if ids
        else {}
    )
    predictions, guards = [], [] if inputs.get(BLOCK) else None
    for state in states.get(source, []):
        try:
            at = state.last_updated
            if at > start:
                predictions.append((at, energy_kwh(state.state, forecast_unit)))
        except (ValueError, TypeError):
            continue
    if guards is not None:
        guards.extend((state.last_updated, state.state) for state in states.get(inputs[BLOCK], []))
    actuals, baseline = hourly_daily_energy(stats.get(inputs[ENERGY], []), now, tz)
    return predictions, actuals, guards, baseline


def counter_identity(hass, entity_id):
    entry = er.async_get(hass).async_get(entity_id) if entity_id else None
    return entry.id if entry else entity_id
