"""Configure each solar unit's own sources and correction parameters."""

from dataclasses import asdict

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import selector

from .const import ACTUAL, BLOCK, DOMAIN, FORECASTS
from .coordinator import resolve_inputs
from .model import RANGES, Settings, parse_forecast, power_kw


def inputs_schema(values=None):
    values = values or {}
    return vol.Schema(
        {
            vol.Required("name", default=values.get("name", "Solar unit")): str,
            vol.Required(FORECASTS, default=values.get(FORECASTS, vol.UNDEFINED)): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="sensor", multiple=True)
            ),
            vol.Required(ACTUAL, default=values.get(ACTUAL, vol.UNDEFINED)): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="sensor")
            ),
            vol.Optional(BLOCK, description={"suggested_value": values.get(BLOCK)}): selector.EntitySelector(
                selector.EntitySelectorConfig(domain=["binary_sensor", "input_boolean", "switch"])
            ),
        }
    )


def settings_schema(values=None):
    values = {**asdict(Settings()), **(values or {})}
    fields = {
        vol.Required(key, default=values[key]): selector.BooleanSelector() for key in ("enabled", "learning_enabled")
    }
    for key, (minimum, maximum) in RANGES.items():
        fields[vol.Required(key, default=values[key])] = selector.NumberSelector(
            selector.NumberSelectorConfig(min=minimum, max=maximum, step="any", mode=selector.NumberSelectorMode.BOX)
        )
    return vol.Schema(fields)


def validate_inputs(hass, values):
    sources = list(dict.fromkeys(values[FORECASTS]))
    if not 1 <= len(sources) <= 8 or values[ACTUAL] in sources:
        raise ValueError("Choose one unit's forecast and a separate production sensor")
    registry = er.async_get(hass)
    identities = {}
    for entity_id in [*sources, values[ACTUAL], *([values[BLOCK]] if values.get(BLOCK) else [])]:
        entity = registry.async_get(entity_id)
        state = hass.states.get(entity_id)
        if entity and entity.platform == DOMAIN:
            raise ValueError("Corrected outputs cannot be used as inputs")
        if entity:
            identities[entity_id] = entity.id
        # Offline inputs may be configured; entities expose waiting status until
        # their data returns. Validate available shape/units before saving.
        if state and state.state not in ("unavailable", "unknown"):
            if state.attributes.get("solar_forecast_corrections"):
                raise ValueError("Corrected outputs cannot be used as inputs")
            if entity_id in sources:
                parse_forecast(state.attributes, Settings())
            elif entity_id == values[ACTUAL]:
                power_kw(state.state, state.attributes.get("unit_of_measurement"))
    data = {
        "name": values["name"],
        FORECASTS: sources,
        ACTUAL: values[ACTUAL],
        BLOCK: values.get(BLOCK),
        "registry_ids": identities,
    }
    return data, identities.get(values[ACTUAL], values[ACTUAL])


class SolarConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None:
            try:
                self._inputs, identity = validate_inputs(self.hass, user_input)
            except (ValueError, TypeError, KeyError, OverflowError):
                errors["base"] = "invalid_inputs"
            else:
                await self.async_set_unique_id(identity)
                self._abort_if_unique_id_configured()
                return await self.async_step_parameters()
        return self.async_show_form(step_id="user", data_schema=inputs_schema(user_input), errors=errors)

    async def async_step_parameters(self, user_input=None):
        errors = {}
        if user_input is not None:
            try:
                settings = Settings.from_options(user_input)
            except (ValueError, TypeError, OverflowError):
                errors["base"] = "invalid_settings"
            else:
                return self.async_create_entry(title=self._inputs["name"], data=self._inputs, options=asdict(settings))
        return self.async_show_form(step_id="parameters", data_schema=settings_schema(user_input), errors=errors)

    async def async_step_reconfigure(self, user_input=None):
        entry = self._get_reconfigure_entry()
        errors = {}
        if user_input is not None:
            try:
                data, identity = validate_inputs(self.hass, user_input)
                if any(
                    other.entry_id != entry.entry_id and other.unique_id == identity
                    for other in self._async_current_entries()
                ):
                    raise ValueError("Production source already configured")
            except (ValueError, TypeError, KeyError, OverflowError):
                errors["base"] = "invalid_inputs"
            else:
                return self.async_update_reload_and_abort(entry, unique_id=identity, title=data["name"], data=data)
        values = user_input or {**entry.data, **resolve_inputs(self.hass, entry)}
        return self.async_show_form(step_id="reconfigure", data_schema=inputs_schema(values), errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return SolarOptionsFlow()


class SolarOptionsFlow(config_entries.OptionsFlow):
    async def async_step_init(self, user_input=None):
        errors = {}
        if user_input is not None:
            try:
                settings = Settings.from_options(user_input)
            except (ValueError, TypeError, OverflowError):
                errors["base"] = "invalid_settings"
            else:
                return self.async_create_entry(title="", data=asdict(settings))
        return self.async_show_form(
            step_id="init", data_schema=settings_schema(user_input or dict(self.config_entry.options)), errors=errors
        )
