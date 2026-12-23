"""Persistent operator bypass and learning-pause controls."""

from homeassistant.components.switch import SwitchEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities(
        SolarSwitch(entry.runtime_data, entry, key) for key in ("enabled", "learning_enabled", "daily_enabled")
    )


class SolarSwitch(CoordinatorEntity, SwitchEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator, entry, key):
        super().__init__(coordinator)
        self.entry, self.key = entry, key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}}

    @property
    def available(self):
        return True

    @property
    def is_on(self):
        return getattr(self.coordinator.settings, self.key)

    async def _set(self, value):
        self.hass.config_entries.async_update_entry(self.entry, options={**self.entry.options, self.key: value})

    async def async_turn_on(self, **kwargs):
        await self._set(True)

    async def async_turn_off(self, **kwargs):
        await self._set(False)
