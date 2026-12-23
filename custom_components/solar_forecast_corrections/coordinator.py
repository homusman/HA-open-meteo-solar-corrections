"""Read selected HA entities and maintain one bounded learner per solar unit."""

import json
import logging
from dataclasses import asdict, dataclass
from datetime import timedelta

from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .const import ACTUAL, BLOCK, DOMAIN, FORECASTS
from .model import (
    Learner,
    Settings,
    corrected_forecast,
    merge_forecasts,
    parse_forecast,
    power_kw,
    validate_coverage,
    value_at,
)

_LOGGER = logging.getLogger(__name__)


def resolve_inputs(hass, entry):
    config = {**entry.data, **entry.options}
    registry = er.async_get(hass)
    identities = config.get("registry_ids", {})

    def resolve(entity_id):
        item = registry.async_get(identities.get(entity_id, ""))
        return item.entity_id if item else entity_id

    return {
        FORECASTS: [resolve(entity_id) for entity_id in config[FORECASTS]],
        ACTUAL: resolve(config[ACTUAL]),
        BLOCK: resolve(config[BLOCK]) if config.get(BLOCK) else None,
    }


@dataclass(frozen=True)
class Result:
    raw: tuple = ()
    corrected: tuple = ()
    status: str = "Waiting for forecast"
    factor: float = 1.0
    diagnostics: dict | None = None


class SolarCoordinator(DataUpdateCoordinator[Result]):
    def __init__(self, hass, entry):
        super().__init__(hass, _LOGGER, config_entry=entry, name=entry.title, update_interval=timedelta(minutes=1))
        self.entry = entry
        self.settings = Settings.from_options(entry.options)
        self.learner = Learner()
        self._store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
        self._unsubscribe = None
        self._watched = ()
        config = {**entry.data, **entry.options}
        # Bind saved evidence to both the sources and the tuning. Manual enable
        # switches do not change the identity; evidence still expires normally.
        identity = {key: value for key, value in config.items() if key not in ("name", "enabled", "learning_enabled")}
        tuning = {
            key: value for key, value in asdict(self.settings).items() if key not in ("enabled", "learning_enabled")
        }
        self._identity = json.dumps([identity, tuning], sort_keys=True)

    async def async_load(self):
        saved = await self._store.async_load()
        if isinstance(saved, dict) and saved.get("identity") == self._identity:
            self.learner.restore(saved.get("learner", {}), dt_util.utcnow(), self.settings)

    def _saved(self):
        return {"identity": self._identity, "learner": self.learner.dump()}

    @callback
    def async_subscribe(self):
        inputs = resolve_inputs(self.hass, self.entry)
        watched = tuple(sorted({*inputs[FORECASTS], inputs[ACTUAL], *([inputs[BLOCK]] if inputs[BLOCK] else [])}))
        if watched == self._watched:
            return
        if self._unsubscribe:
            self._unsubscribe()
        self._watched = watched
        self._unsubscribe = async_track_state_change_event(self.hass, watched, self._changed)

    async def _changed(self, event):
        inputs = resolve_inputs(self.hass, self.entry)
        entity_id = event.data.get("entity_id")
        state = event.data.get("new_state")
        if entity_id == inputs[BLOCK] or (
            entity_id == inputs[ACTUAL] and (state is None or state.state in ("unknown", "unavailable"))
        ):
            # Break evidence immediately, even if a short inhibit pulse ends
            # before the coordinator's debounced refresh observes its ON state.
            self.learner.previous = None
        await self.async_request_refresh()

    async def async_stop(self):
        if self._unsubscribe:
            self._unsubscribe()
            self._unsubscribe = None
        self._watched = ()
        try:
            await self._store.async_save(self._saved())
        except OSError:
            _LOGGER.warning("Could not save solar correction evidence; the next start will learn afresh")

    def _state(self, entity_id, maximum_age=None):
        state = self.hass.states.get(entity_id)
        if state is None or state.state in ("unknown", "unavailable", "none", ""):
            raise ValueError("Input unavailable")
        if state.attributes.get("solar_forecast_corrections"):
            raise ValueError("Select upstream inputs, not correction outputs")
        if maximum_age is not None:
            age = (dt_util.utcnow() - state.last_reported).total_seconds()
            if not -5 <= age <= maximum_age * 60:
                raise ValueError("Input stale")
        return state

    async def _async_update_data(self):
        now, settings = dt_util.utcnow(), self.settings
        inputs = resolve_inputs(self.hass, self.entry)
        if self._unsubscribe:
            self.async_subscribe()
        try:
            forecasts = [
                parse_forecast(self._state(entity, settings.max_forecast_age_minutes).attributes, settings)
                for entity in inputs[FORECASTS]
            ]
            points = validate_coverage(merge_forecasts(forecasts), now, settings)
            expected = value_at(points, now)
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            self.learner.previous = None
            return Result(status=f"Forecast unavailable: {exc}", diagnostics={"learning": False})

        actual = None
        reason = "Learning"
        eligible = settings.enabled and settings.learning_enabled
        if not settings.enabled:
            reason = "Correction disabled; original forecast"
        elif not settings.learning_enabled:
            reason = "Learning paused; saved correction fading"
        try:
            state = self._state(inputs[ACTUAL], settings.max_production_age_minutes)
            actual = power_kw(state.state, state.attributes.get("unit_of_measurement"))
        except (ValueError, TypeError, OverflowError):
            eligible, reason = False, "Production unavailable/stale; correction fading"
        if inputs[BLOCK]:
            try:
                block = self._state(inputs[BLOCK]).state
                if block not in ("on", "off"):
                    raise ValueError("Invalid inhibit state")
                if block == "on":
                    eligible, reason = False, "Curtailment/fault inhibit active; correction fading"
            except ValueError:
                eligible, reason = False, "Learning inhibit unavailable; correction fading"
        if expected < settings.minimum_forecast_kw and eligible:
            eligible, reason = False, "Low forecast power; learning paused"
        learned = self.learner.observe(now, expected, actual or 0.0, eligible, settings)
        factor = self.learner.factor(now, settings) if settings.enabled else 1.0
        if learned:
            self._store.async_delay_save(self._saved, 60)
        elif eligible:
            reason = "Collecting fresh evidence"
        try:
            raw, corrected = corrected_forecast(points, now, factor, settings)
        except ValueError as exc:
            return Result(status=f"Forecast unavailable: {exc}", diagnostics={"learning": False})
        return Result(
            raw,
            corrected,
            reason,
            factor,
            {
                "learning": eligible,
                "actual_kw": actual,
                "expected_kw": expected,
                "residual_kw": actual - expected if actual is not None else None,
                "learned_ratio": self.learner.bias,
                "last_learned": self.learner.learned_at.isoformat() if self.learner.learned_at else None,
                "evidence_minutes": round(self.learner.evidence_seconds / 60, 2),
                "forecast_hours": settings.forecast_hours,
                "projection_hours": settings.projection_hours,
                "forecast_points": len(raw),
                "curtailment_guard_configured": bool(inputs[BLOCK]),
            },
        )
