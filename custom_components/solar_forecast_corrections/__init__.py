"""Locally correct each solar unit's forecast from its own production."""

from homeassistant.const import Platform

from .coordinator import SolarCoordinator

PLATFORMS = [Platform.SENSOR, Platform.SWITCH]


async def async_setup_entry(hass, entry):
    coordinator = SolarCoordinator(hass, entry)
    entry.runtime_data = coordinator
    await coordinator.async_load()
    await coordinator.async_refresh()
    coordinator.async_subscribe()
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_options_updated(hass, entry):
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass, entry):
    if await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.async_stop()
        return True
    return False
