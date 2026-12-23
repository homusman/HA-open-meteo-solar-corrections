"""Real HA config flows, entity publication, persistence and read-only lifecycle."""

import importlib.util
import json
import shutil
import tempfile
import unittest
from dataclasses import asdict
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

HA_AVAILABLE = importlib.util.find_spec("homeassistant") is not None
if HA_AVAILABLE:
    import voluptuous_serialize
    from homeassistant import bootstrap, config_entries, loader
    from homeassistant.components.recorder.db_schema import StateAttributes
    from homeassistant.core import Event, HomeAssistant
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers import entity_registry as er
    from homeassistant.setup import async_setup_component
    from homeassistant.util import dt as dt_util

    from custom_components.solar_forecast_corrections.config_flow import inputs_schema, settings_schema
    from custom_components.solar_forecast_corrections.const import (
        ACTUAL,
        BLOCK,
        DOMAIN,
        ENERGY,
        FORECASTS,
        HISTORY_FORECAST,
    )
    from custom_components.solar_forecast_corrections.diagnostics import async_get_config_entry_diagnostics
    from custom_components.solar_forecast_corrections.model import Settings


@unittest.skipUnless(HA_AVAILABLE, "Home Assistant runtime required")
class HomeAssistantTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        component = Path(__file__).parents[1] / "custom_components" / DOMAIN
        shutil.copytree(
            component,
            Path(self.directory.name) / "custom_components" / DOMAIN,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        self.hass = HomeAssistant(self.directory.name)
        self.hass.config.skip_pip = True
        loader.async_setup(self.hass)
        self.hass.config_entries = config_entries.ConfigEntries(self.hass, {})
        await bootstrap.async_load_base_functionality(self.hass)
        await async_setup_component(self.hass, "homeassistant", {})
        self.now = dt_util.utcnow()
        self.forecast = "sensor.solar_forecast"
        self.production = "sensor.solar_production"
        self.attrs = {
            "unit_of_measurement": "kW",
            "forecast": [
                {"time": (self.now + timedelta(minutes=15 * n)).isoformat(), "value": 2.0} for n in range(289)
            ],
        }
        self.hass.states.async_set(self.forecast, "2", self.attrs)
        self.hass.states.async_set(self.production, "600", {"unit_of_measurement": "W"})

    async def add_entry(self, data=None, options=None):
        entry = config_entries.ConfigEntry(
            version=1,
            minor_version=1,
            domain=DOMAIN,
            title="Test solar",
            data=data or {"name": "Test solar", FORECASTS: [self.forecast], ACTUAL: self.production},
            options=options or {},
            source="user",
            unique_id=self.production,
            discovery_keys={},
            subentries_data=[],
        )
        await self.hass.config_entries.async_add(entry)
        await self.hass.async_block_till_done()
        self.assertEqual(entry.state, config_entries.ConfigEntryState.LOADED)
        return entry

    def entity_id(self, entry, kind, domain="sensor"):
        return er.async_get(self.hass).async_get_entity_id(domain, DOMAIN, f"{entry.entry_id}_{kind}")

    async def asyncTearDown(self):
        for entry in self.hass.config_entries.async_entries(DOMAIN):
            if entry.state == config_entries.ConfigEntryState.LOADED:
                await self.hass.config_entries.async_unload(entry.entry_id)
        await self.hass.async_stop(force=True)
        self.directory.cleanup()

    async def test_install_learns_publishes_and_never_calls_actuators(self):
        entry = await self.add_entry()
        c = entry.runtime_data
        identity = self.entity_id(entry, "corrected")
        with patch.object(type(self.hass.services), "async_call", new_callable=AsyncMock) as calls:
            with patch(
                "custom_components.solar_forecast_corrections.coordinator.dt_util.utcnow",
                return_value=self.now + timedelta(minutes=2),
            ):
                await c.async_refresh()
            await self.hass.async_block_till_done()
            state = self.hass.states.get(identity)
            self.assertLess(float(state.state), 2)
            self.assertEqual(state.attributes["interpolation_mode"], "linear")
            self.assertEqual(state.attributes["unit_of_measurement"], "kW")
            self.assertEqual(state.attributes["forecast"][0]["value"], round(float(state.state), 6))
            self.assertEqual(self.hass.states.get(self.forecast).attributes, self.attrs)
            calls.assert_not_awaited()
        self.assertLess(c.data.factor, 1)
        event = Event("state_changed", {"new_state": self.hass.states.get(identity)})
        with patch("homeassistant.components.recorder.db_schema._LOGGER.warning") as warning:
            recorded = json.loads(StateAttributes.shared_attrs_bytes_from_event(event, None))
        self.assertNotIn("forecast", recorded)
        warning.assert_not_called()

    async def test_calibration_evidence_is_live_but_excluded_from_recorder(self):
        from datetime import timedelta

        from homeassistant.util import dt as dt_util

        entry = await self.add_entry()
        c = entry.runtime_data
        day = (dt_util.now().date() - timedelta(days=2)).isoformat()
        c.archive.forecasts[f"{day}:0"] = {"predicted": 12, "captured_at": dt_util.now().isoformat(), "origin": "test"}
        c.archive.actuals[day] = 8
        await c.async_refresh()
        await self.hass.async_block_till_done()
        state = self.hass.states.get(self.entity_id(entry, "daily_status"))
        self.assertEqual(state.attributes["calibration_data_version"], 1)
        self.assertTrue(any(row["date"] == day for row in state.attributes["calibration_points"]))
        event = Event("state_changed", {"new_state": state})
        with patch("homeassistant.components.recorder.db_schema._LOGGER.warning") as warning:
            recorded = json.loads(StateAttributes.shared_attrs_bytes_from_event(event, None))
        self.assertNotIn("calibration_points", recorded)
        warning.assert_not_called()

    async def test_forecast_outage_removes_stale_output_and_recovers(self):
        entry = await self.add_entry()
        identity = self.entity_id(entry, "corrected")
        self.hass.states.async_set(self.forecast, "unavailable")
        await entry.runtime_data.async_refresh()
        await self.hass.async_block_till_done()
        self.assertEqual(self.hass.states.get(identity).state, "unavailable")
        self.assertNotIn("forecast", self.hass.states.get(identity).attributes)
        self.assertIn("Forecast unavailable", self.hass.states.get(self.entity_id(entry, "status")).state)
        self.hass.states.async_set(self.forecast, "2", self.attrs)
        await entry.runtime_data.async_refresh()
        await self.hass.async_block_till_done()
        self.assertNotEqual(self.hass.states.get(identity).state, "unavailable")

    async def test_guard_blocks_training_but_does_not_invent_zero_generation(self):
        guard = "input_boolean.solar_curtailed"
        self.hass.states.async_set(guard, "on")
        entry = await self.add_entry(data={FORECASTS: [self.forecast], ACTUAL: self.production, BLOCK: guard})
        c = entry.runtime_data
        self.assertIsNone(c.learner.previous)
        self.assertFalse(c.data.diagnostics["learning"])
        self.assertEqual(c.data.corrected[0].kw, 2)
        self.hass.states.async_set(guard, "unavailable")
        await c.async_refresh()
        self.assertFalse(c.data.diagnostics["learning"])
        self.hass.states.async_set(guard, "off")
        await c.async_refresh()
        self.assertTrue(c.data.diagnostics["learning"])

    async def test_missing_actual_does_not_become_a_cloud_observation(self):
        entry = await self.add_entry()
        self.hass.states.async_set(self.production, "unavailable")
        await entry.runtime_data.async_refresh()
        self.assertIsNone(entry.runtime_data.learner.previous)
        self.assertFalse(entry.runtime_data.data.diagnostics["learning"])
        self.assertEqual(entry.runtime_data.data.corrected[0].kw, 2)

    async def test_config_options_bypass_and_stable_entity_identity(self):
        flow = await self.hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        flow = await self.hass.config_entries.flow.async_configure(
            flow["flow_id"], {"name": "Roof", FORECASTS: [self.forecast], ACTUAL: self.production}
        )
        self.assertEqual(flow["step_id"], "parameters")
        flow = await self.hass.config_entries.flow.async_configure(flow["flow_id"], asdict(Settings()))
        self.assertEqual(flow["type"], "create_entry")
        await self.hass.async_block_till_done()
        entry = flow["result"]
        identity = self.entity_id(entry, "corrected")
        options = await self.hass.config_entries.options.async_init(entry.entry_id)
        options = await self.hass.config_entries.options.async_configure(
            options["flow_id"], {**asdict(Settings()), "enabled": False}
        )
        self.assertEqual(options["type"], "create_entry")
        await self.hass.async_block_till_done()
        self.assertEqual(self.entity_id(entry, "corrected"), identity)
        self.assertEqual(entry.runtime_data.data.corrected, entry.runtime_data.data.raw)
        duplicate = await self.hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        duplicate = await self.hass.config_entries.flow.async_configure(
            duplicate["flow_id"], {"name": "Duplicate", FORECASTS: [self.forecast], ACTUAL: self.production}
        )
        self.assertEqual(duplicate["reason"], "already_configured")

    async def test_switches_persist_and_unload_cancels_listener(self):
        entry = await self.add_entry()
        await self.hass.services.async_call(
            "switch", "turn_off", {"entity_id": self.entity_id(entry, "learning_enabled", "switch")}, blocking=True
        )
        await self.hass.async_block_till_done()
        self.assertFalse(entry.runtime_data.settings.learning_enabled)
        coordinator = entry.runtime_data
        await self.hass.config_entries.async_unload(entry.entry_id)
        self.assertIsNone(coordinator._unsubscribe)
        self.assertEqual(coordinator._watched, ())

    async def test_registry_rename_and_diagnostics_omit_names_and_forecasts(self):
        registry = er.async_get(self.hass)
        registered = registry.async_get_or_create(
            "sensor", "test", "private_roof", suggested_object_id="solar_production"
        )
        self.hass.states.async_set(registered.entity_id, "600", {"unit_of_measurement": "W"})
        entry = await self.add_entry(
            data={
                FORECASTS: [self.forecast],
                ACTUAL: registered.entity_id,
                "registry_ids": {registered.entity_id: registered.id},
            }
        )
        registry.async_update_entity(registered.entity_id, new_entity_id="sensor.renamed_solar")
        self.hass.states.async_set("sensor.renamed_solar", "600", {"unit_of_measurement": "W"})
        await entry.runtime_data.async_refresh()
        self.assertIn("sensor.renamed_solar", entry.runtime_data._watched)
        diagnostics = repr(await async_get_config_entry_diagnostics(self.hass, entry))
        self.assertNotIn("renamed_solar", diagnostics)
        self.assertNotIn("private_roof", diagnostics)
        self.assertNotIn("registry_ids", diagnostics)

    async def test_unavailable_inputs_can_be_staged_and_looped_outputs_are_rejected(self):
        self.hass.states.async_set(self.production, "unavailable")
        entry = await self.add_entry()
        self.assertIn("Production unavailable", entry.runtime_data.data.status)
        loop = self.entity_id(entry, "corrected")
        flow = await self.hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        flow = await self.hass.config_entries.flow.async_configure(
            flow["flow_id"], {"name": "Loop", FORECASTS: [loop], ACTUAL: "sensor.other"}
        )
        self.assertEqual(flow["errors"], {"base": "invalid_inputs"})

    def test_forms_serialize_for_the_real_home_assistant_ui(self):
        for schema in (settings_schema(), inputs_schema()):
            self.assertTrue(voluptuous_serialize.convert(schema, custom_serializer=cv.custom_serializer))

    async def test_reconfigure_changes_inputs_and_clears_optional_guard(self):
        guard = "input_boolean.solar_curtailed"
        self.hass.states.async_set(guard, "off")
        entry = await self.add_entry(data={FORECASTS: [self.forecast], ACTUAL: self.production, BLOCK: guard})
        identity = self.entity_id(entry, "corrected")
        self.hass.states.async_set("sensor.replacement_production", "1", {"unit_of_measurement": "kW"})
        result = await self.hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id}
        )
        result = await self.hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"name": "Renamed roof", FORECASTS: [self.forecast], ACTUAL: "sensor.replacement_production"},
        )
        self.assertEqual(result["type"], "abort")
        self.assertEqual(result["reason"], "reconfigure_successful")
        await self.hass.async_block_till_done()
        self.assertEqual(entry.data[ACTUAL], "sensor.replacement_production")
        self.assertIsNone(entry.data[BLOCK])
        self.assertEqual(self.entity_id(entry, "corrected"), identity)

    async def test_a_short_guard_pulse_breaks_evidence_before_refresh(self):
        guard = "input_boolean.solar_curtailed"
        self.hass.states.async_set(guard, "off")
        entry = await self.add_entry(data={FORECASTS: [self.forecast], ACTUAL: self.production, BLOCK: guard})
        c = entry.runtime_data
        self.assertIsNotNone(c.learner.previous)
        with patch.object(c, "async_request_refresh", new_callable=AsyncMock):
            await c._changed(Event("state_changed", {"entity_id": guard}))
        self.assertIsNone(c.learner.previous)

    async def test_factor_supports_statistics_and_daily_entities_are_calendar_based(self):
        entry = await self.add_entry()
        factor = self.hass.states.get(self.entity_id(entry, "factor"))
        self.assertEqual(factor.attributes["state_class"], "measurement")
        self.assertIsInstance(float(factor.state), float)
        registry = er.async_get(self.hass)
        tomorrow = registry.async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_day_1")
        self.assertIsNotNone(tomorrow)
        state = self.hass.states.get(tomorrow)
        self.assertAlmostEqual(float(state.state), 48)
        self.assertEqual(state.attributes["basis"], "forecast_only")
        self.assertEqual(state.attributes["day_hours"], 24)

    async def test_energy_counter_gives_today_actual_plus_remaining_without_hardware_calls(self):
        counter = "sensor.solar_daily_energy"
        self.hass.states.async_set(counter, "8000", {"unit_of_measurement": "Wh", "device_class": "energy"})
        entry = await self.add_entry(options={ENERGY: counter, "energy_counter_type": "daily"})
        today = self.hass.states.get(
            er.async_get(self.hass).async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_day_0")
        )
        self.assertEqual(today.attributes["actual_so_far_kwh"], 8)
        self.assertEqual(today.attributes["basis"], "actual_plus_remaining")
        self.assertAlmostEqual(float(today.state), 8 + today.attributes["remaining_energy_kwh"])
        self.assertFalse(entry.runtime_data.settings.daily_enabled)
        switch = self.entity_id(entry, "daily_enabled", "switch")
        self.assertEqual(self.hass.states.get(switch).state, "off")

    async def test_daily_recorder_import_reads_energy_history_and_never_calls_services(self):
        entry = await self.add_entry()
        c = entry.runtime_data
        reference = "sensor.original_forecast_today_energy"
        self.hass.states.async_set(reference, "10", {"unit_of_measurement": "kWh"})
        inputs = {
            FORECASTS: [self.forecast],
            ACTUAL: self.production,
            BLOCK: None,
            ENERGY: "sensor.solar_energy",
            HISTORY_FORECAST: reference,
        }
        now = dt_util.utcnow()
        predictions = []
        actuals = {}
        for n in range(1, 7):
            at = now.replace(hour=1, minute=0, second=0, microsecond=0) - timedelta(days=n)
            predictions.append((at, 10))
            actuals[at.date().isoformat()] = 6
        execute = AsyncMock(return_value=(predictions, actuals, None, 100))
        from types import SimpleNamespace

        with (
            patch(
                "homeassistant.components.recorder.get_instance",
                return_value=SimpleNamespace(async_add_executor_job=execute),
            ),
            patch.object(c, "async_request_refresh", new_callable=AsyncMock),
            patch.object(type(self.hass.services), "async_call", new_callable=AsyncMock) as calls,
        ):
            await c._refresh_history(inputs, now)
            calls.assert_not_awaited()
        execute.assert_awaited_once()
        self.assertEqual(len(c.archive.actuals), 6)
        self.assertEqual(len(c.archive.forecasts), 6)
        self.assertEqual(c._midnight_counter, 100)

    def test_historical_energy_units_are_accepted_by_options(self):
        from custom_components.solar_forecast_corrections.config_flow import daily_options

        for unit in ("source", "wh", "kwh", "mwh"):
            with self.subTest(unit=unit):
                options = daily_options(self.hass, {"historical_forecast_unit": unit})
                self.assertEqual(options["historical_forecast_unit"], unit)
