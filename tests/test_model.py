"""Causal learning, source alignment and forecast energy regressions."""

import importlib
import math
import sys
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType

package = ModuleType("solar_model_test")
package.__path__ = [str(Path(__file__).parents[1] / "custom_components/solar_forecast_corrections")]
sys.modules[package.__name__] = package
m = importlib.import_module(package.__name__ + ".model")
NOW = datetime(2026, 12, 20, 1, tzinfo=timezone.utc)


def flat(kw=2, hours=48):
    return tuple(m.Point(NOW + timedelta(minutes=15 * n), kw) for n in range(hours * 4 + 1))


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.s = m.Settings(forecast_hours=24)
        self.l = m.Learner()

    def observe(self, minute, actual=0.6, eligible=True):
        return self.l.observe(NOW + timedelta(minutes=minute), 2, actual, eligible, self.s)

    def test_sustained_shortfall_has_configured_time_constant(self):
        for minute in range(11):
            self.observe(minute)
        self.assertAlmostEqual(self.l.bias, 1 + (0.3 - 1) * (1 - math.exp(-1)), places=10)

    def test_new_sample_does_not_retroactively_fill_the_past(self):
        self.observe(0, actual=2)
        self.observe(5, actual=0)
        self.assertEqual(self.l.bias, 1)
        self.observe(6, actual=0)
        self.assertLess(self.l.bias, 1)

    def test_a_short_cloud_has_less_effect_than_a_sustained_shortfall(self):
        for minute in range(4):
            self.observe(minute, 0)
        short = self.l.bias
        for minute in range(4, 31):
            self.observe(minute, 0)
        self.assertGreater(short, self.l.bias + 0.3)

    def test_recovery_is_slower_than_reduction(self):
        for minute in range(11):
            self.observe(minute)
        before = self.l.bias
        self.observe(11, 2)
        start = self.l.bias
        for minute in range(12, 22):
            self.observe(minute, 2)
        self.assertAlmostEqual(self.l.bias, 1 + (start - 1) * math.exp(-10 / 30))
        self.assertLess(self.l.bias - start, 1 - before)

    def test_other_solar_units_have_independent_evidence(self):
        other = m.Learner()
        for minute in range(21):
            self.observe(minute)
            other.observe(NOW + timedelta(minutes=minute), 4, 4, True, self.s)
        self.assertEqual(other.bias, 1)
        self.assertLess(self.l.bias, 0.5)

    def test_guard_missing_data_and_large_gaps_do_not_train(self):
        self.observe(0)
        self.observe(1, eligible=False)
        self.observe(2)
        self.assertEqual(self.l.bias, 1)
        self.observe(40)
        self.assertEqual(self.l.bias, 1)
        self.l.observe(NOW + timedelta(minutes=41), 0.001, 0, True, self.s)
        self.assertIsNone(self.l.previous)

    def test_valid_measured_zero_is_not_missing(self):
        self.observe(0, 0)
        self.observe(1, 0)
        self.assertLess(self.l.bias, 1)

    def test_blocked_bias_expires_without_becoming_a_new_observation(self):
        for minute in range(11):
            self.observe(minute)
        self.observe(11, eligible=False)
        self.assertEqual(self.l.factor(NOW + timedelta(minutes=70), self.s), 1)
        self.assertEqual(self.l.learned_at, NOW + timedelta(minutes=10))

    def test_restore_requires_recent_matching_numerical_evidence_and_fresh_samples(self):
        for minute in range(11):
            self.observe(minute)
        saved = self.l.dump()
        restored = m.Learner()
        restored.restore(saved, NOW + timedelta(minutes=12), self.s)
        self.assertEqual(restored.bias, self.l.bias)
        self.assertIsNone(restored.previous)
        expired = m.Learner()
        expired.restore(saved, NOW + timedelta(days=1), self.s)
        self.assertEqual(expired.bias, 1)
        for invalid in ({}, {"bias": float("nan"), "learned_at": NOW.isoformat()}, {"bias": 0.5, "learned_at": "bad"}):
            m.Learner().restore(invalid, NOW, self.s)

    def test_fade_ends_at_projection_horizon_and_disabled_is_exact_bypass(self):
        raw, corrected = m.corrected_forecast(flat(), NOW, 0.3, self.s)
        self.assertAlmostEqual(corrected[0].kw, 0.6)
        self.assertAlmostEqual(m.value_at(corrected, NOW + timedelta(hours=1.5)), 1.3)
        self.assertAlmostEqual(m.value_at(corrected, NOW + timedelta(hours=3)), 2)
        self.assertAlmostEqual(m.energy(raw), 48)
        self.assertLess(m.energy(corrected), 48)
        raw, corrected = m.corrected_forecast(flat(), NOW, 0.1, replace(self.s, enabled=False, capacity_kw=0.5))
        self.assertEqual(raw, corrected)

    def test_forecast_shape_zeroes_cap_and_physical_units(self):
        points = list(flat())
        points[1] = m.Point(points[1].at, 0)
        raw, corrected = m.corrected_forecast(tuple(points), NOW, 1.25, replace(self.s, capacity_kw=2.1))
        self.assertLessEqual(max(p.kw for p in corrected), 2.1)
        self.assertEqual(m.value_at(corrected, points[1].at), 0)
        self.assertEqual(m.power_kw(600, "W"), 0.6)
        self.assertEqual(m.power_kw(0.6, "kW"), 0.6)
        for value, unit in ((-1, "kW"), (1, "kWh"), (float("nan"), "W"), (True, "W")):
            with self.subTest(value=value, unit=unit), self.assertRaises(ValueError):
                m.power_kw(value, unit)

    def test_open_meteo_alignment_and_normalised_forecast_are_not_shifted_twice(self):
        at = NOW.isoformat()
        shifted = m.parse_forecast({"watts": {at: 1000}}, self.s)
        self.assertEqual(shifted[0], m.Point(NOW + timedelta(minutes=15), 1))
        unshifted = m.parse_forecast({"watts": {at: 1000}}, replace(self.s, open_meteo_offset_minutes=0))
        self.assertEqual(unshifted[0].at, NOW)
        attrs = {"unit_of_measurement": "kW", "forecast": [{"time": p.at.isoformat(), "value": p.kw} for p in flat()]}
        self.assertEqual(m.parse_forecast(attrs, self.s), flat())

    def test_timezone_offsets_merge_by_instant_and_conflicting_sources_fail(self):
        points = m.parse_forecast({"watts": {"2026-12-20T12:00:00+11:00": 2000}}, self.s)
        self.assertEqual(points[0].at, NOW + timedelta(minutes=15))
        self.assertEqual(m.merge_forecasts([points, points]), points)
        with self.assertRaises(ValueError):
            m.merge_forecasts([points, (m.Point(points[0].at, 3),)])
        with self.assertRaises(ValueError):
            m.parse_forecast({"watts": {"2026-12-20T12:00:00": 2000}}, self.s)

    def test_no_missing_future_day_or_gap_is_silently_filled_with_zero(self):
        for points in (flat(hours=12), (flat()[0], flat()[-1]), flat()[1:]):
            with self.subTest(points=len(points)), self.assertRaises(ValueError):
                m.validate_coverage(points, NOW, self.s)
        m.validate_coverage(flat(), NOW, self.s)

    def test_midnight_zero_alignment_gap_has_bounded_exception(self):
        points = tuple(m.Point(p.at + timedelta(minutes=15), 0) for p in flat())
        result = m.validate_coverage(points, NOW, self.s)
        self.assertEqual(result[0], m.Point(NOW, 0))
        with self.assertRaises(ValueError):
            m.validate_coverage(tuple(m.Point(p.at + timedelta(hours=1), 0) for p in flat()), NOW, self.s)

    def test_parameter_validation_and_loop_protection(self):
        for options in (
            {"fall_minutes": 0},
            {"projection_hours": float("nan")},
            {"enabled": "false"},
            {"maximum_factor": 0.5},
        ):
            with self.subTest(options=options), self.assertRaises((ValueError, TypeError)):
                m.Settings.from_options(options)
        with self.assertRaises(ValueError):
            m.parse_forecast({"solar_forecast_corrections": "self", "watts": {NOW.isoformat(): 1}}, self.s)
        self.assertEqual(m.Settings.from_options({}).forecast_hours, 48)
