"""Independent, causal solar correction. No Home Assistant or network access."""

import math
from bisect import bisect_right
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone

UTC = timezone.utc
RANGES = {
    "fall_minutes": (1, 120),
    "rise_minutes": (1, 240),
    "projection_hours": (0.25, 6),
    "bias_expiry_minutes": (5, 240),
    "minimum_forecast_kw": (0.01, 5),
    "deadband_kw": (0, 2),
    "minimum_factor": (0, 1),
    "maximum_factor": (1, 3),
    "capacity_kw": (0, 1000),
    "forecast_hours": (1, 72),
    "max_production_age_minutes": (1, 60),
    "max_forecast_age_minutes": (5, 1440),
    "max_sample_gap_minutes": (1, 30),
    "max_forecast_gap_minutes": (15, 180),
    "open_meteo_offset_minutes": (-60, 60),
    "daily_lookback_days": (7, 180),
    "daily_min_samples": (3, 30),
    "daily_prior_days": (0, 30),
    "daily_similarity_fraction": (0.1, 1),
    "daily_half_life_days": (3, 90),
    "daily_min_factor": (0.1, 1),
    "daily_max_factor": (1, 2),
    "daily_capture_hour": (1, 8),
}


@dataclass(frozen=True)
class Settings:
    """Operator settings; time constants are e-folding times."""

    enabled: bool = True
    learning_enabled: bool = True
    daily_enabled: bool = False
    fall_minutes: float = 10
    rise_minutes: float = 30
    projection_hours: float = 3
    bias_expiry_minutes: float = 60
    minimum_forecast_kw: float = 0.2
    deadband_kw: float = 0.1
    minimum_factor: float = 0.05
    maximum_factor: float = 1.25
    capacity_kw: float = 0
    forecast_hours: float = 48
    max_production_age_minutes: float = 5
    max_forecast_age_minutes: float = 120
    max_sample_gap_minutes: float = 5
    max_forecast_gap_minutes: float = 90
    open_meteo_offset_minutes: float = 15
    daily_lookback_days: float = 60
    daily_min_samples: float = 5
    daily_prior_days: float = 3
    daily_similarity_fraction: float = 0.3
    daily_half_life_days: float = 30
    daily_min_factor: float = 0.25
    daily_max_factor: float = 1.1
    daily_capture_hour: float = 4

    @classmethod
    def from_options(cls, options):
        values = asdict(cls())
        for key in values:
            if key not in options:
                continue
            if key in ("enabled", "learning_enabled", "daily_enabled"):
                if not isinstance(options[key], bool):
                    raise ValueError(f"Invalid {key}")
                values[key] = options[key]
            else:
                value = number(options[key])
                low, high = RANGES[key]
                if key in ("daily_capture_hour", "daily_min_samples", "daily_lookback_days") and not value.is_integer():
                    raise ValueError(f"{key} must be a whole number")
                if not low <= value <= high:
                    raise ValueError(f"Invalid {key}")
                values[key] = value
        return cls(**values)


def number(value):
    """Reject non-numeric and non-finite telemetry, including booleans."""
    if isinstance(value, bool):
        raise ValueError("A numeric reading is required")
    value = float(value)
    if not math.isfinite(value):
        raise ValueError("A finite reading is required")
    return value


def instant(value):
    """Use offset-aware instants so DST and remote browser time zones are harmless."""
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Forecast timestamps must include a UTC offset")
    return parsed.astimezone(UTC)


def power_kw(value, unit):
    if unit not in ("W", "kW"):
        raise ValueError("Production/forecast power must use W or kW")
    value = number(value) / (1000 if unit == "W" else 1)
    if value < 0:
        raise ValueError("Production/forecast power cannot be negative")
    return value


@dataclass(frozen=True, order=True)
class Point:
    at: datetime
    kw: float


def parse_forecast(attributes, settings):
    """Read Open-Meteo watts or a linear HAEO-format power forecast.

    Watts keys receive the same configurable +15 minute alignment as the HAEO
    Open-Meteo adapter. Already-normalised forecast points are never shifted.
    """
    if attributes.get("solar_forecast_corrections"):
        raise ValueError("A corrected output cannot be its own upstream forecast")
    watts = attributes.get("watts")
    if isinstance(watts, Mapping) and watts:
        if len(watts) > 4096:
            raise ValueError("Forecast contains too many points")
        offset = timedelta(minutes=settings.open_meteo_offset_minutes)
        pairs = [(instant(at) + offset, power_kw(value, "W")) for at, value in watts.items()]
    else:
        forecast = attributes.get("forecast")
        if not isinstance(forecast, (list, tuple)) or not 2 <= len(forecast) <= 4096:
            raise ValueError("Choose forecast sensors with watts or forecast attributes")
        if attributes.get("interpolation_mode", "linear") != "linear":
            raise ValueError("Only instantaneous, linear power forecasts are supported")
        pairs = [(instant(p["time"]), power_kw(p["value"], attributes.get("unit_of_measurement"))) for p in forecast]
    points = {}
    for at, value in pairs:
        if at in points and abs(points[at] - value) > 1e-6:
            raise ValueError("Conflicting forecast points at the same time")
        points[at] = value
    return tuple(Point(at, value) for at, value in sorted(points.items()))


