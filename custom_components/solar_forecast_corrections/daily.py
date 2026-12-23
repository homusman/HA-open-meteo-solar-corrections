"""Calendar-day forecasts and causal, lead-specific daily energy calibration."""

import math
from bisect import bisect_right
from datetime import date, datetime, time, timedelta

from .model import UTC, Point, energy, instant, number, value_at


def bounds(day, tz):
    return (
        datetime.combine(day, time.min, tzinfo=tz).astimezone(UTC),
        datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz).astimezone(UTC),
    )


def energy_kwh(value, unit):
    if unit not in ("Wh", "kWh", "MWh"):
        raise ValueError("Energy inputs must use Wh, kWh or MWh")
    result = number(value) * {"Wh": 0.001, "kWh": 1, "MWh": 1000}[unit]
    if result < 0:
        raise ValueError("Energy cannot be negative")
    return result


def clip(points, start, end):
    """Clip an instantaneous curve, allowing only a bounded zero night edge."""
    if len(points) < 2 or end <= start:
        raise ValueError("Incomplete day")
    if start < points[0].at and points[0].kw == 0 and points[0].at - start <= timedelta(minutes=15):
        points = (Point(start, 0), *points)
    if end > points[-1].at and points[-1].kw == 0 and end - points[-1].at <= timedelta(minutes=15):
        points = (*points, Point(end, 0))
    result = (
        Point(start, value_at(points, start)),
        *[p for p in points if start < p.at < end],
        Point(end, value_at(points, end)),
    )
    if any(b.at - a.at > timedelta(hours=3) for a, b in zip(result, result[1:])):
        raise ValueError("Incomplete day")
    return result


def source_days(points, now, tz):
    """Calendar slots come from supplied data, not the rolling output horizon."""
    today = now.astimezone(tz).date()
    if not points:
        return []
    last = (points[-1].at - timedelta(microseconds=1)).astimezone(tz).date()
    return [today + timedelta(days=n) for n in range(max(0, min(8, (last - today).days + 1)))]


def raw_day_energy(points, day, tz):
    try:
        return energy(clip(points, *bounds(day, tz)))
    except ValueError:
        return None


def day_outputs(points, now, short_factor, models, settings, tz, actual_today=None):
    """Today uses actual+remaining when available; future days are full forecasts."""
    result = {}
    today = now.astimezone(tz).date()
    for day in source_days(points, now, tz):
        start, end = bounds(day, tz)
        model = models.get(day.isoformat(), {"factor": 1.0})
        daily_factor = model["factor"] if settings.daily_enabled and settings.enabled else 1.0
        raw_total = raw_day_energy(points, day, tz)
        full_total = None
        try:
            full = clip(points, start, end)
            # The live short-term ratio never rewrites elapsed hours.
            full_total = energy(
                tuple(
                    Point(
                        p.at,
                        min(p.kw * daily_factor, settings.capacity_kw)
                        if settings.enabled and settings.capacity_kw > 0
                        else p.kw * daily_factor,
                    )
                    for p in full
                )
            )
        except ValueError:
            pass
        remaining = None
        try:
            future = clip(points, max(now, start), end)
            corrected = []
            for p in future:
                lead = max(0, (p.at - now).total_seconds() / 3600)
                weight = max(0, 1 - lead / settings.projection_hours) if settings.enabled else 0
                value = p.kw * daily_factor * (1 + (short_factor - 1) * weight)
                if settings.enabled and settings.capacity_kw > 0:
                    value = min(value, settings.capacity_kw)
                corrected.append(Point(p.at, value))
            remaining = energy(corrected)
            # Integrate with explicit fade endpoint for accurate partial intervals.
            knot = now + timedelta(hours=settings.projection_hours)
            if max(now, start) < knot < end and all(p.at != knot for p in future):
                knot_value = value_at(points, knot) * daily_factor
                if settings.enabled and settings.capacity_kw > 0:
                    knot_value = min(knot_value, settings.capacity_kw)
                remaining = energy(tuple(sorted([*corrected, Point(knot, knot_value)])))
        except ValueError:
            pass
        if day == today and remaining is not None and actual_today is not None:
            total, basis = actual_today + remaining, "actual_plus_remaining"
        elif day == today and full_total is not None and remaining is not None:
            try:
                elapsed = clip(points, start, now) if now > start else ()
                elapsed_base = energy(
                    tuple(
                        Point(
                            p.at,
                            min(p.kw * daily_factor, settings.capacity_kw)
                            if settings.enabled and settings.capacity_kw > 0
                            else p.kw * daily_factor,
                        )
                        for p in elapsed
                    )
                )
                total = elapsed_base + remaining
            except ValueError:
                total = None
            basis = "forecast_only"
        else:
            total, basis = remaining if day > today else full_total, "forecast_only"
        result[(day - today).days] = {
            "date": day.isoformat(),
            "raw_energy_kwh": raw_total,
            "corrected_energy_kwh": total,
            "remaining_energy_kwh": remaining,
            "actual_so_far_kwh": actual_today if day == today else None,
            "basis": basis,
            "daily_multiplier": daily_factor,
            "day_hours": (end - start).total_seconds() / 3600,
            "model_status": model.get("status", "Daily correction off"),
            "samples": model.get("samples", 0),
        }
    return result


