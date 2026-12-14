"""Config flow: link an existing Magister School entry, or enter a login."""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector

from .client import MagisterAuthError, MagisterClient, normalize_school
from .const import (
    CONF_ADMIN_ONLY, CONF_PASSWORD, CONF_SCAN_INTERVAL, CONF_SCHOOL, CONF_SOURCE_ENTRY, CONF_TOTP_SECRET,
    CONF_USERNAME, DEFAULT_SCAN_INTERVAL, DOMAIN, MIN_SCAN_INTERVAL, SOURCE_DOMAIN,
)

MANUAL = "__manual__"


class MagisterArchiveConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def _test_login(self, school: str, user: str, password: str, totp: str | None) -> str | None:
        client = MagisterClient(school, user, password, totp)
        try:
            await self.hass.async_add_executor_job(client.login)
            await self.hass.async_add_executor_job(client.folders)
        except MagisterAuthError:
            return "invalid_auth"
        except Exception:  # noqa: BLE001
            return "cannot_connect"
        return None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        sources = self.hass.config_entries.async_entries(SOURCE_DOMAIN)
        if not sources:
            return await self.async_step_manual()
        errors: dict[str, str] = {}
        if user_input is not None:
            choice = user_input[CONF_SOURCE_ENTRY]
            if choice == MANUAL:
                return await self.async_step_manual()
            source = self.hass.config_entries.async_get_entry(choice)
            if source is None:
                errors["base"] = "unknown_source"
            else:
                await self.async_set_unique_id(f"source:{choice}")
                self._abort_if_unique_id_configured()
                d = source.data
                error = await self._test_login(d.get("school", ""), d.get("user", ""), d.get("pass", ""),
                                               d.get("totp_secret") or None)
                if error:
                    errors["base"] = error
                else:
                    return self.async_create_entry(title=f"Archive – {source.title}",
                                                   data={CONF_SOURCE_ENTRY: choice})
        options = [selector.SelectOptionDict(value=e.entry_id, label=e.title) for e in sources]
        options.append(selector.SelectOptionDict(value=MANUAL, label="Enter a login manually"))
        schema = vol.Schema({vol.Required(CONF_SOURCE_ENTRY, default=sources[0].entry_id):
                             selector.SelectSelector(selector.SelectSelectorConfig(options=options))})
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_manual(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            school = normalize_school(user_input[CONF_SCHOOL])
            if not school:
                errors[CONF_SCHOOL] = "invalid_school"
            else:
                await self.async_set_unique_id(f"{school}:{user_input[CONF_USERNAME].lower()}")
                self._abort_if_unique_id_configured()
                error = await self._test_login(school, user_input[CONF_USERNAME], user_input[CONF_PASSWORD],
                                               user_input.get(CONF_TOTP_SECRET) or None)
                if error:
                    errors["base"] = error
                else:
                    return self.async_create_entry(
                        title=f"Archive – {school} ({user_input[CONF_USERNAME]})",
                        data={**user_input, CONF_SCHOOL: school})
        schema = vol.Schema({
            vol.Required(CONF_SCHOOL): str,
            vol.Required(CONF_USERNAME): str,
            vol.Required(CONF_PASSWORD): selector.TextSelector(
                selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)),
            vol.Optional(CONF_TOTP_SECRET): selector.TextSelector(
                selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)),
        })
        return self.async_show_form(step_id="manual", data_schema=schema, errors=errors)

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        return self.async_abort(reason="reauth_source" if entry_data.get(CONF_SOURCE_ENTRY) else "reauth_manual")

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return MagisterArchiveOptionsFlow()


class MagisterArchiveOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        opts = self.config_entry.options
        schema = vol.Schema({
            vol.Required(CONF_SCAN_INTERVAL, default=opts.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)):
                vol.All(vol.Coerce(int), vol.Range(min=MIN_SCAN_INTERVAL, max=1440)),
            vol.Required(CONF_ADMIN_ONLY, default=opts.get(CONF_ADMIN_ONLY, False)): bool,
        })
        return self.async_show_form(step_id="init", data_schema=schema)