def merge_forecasts(forecasts):
    points = {}
    for forecast in forecasts:
        for point in forecast:
            if point.at in points and abs(points[point.at] - point.kw) > 1e-6:
                raise ValueError("Overlapping source forecasts disagree; use one solar unit only")
            points[point.at] = point.kw
    if len(points) > 4096:
        raise ValueError("Combined forecast contains too many points")
    return tuple(Point(at, kw) for at, kw in sorted(points.items()))


def value_at(points, at):
    index = bisect_right(points, at, key=lambda point: point.at) - 1
    if index < 0 or at > points[-1].at:
        raise ValueError("Forecast does not cover the requested time")
    left = points[index]
    if left.at == at:
        return left.kw
    right = points[index + 1]
    share = (at - left.at).total_seconds() / (right.at - left.at).total_seconds()
    return left.kw + share * (right.kw - left.kw)


def validate_coverage(points, now, settings):
    end = now + timedelta(hours=settings.forecast_hours)
    if len(points) < 2:
        raise ValueError("Forecast needs at least two points")
    # A zero at the first instant may cover the preceding alignment offset at
    # midnight. Never infer daytime output or an unprovided future day.
    if now < points[0].at and points[0].kw == 0 and points[0].at - now <= timedelta(minutes=15):
        points = (Point(now, 0), *points)
    if points[0].at > now or points[-1].at < end:
        raise ValueError("Forecast does not cover the configured horizon; add tomorrow/later-day sources or shorten it")
    relevant = [(left, right) for left, right in zip(points, points[1:]) if right.at > now and left.at < end]
    if any((right.at - left.at).total_seconds() > settings.max_forecast_gap_minutes * 60 for left, right in relevant):
        raise ValueError("Forecast has a gap inside the configured horizon")
    return points


class Learner:
    """A time-weighted ratio learned only from the previous valid observation.

    New readings are not applied retroactively to elapsed time. Missing,
    blocked or night-time observations break the evidence chain. A saved bias
    has a finite lifetime, and prior samples never survive a restart.
    """

    def __init__(self):
        self.bias = 1.0
        self.learned_at = None
        self.previous = None
        self.evidence_seconds = 0.0

    def factor(self, now, settings):
        if self.learned_at is None:
            return 1.0
        age = max(0, (now - self.learned_at).total_seconds())
        weight = max(0, 1 - age / (settings.bias_expiry_minutes * 60))
        return 1 + (self.bias - 1) * weight

    def observe(self, now, expected_kw, actual_kw, eligible, settings):
        if not eligible or expected_kw < settings.minimum_forecast_kw:
            self.previous = None
            return False
        ratio = actual_kw / expected_kw
        if abs(actual_kw - expected_kw) <= settings.deadband_kw:
            ratio = 1.0
        ratio = min(settings.maximum_factor, max(settings.minimum_factor, ratio))
        previous = self.previous
        self.previous = (now, ratio)
        if previous is None:
            return False
        elapsed = (now - previous[0]).total_seconds()
        if not 0 < elapsed <= settings.max_sample_gap_minutes * 60:
            return False
        base = self.factor(previous[0], settings)
        target = previous[1]
        tau = settings.fall_minutes if target < base else settings.rise_minutes
        self.bias = min(
            settings.maximum_factor,
            max(settings.minimum_factor, base + (target - base) * -math.expm1(-elapsed / (tau * 60))),
        )
        self.learned_at = now
        self.evidence_seconds = min(86400.0, self.evidence_seconds + elapsed)
        return True

    def dump(self):
        return {
            "bias": self.bias,
            "learned_at": self.learned_at.isoformat() if self.learned_at else None,
            "evidence_seconds": self.evidence_seconds,
        }

    def restore(self, saved, now, settings):
        try:
            bias = number(saved["bias"])
            at = instant(saved["learned_at"])
            age = (now - at).total_seconds()
            if (
                settings.minimum_factor <= bias <= settings.maximum_factor
                and 0 <= age <= settings.bias_expiry_minutes * 60
            ):
                self.bias, self.learned_at = bias, at
                self.evidence_seconds = max(0, min(86400, number(saved.get("evidence_seconds", 0))))
        except (ValueError, TypeError, KeyError):
            return


def corrected_forecast(points, now, factor, settings, daily_factor_at=None):
    """Bound output size and preserve raw knots and the weather curve's shape."""
    end = now + timedelta(hours=settings.forecast_hours)
    times = {now, end, *[p.at for p in points if now < p.at < end]}
    at = now
    while at < end:
        times.add(at)
        at += timedelta(minutes=15)
    times.add(min(end, now + timedelta(hours=settings.projection_hours)))
    if len(times) > 1024:
        raise ValueError("Forecast output would contain too many points")
    raw, corrected = [], []
    for at in sorted(times):
        value = value_at(points, at)
        lead_hours = (at - now).total_seconds() / 3600
        weight = max(0, 1 - lead_hours / settings.projection_hours) if settings.enabled else 0
        daily_factor = daily_factor_at(at) if daily_factor_at and settings.daily_enabled and settings.enabled else 1.0
        adjusted = value * daily_factor * (1 + (factor - 1) * weight)
        if settings.capacity_kw > 0:
            adjusted = min(adjusted, settings.capacity_kw)
        # Disabled means a true pass-through, including a configured output cap.
        if not settings.enabled:
            adjusted = value
        raw.append(Point(at, value))
        corrected.append(Point(at, max(0, adjusted)))
    return tuple(raw), tuple(corrected)


def energy(points):
    return sum((a.kw + b.kw) / 2 * (b.at - a.at).total_seconds() / 3600 for a, b in zip(points, points[1:]))
