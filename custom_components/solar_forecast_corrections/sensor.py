"""Normalised live forecasts and compact diagnostics for HAEO."""

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.helpers.entity import DeviceInfo, EntityCategory
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .model import energy


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities(
        SolarSensor(entry.runtime_data, entry, kind) for kind in ("corrected", "raw", "factor", "status", "energy")
    )


class SolarSensor(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True
    _unrecorded_attributes = frozenset({"forecast"})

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
        if kind in ("raw", "factor", "status", "energy"):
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
        elif kind == "factor":
            self._attr_suggested_display_precision = 3

    @property
    def available(self):
        return self.kind == "status" or bool(
            self.coordinator.last_update_success and self.coordinator.data and self.coordinator.data.raw
        )

    @property
    def native_value(self):
        data = self.coordinator.data
        if self.kind == "status":
            return data.status if data else "Waiting for forecast"
        if not self.available:
            return None
        if self.kind in ("corrected", "raw"):
            return getattr(data, self.kind)[0].kw
        if self.kind == "energy":
            return energy(data.corrected)
        return data.factor

    @property
    def extra_state_attributes(self):
        data = self.coordinator.data
        if data is None:
            return {}
        attrs = {"solar_forecast_corrections": DOMAIN, **(data.diagnostics or {})}
        if self.kind in ("raw", "corrected") and data.raw:
            points = getattr(data, self.kind)
            attrs.update(
                forecast=[{"time": point.at.isoformat(), "value": round(point.kw, 6)} for point in points],
                forecast_end=points[-1].at.isoformat(),
                interpolation_mode="linear",
            )
        return attrs
