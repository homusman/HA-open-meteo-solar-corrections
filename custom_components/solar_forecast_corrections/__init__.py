"""Locally correct each solar unit's forecast from its own production."""

import asyncio
import hashlib
from pathlib import Path

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.const import Platform
from homeassistant.setup import async_when_setup

from .const import DOMAIN
from .coordinator import SolarCoordinator

PLATFORMS = [Platform.SENSOR, Platform.SWITCH]


async def async_setup_entry(hass, entry):
    await async_register_card(hass)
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


async def async_register_card(hass):
    """Serve a versioned local card module once, shared by all solar entries."""
    if getattr(hass, "http", None) is None:
        return
    async with hass.data.setdefault(f"{DOMAIN}_card_lock", asyncio.Lock()):
        if hass.data.get(f"{DOMAIN}_card"):
            return
        directory = Path(__file__).parent / "www"

        def digest():
            return hashlib.sha256((directory / "solar-calibration-card.js").read_bytes()).hexdigest()[:12]

        version = await hass.async_add_executor_job(digest)
        url = f"/{DOMAIN}/{version}"
        await hass.http.async_register_static_paths([StaticPathConfig(url, str(directory), cache_headers=True)])

        async def register(hass, component):
            add_extra_js_url(hass, f"{url}/solar-calibration-card.js")

        async_when_setup(hass, "frontend", register)
        hass.data[f"{DOMAIN}_card"] = True