def hourly_daily_energy(rows, now, tz):
    """Use cumulative sum at hour END, requiring uninterrupted boundary coverage.

    Non-hour local boundaries are linearly interpolated within their hourly
    buckets. This is an hourly-resolution estimate, not fabricated zero data.
    """
    sums, states = {}, {}
    for row in rows:
        try:
            start = row["start"]
            at = (
                datetime.fromtimestamp(start, UTC) if isinstance(start, (float, int)) else instant(start)
            ) + timedelta(hours=1)
            sums[at] = number(row["sum"])
            if row.get("state") is not None:
                states[at] = number(row["state"])
        except (ValueError, TypeError, KeyError, OverflowError):
            continue
    points = tuple(Point(at, v) for at, v in sorted(sums.items()))
    output = {}
    if len(points) < 2:
        return output, None
    today = now.astimezone(tz).date()
    first = points[0].at.astimezone(tz).date()
    day = first
    while day < today:
        start, end = bounds(day, tz)
        try:
            value_at(points, start)
            value_at(points, end)
            part = clip(points, start, end)
            if any(b.at - a.at > timedelta(hours=1) for a, b in zip(part, part[1:])):
                raise ValueError("Missing hourly statistics")
            if any(b.kw < a.kw - 1e-6 for a, b in zip(part, part[1:])):
                raise ValueError("Counter correction/reset in statistics")
            amount = part[-1].kw - part[0].kw
            if amount >= 0:
                output[day.isoformat()] = amount
        except ValueError:
            pass
        day += timedelta(days=1)
    try:
        state_points = tuple(Point(at, v) for at, v in sorted(states.items()))
        midnight = bounds(today, tz)[0]
        index = bisect_right(state_points, midnight, key=lambda point: point.at) - 1
        if index < 0 or (
            state_points[index].at != midnight
            and (
                index + 1 >= len(state_points)
                or state_points[index + 1].at - state_points[index].at > timedelta(hours=1)
            )
        ):
            raise ValueError("No counter baseline at midnight")
        midnight_counter = value_at(state_points, midnight)
    except (ValueError, IndexError):
        midnight_counter = None
    return output, midnight_counter


def guard_allows(rows, start, end):
    """A configured historical guard must be known OFF for the entire day."""
    if rows is None:
        return True
    state = None
    for at, value in sorted(rows):
        if at <= start:
            state = value
        elif at < end and value != "off":
            return False
    return state == "off"


