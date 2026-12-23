"""Normalised live forecasts and compact diagnostics for HAEO."""

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.helpers.entity import DeviceInfo, EntityCategory
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .model import energy


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities(
        SolarSensor(entry.runtime_data, entry, kind)
        for kind in ("corrected", "raw", "factor", "status", "energy", "daily_factor", "daily_status")
    )
    created = set()

    def add_daily():
        data = entry.runtime_data.data
        if data:
            for offset in data.daily:
                if offset not in created:
                    created.add(offset)
                    async_add_entities([DailyEnergySensor(entry.runtime_data, entry, offset)])

    add_daily()
    entry.async_on_unload(entry.runtime_data.async_add_listener(add_daily))


class SolarSensor(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True
    _unrecorded_attributes = frozenset({"forecast", "calibration_points"})

    def __init__(self, coordinator, entry, kind):
        super().__init__(coordinator)
        self.kind = kind
        self._attr_unique_id = f"{entry.entry_id}_{kind}"
        self._attr_translation_key = kind
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Homusman",
            model="Solar Forecast Corrections",
        )
        if kind in ("raw", "factor", "status", "energy", "daily_factor", "daily_status"):
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
        if kind in ("corrected", "raw"):
            self._attr_native_unit_of_measurement = "kW"
            self._attr_device_class = SensorDeviceClass.POWER
            self._attr_state_class = SensorStateClass.MEASUREMENT
            self._attr_suggested_display_precision = 3
        elif kind == "energy":
            self._attr_native_unit_of_measurement = "kWh"
            self._attr_device_class = SensorDeviceClass.ENERGY
            self._attr_suggested_display_precision = 2
        elif kind in ("factor", "daily_factor"):
            self._attr_state_class = SensorStateClass.MEASUREMENT
            self._attr_suggested_display_precision = 3

    @property
    def available(self):
        return self.kind in ("status", "daily_status") or bool(
            self.coordinator.last_update_success and self.coordinator.data and self.coordinator.data.raw
        )

    @property
    def native_value(self):
        data = self.coordinator.data
        if self.kind == "status":
            return data.status if data else "Waiting for forecast"
        if self.kind == "daily_status":
            if not self.coordinator.settings.daily_enabled:
                return "Disabled; collecting eligible daily evidence"
            if data and not data.diagnostics.get("daily_energy_input_configured"):
                return "Select a production energy counter in Configure"
            if not data or not data.daily_models:
                return "Waiting for daily forecast coverage"
            return next(iter(data.daily_models.values()))["status"][:255]
        if not self.available:
            return None
        if self.kind in ("corrected", "raw"):
            return getattr(data, self.kind)[0].kw
        if self.kind == "energy":
            return energy(data.corrected)
        if self.kind == "daily_factor":
            return data.diagnostics.get("daily_multiplier_today", 1)
        return data.diagnostics.get("combined_multiplier_now", data.factor)

    @property
    def extra_state_attributes(self):
        data = self.coordinator.data
        if data is None:
            return {}
        attrs = {"solar_forecast_corrections": DOMAIN, **(data.diagnostics or {})}
        if self.kind == "daily_status":
            attrs["models"] = data.daily_models
            today = dt_util.now().astimezone(dt_util.get_time_zone(self.hass.config.time_zone)).date()
            attrs["calibration_data_version"] = 1
            attrs["calibration_points"] = self.coordinator.archive.calibration_rows(today)
            attrs["calibration_capture_hour"] = self.coordinator.settings.daily_capture_hour
            attrs["calibration_lookback_days"] = self.coordinator.settings.daily_lookback_days
        if self.kind == "energy" and data.raw:
            attrs.update(
                horizon_start=data.raw[0].at.isoformat(),
                horizon_end=data.raw[-1].at.isoformat(),
                basis="rolling_forecast_horizon",
            )
        if self.kind in ("raw", "corrected") and data.raw:
            points = getattr(data, self.kind)
            attrs.update(
                forecast=[{"time": point.at.isoformat(), "value": round(point.kw, 6)} for point in points],
                forecast_end=points[-1].at.isoformat(),
                interpolation_mode="linear",
            )
        return attrs


class DailyEnergySensor(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True
    _attr_native_unit_of_measurement = "kWh"
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_suggested_display_precision = 2

    def __init__(self, coordinator, entry, offset):
        super().__init__(coordinator)
        self.offset = offset
        self._attr_unique_id = f"{entry.entry_id}_day_{offset}"
        self._attr_name = (
            "Corrected energy today"
            if offset == 0
            else "Corrected energy tomorrow"
            if offset == 1
            else f"Corrected energy in {offset} days"
        )
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}}

    @property
    def available(self):
        return bool(
            self.coordinator.last_update_success
            and self.coordinator.data
            and self.coordinator.data.daily.get(self.offset, {}).get("corrected_energy_kwh") is not None
        )

    @property
    def native_value(self):
        return self.coordinator.data.daily[self.offset]["corrected_energy_kwh"] if self.available else None

    @property
    def extra_state_attributes(self):
        data = self.coordinator.data
        return {"solar_forecast_corrections": DOMAIN, **(data.daily.get(self.offset, {}) if data else {})}
