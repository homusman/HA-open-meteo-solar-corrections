"""Completed-day calibration, daylight boundaries and cumulative energy checks."""

import importlib
import sys
import unittest
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from types import ModuleType
from zoneinfo import ZoneInfo

package = ModuleType("daily_model_test")
package.__path__ = [str(Path(__file__).parents[1] / "custom_components/solar_forecast_corrections")]
sys.modules[package.__name__] = package
d = importlib.import_module(package.__name__ + ".daily")
m = importlib.import_module(package.__name__ + ".model")
TZ = ZoneInfo("Australia/Sydney")
DAY = date(2026, 12, 20)
START, END = d.bounds(DAY, TZ)
NOW = START + timedelta(hours=12)


def curve(days=3):
    return tuple(m.Point(START + timedelta(minutes=15 * n), 2) for n in range(days * 96 + 1))


class DailyTests(unittest.TestCase):
    def setUp(self):
        self.s = replace(m.Settings(), daily_enabled=True)
        self.a = d.DailyArchive()

    def add_pair(self, day, forecast, actual, lead=0):
        self.a.forecasts[f"{day}:{lead}"] = {"predicted": forecast, "captured_at": START.isoformat(), "origin": "test"}
        self.a.actuals[day.isoformat()] = actual

    def test_card_rows_share_training_eligibility_and_keep_exclusion_reasons(self):
        for n, (predicted, actual) in enumerate([(10, 6), (10, 40), (0.1, 0), (20, 19), (15, 10)], 1):
            self.add_pair(DAY - timedelta(days=n), predicted, actual)
        self.a.excluded[(DAY - timedelta(days=4)).isoformat()] = "Curtailment"
        del self.a.actuals[(DAY - timedelta(days=5)).isoformat()]
        self.add_pair(DAY, 10, 6)
        self.add_pair(DAY - timedelta(days=1), 30, 29, lead=1)
        rows = self.a.calibration_rows(DAY)
        self.assertEqual(len(rows), 5)
        self.assertEqual(sum(row["included"] for row in rows), 1)
        self.assertEqual(self.a.fit(DAY, 10, 0, DAY, self.s)["samples"], 1)
        self.assertTrue(any("outlier" in row["reason"] for row in rows))
        self.assertTrue(any("missing" in row["reason"] for row in rows))
        self.assertEqual(len(self.a.calibration_rows(DAY, 1)), 1)

    def test_cloudy_bias_does_not_reduce_an_accurate_sunny_regime(self):
        for n in range(1, 11):
            self.add_pair(DAY - timedelta(days=n), 10, 6)
        for n in range(11, 21):
            self.add_pair(DAY - timedelta(days=n), 40, 40)
        cloudy = self.a.fit(DAY, 10, 0, DAY, self.s)
        sunny = self.a.fit(DAY, 40, 0, DAY, self.s)
        self.assertLess(cloudy["factor"], 0.75)
        self.assertGreater(cloudy["factor"], 0.6)  # Neutral prior limits small-data overfitting.
        self.assertEqual(sunny["factor"], 1)
        self.assertEqual(cloudy["samples"], 10)
        self.assertGreater(cloudy["correlation"], 0.99)

    def test_future_leads_and_incomplete_or_excluded_days_cannot_train_today(self):
        for n in range(1, 11):
            self.add_pair(DAY - timedelta(days=n), 10, 6)
        self.assertEqual(self.a.fit(DAY, 10, 1, DAY, self.s)["factor"], 1)
        self.a.actuals.clear()
        self.assertEqual(self.a.fit(DAY, 10, 0, DAY, self.s)["factor"], 1)
        for n in range(1, 11):
            day = DAY - timedelta(days=n)
            self.a.actuals[day.isoformat()] = 6
            self.a.excluded[day.isoformat()] = "Curtailment"
        self.assertEqual(self.a.fit(DAY, 10, 0, DAY, self.s)["factor"], 1)

    def test_forecasts_are_fixed_and_late_backfills_are_not_early_predictions(self):
        early = START + timedelta(hours=1)
        self.a.capture(curve(), early, TZ, self.s)
        first = self.a.forecasts[f"{DAY}:0"]["predicted"]
        self.a.capture(tuple(m.Point(p.at, 1) for p in curve()), early + timedelta(hours=1), TZ, self.s)
        self.assertEqual(self.a.forecasts[f"{DAY}:0"]["predicted"], first)
        fresh = d.DailyArchive()
        fresh.capture(curve(), NOW, TZ, self.s)
        self.assertEqual(fresh.forecasts, {})
        yesterday = DAY - timedelta(days=1)
        start, _ = d.bounds(yesterday, TZ)
        fresh.backfill([(start + timedelta(hours=12), 10)], {yesterday.isoformat(): 6}, None, NOW, TZ, self.s)
        self.assertNotIn(f"{yesterday}:0", fresh.forecasts)

    def test_daily_entities_use_full_dates_not_rolling_horizon_buckets(self):
        models = {DAY.isoformat(): {"factor": 0.8}}
        result = d.day_outputs(curve(), NOW, 0.5, models, self.s, TZ, actual_today=7)
        self.assertEqual(set(result), {0, 1, 2})
        self.assertEqual(result[0]["date"], DAY.isoformat())
        self.assertEqual(result[0]["raw_energy_kwh"], 48)
        self.assertAlmostEqual(result[0]["remaining_energy_kwh"], 18)
        self.assertAlmostEqual(result[0]["corrected_energy_kwh"], 25)
        self.assertEqual(result[0]["basis"], "actual_plus_remaining")
        self.assertEqual(result[1]["corrected_energy_kwh"], 48)
        self.assertEqual(result[2]["corrected_energy_kwh"], 48)

    def test_daily_forecast_only_does_not_apply_nowcasts_to_elapsed_hours(self):
        result = d.day_outputs(curve(), NOW, 0.5, {DAY.isoformat(): {"factor": 0.8}}, self.s, TZ)
        self.assertAlmostEqual(result[0]["corrected_energy_kwh"], 37.2)
        self.assertEqual(result[0]["basis"], "forecast_only")
        limited = d.day_outputs(curve(), NOW, 0.5, {}, replace(self.s, capacity_kw=1), TZ)
        self.assertLessEqual(limited[0]["corrected_energy_kwh"], 24)

    def test_daily_and_residual_nowcast_do_not_double_discount(self):
        # Daily calibration explains 0.7 of the raw forecast. The short-term
        # learner is evaluated against that corrected baseline, not the raw 2kW.
        learner = m.Learner()
        for minute in range(121):
            learner.observe(NOW + timedelta(minutes=minute), 2 * 0.7, 1, True, self.s)
        _, corrected = m.corrected_forecast(curve(), NOW, learner.bias, self.s, lambda at: 0.7)
        self.assertAlmostEqual(corrected[0].kw, 1, places=4)
        self.assertAlmostEqual(m.value_at(corrected, NOW + timedelta(hours=4)), 1.4)

    def test_disabled_correction_is_raw_even_with_daily_models(self):
        settings = replace(self.s, enabled=False)
        _, corrected = m.corrected_forecast(curve(), NOW, 0.3, settings, lambda at: 0.5)
        self.assertEqual(corrected[0].kw, 2)
        output = d.day_outputs(curve(), NOW, 0.3, {DAY.isoformat(): {"factor": 0.5}}, settings, TZ)
        self.assertEqual(output[0]["corrected_energy_kwh"], 48)

    def test_statistics_hour_end_alignment_dst_and_missing_buckets(self):
        for day in (date(2026, 10, 4), date(2026, 4, 5), DAY):
            with self.subTest(day=day):
                start, end = d.bounds(day, TZ)
                rows = []
                at = start - timedelta(hours=2)
                while at < end + timedelta(hours=2):
                    cumulative = 1000 + (at + timedelta(hours=1) - start).total_seconds() / 3600 * 3
                    rows.append({"start": at.timestamp(), "sum": cumulative, "state": cumulative + 100})
                    at += timedelta(hours=1)
                actuals, _ = d.hourly_daily_energy(rows, end + timedelta(hours=2), TZ)
                self.assertAlmostEqual(actuals[day.isoformat()], (end - start).total_seconds() / 3600 * 3)
                missing = [row for row in rows if row["start"] != (start + timedelta(hours=10)).timestamp()]
                actuals, _ = d.hourly_daily_energy(missing, end + timedelta(hours=2), TZ)
                self.assertNotIn(day.isoformat(), actuals)

    def test_guard_backfill_requires_known_off_for_whole_day(self):
        self.assertTrue(d.guard_allows([(START - timedelta(hours=1), "off")], START, END))
        self.assertFalse(d.guard_allows([], START, END))
        self.assertFalse(d.guard_allows([(START, "off"), (NOW, "on"), (NOW + timedelta(minutes=1), "off")], START, END))
        self.assertFalse(d.guard_allows([(START, "unknown")], START, END))

    def test_archive_is_bounded_and_restores_only_numerical_data(self):
        for n in range(100):
            self.add_pair(DAY - timedelta(days=n), 10, 6)
        self.a.prune(DAY, self.s)
        self.assertLessEqual(len(self.a.forecasts), 61)
        restored = d.DailyArchive()
        restored.restore(self.a.dump(), DAY, self.s)
        self.assertEqual(restored.actuals, self.a.actuals)
        self.assertEqual(d.energy_kwh(1000, "Wh"), 1)
        self.assertEqual(d.energy_kwh(1, "MWh"), 1000)
