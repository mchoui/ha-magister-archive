"""One sensor per archive: number of stored messages, with sync details as attributes."""
from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, VERSION
from .coordinator import ArchiveCoordinator


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([ArchiveSensor(hass.data[DOMAIN][entry.entry_id], entry)])


class ArchiveSensor(CoordinatorEntity[ArchiveCoordinator], SensorEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "messages"
    _attr_icon = "mdi:email-search-outline"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: ArchiveCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_messages"
        self.entity_id = f"sensor.magister_archive_{entry.entry_id[-6:].lower()}_messages"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, name=entry.title, manufacturer="Magister Archive",
            model="Message archive", sw_version=VERSION, entry_type=DeviceEntryType.SERVICE)
        self._entry_id = entry.entry_id

    @property
    def native_value(self) -> int | None:
        return (self.coordinator.data or {}).get("messages")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data or {}
        return {
            "entry_id": self._entry_id,
            "unread": data.get("unread"),
            "attachments": data.get("attachments"),
            "attachments_with_text": data.get("attachments_with_text"),
            "last_sync": data.get("last_sync"),
            "new_in_last_sync": data.get("new_in_last_sync"),
            "last_message": data.get("last_message"),
        }
