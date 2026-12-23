"""Read selected HA entities and maintain one bounded learner per solar unit."""

import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import timedelta

from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .const import ACTUAL, BLOCK, COUNTER_TYPE, DOMAIN, ENERGY, FORECASTS, HISTORY_FORECAST
from .daily import DailyArchive, bounds, day_outputs, energy_kwh, raw_day_energy, source_days
from .history import _history_sync, counter_identity, select_today_source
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
    identities = {**entry.data.get("registry_ids", {}), **entry.options.get("registry_ids", {})}

    def resolve(entity_id):
        item = registry.async_get(identities.get(entity_id, ""))
        return item.entity_id if item else entity_id

    return {
        FORECASTS: [resolve(entity_id) for entity_id in config[FORECASTS]],
        ACTUAL: resolve(config[ACTUAL]),
        BLOCK: resolve(config[BLOCK]) if config.get(BLOCK) else None,
        ENERGY: resolve(config[ENERGY]) if config.get(ENERGY) else None,
        HISTORY_FORECAST: resolve(config[HISTORY_FORECAST]) if config.get(HISTORY_FORECAST) else None,
    }


@dataclass(frozen=True)
class Result:
    raw: tuple = ()
    corrected: tuple = ()
    status: str = "Waiting for forecast"
    factor: float = 1.0
    diagnostics: dict | None = None
    daily: dict = field(default_factory=dict)
    daily_models: dict = field(default_factory=dict)


