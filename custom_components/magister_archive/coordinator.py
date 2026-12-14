"""Coordinator: periodically copies new Magister messages and attachments into the archive."""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .archive import Archive, extract_text, utc_now
from .client import MagisterAuthError, MagisterClient
from .const import DOMAIN, MAX_ATTACHMENT_BYTES, MAX_MESSAGES_PER_FOLDER

_LOGGER = logging.getLogger(__name__)


class ArchiveCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Keeps one archive in sync with one Magister account."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: MagisterClient,
                 archive: Archive, interval_minutes: int) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=f"{DOMAIN} {entry.title}",
                         update_interval=timedelta(minutes=interval_minutes))
        self.client = client
        self.archive = archive

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            new = await self.hass.async_add_executor_job(self._sync)
        except MagisterAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except Exception as err:  # noqa: BLE001
            raise UpdateFailed(f"Magister sync failed: {err}") from err
        stats = await self.hass.async_add_executor_job(self.archive.stats)
        stats["new_in_last_sync"] = new
        return stats

    def _sync(self) -> int:
        known = self.archive.known_ids()
        present: set[int] = set()
        new = 0
        for folder in self.client.folders():
            folder_name = folder.get("naam") or str(folder.get("id"))
            for item in self.client.messages(folder["id"], MAX_MESSAGES_PER_FOLDER):
                message_id = int(item["id"])
                present.add(message_id)
                if message_id in known:
                    self.archive.update_flags(message_id, bool(item.get("isGelezen")), folder_name)
                    continue
                self._store(item, folder_name)
                new += 1
        self.archive.mark_removed(present)
        self.archive.set_meta("last_sync", utc_now())
        if new:
            _LOGGER.info("Magister Archive: %s new message(s) stored", new)
        return new

    def _store(self, item: dict[str, Any], folder_name: str) -> None:
        detail = self.client.message(item["id"])
        attachments: list[dict[str, Any]] = []
        if detail.get("heeftBijlagen") or item.get("heeftBijlagen"):
            for att in self.client.attachments(item["id"]):
                att_id = int(att["id"])
                name = att.get("naam") or f"attachment-{att_id}"
                href = ((att.get("links") or {}).get("download") or {}).get("href")
                file_name, text, method = None, "", "not-downloaded"
                if href and (att.get("grootte") or 0) <= MAX_ATTACHMENT_BYTES:
                    try:
                        file_name = self.archive.save_file(att_id, name, self.client.download(href))
                        text, method = extract_text(
                            f"{self.archive.files_dir}/{file_name}", name, att.get("contentType"))
                    except Exception as err:  # noqa: BLE001 - keep the message, retry is manual
                        _LOGGER.warning("Could not download attachment %s: %s", name, err)
                attachments.append({"id": att_id, "name": name, "content_type": att.get("contentType"),
                                    "size": att.get("grootte"), "file": file_name, "method": method,
                                    "text": text})
        recipients = [
            r.get("weergavenaam") or r.get("naam") or ""
            for r in (detail.get("ontvangers") or []) if isinstance(r, dict)
        ]
        self.archive.add_message({
            "id": int(item["id"]),
            "subject": detail.get("onderwerp") or item.get("onderwerp") or "",
            "sender": self.client.sender_name(detail) or self.client.sender_name(item),
            "recipients": ", ".join(r for r in recipients if r)[:1000],
            "sent_at": detail.get("verzondenOp") or item.get("verzondenOp") or "",
            "folder": folder_name,
            "is_read": bool(item.get("isGelezen")),
            "priority": bool(detail.get("heeftPrioriteit")),
            "body_html": detail.get("inhoud") or "",
            "body_text": self.client.html_to_text(detail.get("inhoud") or ""),
        }, attachments)