class DailyArchive:
    """Bounded raw snapshots and completed-day actuals; no corrected training data."""

    def __init__(self):
        self.forecasts = {}
        self.actuals = {}
        self.excluded = {}

    def prune(self, today, settings):
        earliest = today - timedelta(days=int(settings.daily_lookback_days))
        for data in (self.forecasts, self.actuals, self.excluded):
            for key in list(data):
                try:
                    day = date.fromisoformat(key.split(":")[0])
                    if not earliest <= day <= today + timedelta(days=7):
                        del data[key]
                except ValueError:
                    del data[key]

    def capture(self, points, now, tz, settings):
        local = now.astimezone(tz)
        if local.hour >= settings.daily_capture_hour:
            return
        for day in source_days(points, now, tz):
            lead = (day - local.date()).days
            key = f"{day.isoformat()}:{lead}"
            amount = raw_day_energy(points, day, tz)
            if amount is not None and key not in self.forecasts:
                self.forecasts[key] = {"predicted": amount, "captured_at": now.isoformat(), "origin": "live_snapshot"}

    def backfill(self, predictions, actuals, guards, now, tz, settings):
        self.actuals.update(actuals)
        for at, predicted in sorted(predictions):
            local = at.astimezone(tz)
            day = local.date()
            if day >= now.astimezone(tz).date() or local.hour >= settings.daily_capture_hour:
                continue
            key = f"{day.isoformat()}:0"
            if key not in self.forecasts:
                self.forecasts[key] = {
                    "predicted": predicted,
                    "captured_at": at.isoformat(),
                    "origin": "recorder_early_today",
                }
        for day in actuals:
            if not guard_allows(guards, *bounds(date.fromisoformat(day), tz)):
                self.excluded[day] = "Historical curtailment/fault guard on or unknown"
        self.prune(now.astimezone(tz).date(), settings)

    def calibration_rows(self, today, lead=0):
        """Expose the exact completed-day population used by the daily model."""
        rows = []
        for key, snapshot in sorted(self.forecasts.items()):
            text, saved_lead = key.split(":")
            if int(saved_lead) != lead or date.fromisoformat(text) >= today:
                continue
            predicted, actual = snapshot["predicted"], self.actuals.get(text)
            reason = self.excluded.get(text)
            if not reason and actual is None:
                reason = "Complete production history missing"
            if not reason and predicted < 0.5:
                reason = "Forecast below 0.5 kWh"
            if not reason and actual > predicted * 3:
                reason = "Production exceeds three times forecast (outlier)"
            rows.append(
                {
                    "date": text,
                    "predicted_kwh": round(predicted, 6),
                    "actual_kwh": round(actual, 6) if actual is not None else None,
                    "included": not bool(reason),
                    "reason": reason or "",
                    "captured_at": snapshot["captured_at"],
                    "origin": snapshot["origin"],
                }
            )
        return rows

    def fit(self, target_day, predicted, lead, today, settings):
        result = {
            "factor": 1.0,
            "samples": 0,
            "effective_samples": 0.0,
            "status": "Not enough comparable completed days",
            "correlation": None,
            "lead_days": lead,
        }
        if predicted is None or predicted < 0.5:
            result["status"] = "Daily forecast too small for calibration"
            return result
        support = []
        all_pairs = []
        bandwidth = max(0.5, predicted * settings.daily_similarity_fraction)
        for row in self.calibration_rows(today, lead):
            if not row["included"]:
                continue
            day = date.fromisoformat(row["date"])
            snapshot = self.forecasts[f"{row['date']}:{lead}"]
            forecast, actual = snapshot["predicted"], self.actuals[row["date"]]
            all_pairs.append((forecast, actual))
            distance = (forecast - predicted) / bandwidth
            if abs(distance) > 2:
                continue
            age = (target_day - day).days
            weight = math.exp(-0.5 * distance**2) * 2 ** (-age / settings.daily_half_life_days)
            support.append((weight, forecast, actual))
        if len(all_pairs) >= 3:
            xs, ys = zip(*all_pairs)
            xm, ym = sum(xs) / len(xs), sum(ys) / len(ys)
            xx, yy = sum((x - xm) ** 2 for x in xs), sum((y - ym) ** 2 for y in ys)
            if xx > 0 and yy > 0:
                result["correlation"] = sum((x - xm) * (y - ym) for x, y in all_pairs) / math.sqrt(xx * yy)
        mass = sum(w for w, _, _ in support)
        effective = mass**2 / sum(w**2 for w, _, _ in support) if mass > 0 else 0
        result.update(samples=len(support), effective_samples=round(effective, 2))
        if len(support) < settings.daily_min_samples or mass < settings.daily_min_samples * 0.25:
            return result
        ratio = sum(w * actual for w, _, actual in support) / sum(w * forecast for w, forecast, _ in support)
        factor = 1 + (ratio - 1) * effective / (effective + settings.daily_prior_days)
        result.update(
            factor=min(settings.daily_max_factor, max(settings.daily_min_factor, factor)),
            status="Calibrated from comparable completed days",
        )
        return result

    def dump(self):
        return {"forecasts": self.forecasts, "actuals": self.actuals, "excluded": self.excluded}

    def restore(self, saved, today, settings):
        try:
            for key, record in list(saved.get("forecasts", {}).items())[:1500]:
                text, lead = key.split(":")
                date.fromisoformat(text)
                predicted = number(record["predicted"])
                at = instant(record["captured_at"])
                if 0 <= int(lead) <= 7 and predicted >= 0 and at.date() <= today:
                    self.forecasts[key] = {
                        "predicted": predicted,
                        "captured_at": at.isoformat(),
                        "origin": str(record.get("origin", "saved"))[:40],
                    }
            for key, value in list(saved.get("actuals", {}).items())[:200]:
                date.fromisoformat(key)
                value = number(value)
                if value >= 0:
                    self.actuals[key] = value
            self.excluded = {k: str(v)[:100] for k, v in list(saved.get("excluded", {}).items())[:200]}
            self.prune(today, settings)
        except (ValueError, TypeError, KeyError, AttributeError):
            self.forecasts, self.actuals, self.excluded = {}, {}, {}
