"""Magister Archive: searchable archive of Magister messages and attachments."""
from __future__ import annotations

import logging
from pathlib import Path

import voluptuous as vol

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .archive import Archive
from .client import MagisterClient
from .const import (
    CARD_FILENAME, CARD_URL, CONF_PASSWORD, CONF_SCAN_INTERVAL, CONF_SCHOOL, CONF_SOURCE_ENTRY,
    CONF_TOTP_SECRET, CONF_USERNAME, DEFAULT_SCAN_INTERVAL, DOMAIN, SERVICE_REINDEX, SERVICE_SYNC,
    SOURCE_DOMAIN, VERSION,
)
from .coordinator import ArchiveCoordinator
from .http import register_views

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the HTTP API, the card and the services once."""
    domain_data = hass.data.setdefault(DOMAIN, {})
    register_views(hass)
    card = Path(__file__).parent / "www" / CARD_FILENAME
    await hass.http.async_register_static_paths([StaticPathConfig(CARD_URL, str(card), False)])
    add_extra_js_url(hass, f"{CARD_URL}?v={VERSION}")
    domain_data["_ready"] = True

    async def _sync(call: ServiceCall) -> None:
        for key, coordinator in list(hass.data.get(DOMAIN, {}).items()):
            if not key.startswith("_"):
                await coordinator.async_request_refresh()

    async def _reindex(call: ServiceCall) -> None:
        for key, coordinator in list(hass.data.get(DOMAIN, {}).items()):
            if not key.startswith("_"):
                await hass.async_add_executor_job(coordinator.archive.reindex_attachments)
                await coordinator.async_request_refresh()

    hass.services.async_register(DOMAIN, SERVICE_SYNC, _sync, schema=vol.Schema({}))
    hass.services.async_register(DOMAIN, SERVICE_REINDEX, _reindex, schema=vol.Schema({}))
    return True


def _credentials(hass: HomeAssistant, entry: ConfigEntry) -> tuple[str, str, str, str | None]:
    """Use the login of a Magister School entry when linked, so a password change is followed."""
    source_id = entry.data.get(CONF_SOURCE_ENTRY)
    if source_id:
        source = hass.config_entries.async_get_entry(source_id)
        if source is None or source.domain != SOURCE_DOMAIN:
            raise ConfigEntryAuthFailed("The linked Magister School entry no longer exists")
        data = source.data
        return (data.get("school", ""), data.get("user", ""), data.get("pass", ""),
                data.get("totp_secret") or None)
    return (entry.data[CONF_SCHOOL], entry.data[CONF_USERNAME], entry.data[CONF_PASSWORD],
            entry.data.get(CONF_TOTP_SECRET) or None)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    school, username, password, totp = _credentials(hass, entry)
    client = MagisterClient(school, username, password, totp)
    archive = await hass.async_add_executor_job(Archive, hass.config.path(DOMAIN, entry.entry_id))
    interval = int(entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
    coordinator = ArchiveCoordinator(hass, entry, client, archive, interval)
    try:
        await coordinator.async_config_entry_first_refresh()
    except ConfigEntryNotReady:
        raise
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_options_updated))
    return True


async def _options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    return ok


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Keep the archive on disk: removing the entry must never delete the history silently."""
    _LOGGER.info("Magister Archive entry removed; data kept in %s", hass.config.path(DOMAIN, entry.entry_id))