class SolarCoordinator(DataUpdateCoordinator[Result]):
    def __init__(self, hass, entry):
        super().__init__(hass, _LOGGER, config_entry=entry, name=entry.title, update_interval=timedelta(minutes=1))
        self.entry = entry
        self.settings = Settings.from_options(entry.options)
        self.learner = Learner()
        self._store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
        self._unsubscribe = None
        self._watched = ()
        self.archive = DailyArchive()
        self._daily_store = Store(hass, 1, f"{DOMAIN}.daily.{entry.entry_id}")
        self._history_task = None
        self._next_history = None
        self._history_day = None
        self.history_status = "Select a production energy counter to learn daily bias"
        self._midnight_counter = None
        self._midnight_counter_day = None
        self._stopping = False
        config = {**entry.data, **entry.options}
        # Bind saved evidence to both the sources and the tuning. Manual enable
        # switches do not change the identity; evidence still expires normally.
        identity = {key: value for key, value in config.items() if key not in ("name", "enabled", "learning_enabled")}
        tuning = {
            key: value for key, value in asdict(self.settings).items() if key not in ("enabled", "learning_enabled")
        }
        self._identity = json.dumps([identity, tuning], sort_keys=True)
        inputs = resolve_inputs(hass, entry)
        self._daily_identity = json.dumps(
            [
                [counter_identity(hass, e) for e in inputs[FORECASTS]],
                counter_identity(hass, inputs[ACTUAL]),
                self.settings.open_meteo_offset_minutes,
                self.settings.daily_capture_hour,
                str(dt_util.as_local(dt_util.utcnow()).tzinfo),
            ],
            sort_keys=True,
        )
        self._energy_identity = counter_identity(hass, inputs[ENERGY])
        self._historical_identity = counter_identity(hass, inputs[HISTORY_FORECAST])

    async def async_load(self):
        saved = await self._store.async_load()
        if isinstance(saved, dict) and saved.get("identity") == self._identity:
            self.learner.restore(saved.get("learner", {}), dt_util.utcnow(), self.settings)
        daily = await self._daily_store.async_load()
        if isinstance(daily, dict) and daily.get("identity") == self._daily_identity:
            self.archive.restore(daily.get("archive", {}), dt_util.as_local(dt_util.utcnow()).date(), self.settings)
            if daily.get("energy_identity") != self._energy_identity:
                self.archive.actuals.clear()
            if daily.get("historical_identity") != self._historical_identity:
                self.archive.forecasts = {
                    k: v for k, v in self.archive.forecasts.items() if v.get("origin") != "recorder_early_today"
                }

    def _saved(self):
        return {"identity": self._identity, "learner": self.learner.dump()}

    def _daily_saved(self):
        return {
            "identity": self._daily_identity,
            "energy_identity": self._energy_identity,
            "historical_identity": self._historical_identity,
            "archive": self.archive.dump(),
        }

    def _schedule_history(self, inputs, now):
        if not inputs[ENERGY] or self._stopping or self._history_task is not None:
            return
        day = dt_util.as_local(now).date()
        if self._next_history is not None and now < self._next_history and self._history_day == day:
            return
        self._history_task = self.hass.async_create_task(self._refresh_history(inputs, now))

    async def _refresh_history(self, inputs, now):
        self._history_day = dt_util.as_local(now).date()
        self._next_history = now + timedelta(minutes=15)
        try:
            from homeassistant.components.recorder import get_instance

            tz = dt_util.as_local(now).tzinfo
            source = select_today_source(self.hass, inputs, self._history_day, tz)
            unit = None
            if source and (state := self.hass.states.get(source)):
                unit = state.attributes.get("unit_of_measurement")
            configured_unit = self.entry.options.get("historical_forecast_unit", "source")
            unit = unit if configured_unit == "source" else {"wh": "Wh", "kwh": "kWh", "mwh": "MWh"}[configured_unit]
            start = bounds(self._history_day - timedelta(days=int(self.settings.daily_lookback_days)), tz)[0]
            predictions, actuals, guards, baseline = await get_instance(self.hass).async_add_executor_job(
                _history_sync, self.hass, inputs, source, start, now, tz, unit
            )
            self.archive.backfill(predictions, actuals, guards, now, tz, self.settings)
            self._midnight_counter = baseline
            self._midnight_counter_day = self._history_day
            self.history_status = (
                f"{len(actuals)} complete actual days; {len(predictions)} early forecast readings"
                if source
                else "No daily forecast reference; collecting new snapshots"
            )
            if actuals:
                self._next_history = now + timedelta(hours=6)
            self._daily_store.async_delay_save(self._daily_saved, 60)
            if not self._stopping:
                await self.async_request_refresh()
        except Exception as exc:
            self.history_status = f"Daily history unavailable ({type(exc).__name__}); collecting new snapshots"
        finally:
            self._history_task = None

    def _daily_data(self, points, inputs, now, learning_allowed):
        tz = dt_util.as_local(now).tzinfo
        today = now.astimezone(tz).date()
        before = len(self.archive.forecasts), len(self.archive.excluded)
        if not learning_allowed:
            self.archive.excluded[today.isoformat()] = "Learning paused, curtailed or invalid production"
        else:
            self.archive.capture(points, now, tz, self.settings)
        self.archive.prune(today, self.settings)
        if before != (len(self.archive.forecasts), len(self.archive.excluded)):
            self._daily_store.async_delay_save(self._daily_saved, 60)
        models = {}
        for day in source_days(points, now, tz):
            predicted = raw_day_energy(points, day, tz)
            models[day.isoformat()] = self.archive.fit(day, predicted, (day - today).days, today, self.settings)
        actual_today = None
        if inputs[ENERGY]:
            try:
                state = self._state(inputs[ENERGY], self.settings.max_production_age_minutes)
                amount = energy_kwh(state.state, state.attributes.get("unit_of_measurement"))
                if self.entry.options.get(COUNTER_TYPE, "daily") == "daily":
                    actual_today = amount
                elif (
                    self._midnight_counter is not None
                    and self._midnight_counter_day == today
                    and amount >= self._midnight_counter
                ):
                    actual_today = amount - self._midnight_counter
            except (ValueError, TypeError, OverflowError):
                pass
        return models, actual_today, tz

    @callback
    def async_subscribe(self):
        inputs = resolve_inputs(self.hass, self.entry)
        watched = tuple(
            sorted(
                {
                    *inputs[FORECASTS],
                    inputs[ACTUAL],
                    *[inputs[k] for k in (BLOCK, ENERGY, HISTORY_FORECAST) if inputs[k]],
                }
            )
        )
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
            if entity_id == inputs[BLOCK] and (state is None or state.state != "off"):
                self.archive.excluded[dt_util.as_local(dt_util.utcnow()).date().isoformat()] = (
                    "Curtailment/fault inhibit pulse"
                )
                self._daily_store.async_delay_save(self._daily_saved, 60)
        await self.async_request_refresh()

    async def async_stop(self):
        self._stopping = True
        if self._history_task:
            import asyncio

            self._history_task.cancel()
            await asyncio.gather(self._history_task, return_exceptions=True)
        if self._unsubscribe:
            self._unsubscribe()
            self._unsubscribe = None
        self._watched = ()
        try:
            await self._store.async_save(self._saved())
            await self._daily_store.async_save(self._daily_saved())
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
        night_without_power = (
            expected < settings.minimum_forecast_kw
            and settings.enabled
            and settings.learning_enabled
            and reason == "Production unavailable/stale; correction fading"
        )
        models, actual_today, tz = self._daily_data(points, inputs, now, eligible or night_without_power)
        self._schedule_history(inputs, now)
        today_model = models.get(now.astimezone(tz).date().isoformat(), {"factor": 1})
        daily_factor = today_model["factor"] if settings.daily_enabled and settings.enabled else 1
        expected *= daily_factor
        if expected < settings.minimum_forecast_kw and eligible:
            eligible, reason = False, "Low forecast power; learning paused"
        learned = self.learner.observe(now, expected, actual or 0.0, eligible, settings)
        factor = self.learner.factor(now, settings) if settings.enabled else 1.0
        if learned:
            self._store.async_delay_save(self._saved, 60)
        elif eligible:
            reason = "Collecting fresh evidence"
        try:
            raw, corrected = corrected_forecast(
                points,
                now,
                factor,
                settings,
                lambda at: models.get(at.astimezone(tz).date().isoformat(), {"factor": 1})["factor"],
            )
            daily = day_outputs(points, now, factor, models, settings, tz, actual_today)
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
                "daily_correction_enabled": settings.daily_enabled,
                "daily_multiplier_today": daily_factor,
                "combined_multiplier_now": corrected[0].kw / raw[0].kw if raw[0].kw > 0 else 1.0,
                "short_term_multiplier": factor,
                "daily_energy_input_configured": bool(inputs[ENERGY]),
                "daily_history_status": self.history_status,
                "completed_actual_days": len(self.archive.actuals),
                "excluded_days": len(self.archive.excluded),
                "fixed_forecast_snapshots": len(self.archive.forecasts),
            },
            daily=daily,
            daily_models=models,
        )
