"""Authenticated HTTP API used by the Lovelace card."""
from __future__ import annotations

from typing import Any
import re
import unicodedata
from urllib.parse import quote

from aiohttp import web

from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant

from .const import CONF_ADMIN_ONLY, DOMAIN


SAFE_INLINE_TYPES = {
    "application/pdf", "image/jpeg", "image/png", "image/gif", "image/webp", "image/bmp", "text/plain",
}


def _coordinators(hass: HomeAssistant) -> dict[str, Any]:
    return {k: v for k, v in hass.data.get(DOMAIN, {}).items() if not k.startswith("_")}


def _allowed(request: web.Request, coordinator: Any) -> bool:
    user = request.get("hass_user")
    if coordinator.config_entry.options.get(CONF_ADMIN_ONLY, False):
        return bool(user and user.is_admin)
    return True


class _Base(HomeAssistantView):
    requires_auth = True

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    def _get(self, request: web.Request, entry_id: str) -> Any:
        coordinator = _coordinators(self.hass).get(entry_id)
        if coordinator is None:
            raise web.HTTPNotFound()
        if not _allowed(request, coordinator):
            raise web.HTTPForbidden()
        return coordinator


class ArchivesView(_Base):
    """List archives (one per configured account)."""

    url = "/api/magister_archive/archives"
    name = "api:magister_archive:archives"

    async def get(self, request: web.Request) -> web.Response:
        result = []
        for entry_id, coordinator in _coordinators(self.hass).items():
            if _allowed(request, coordinator):
                result.append({"entry_id": entry_id, "title": coordinator.config_entry.title,
                               "stats": coordinator.data or {}})
        return self.json(result)


class SearchView(_Base):
    """Full-text search; an empty query lists the newest messages."""

    url = "/api/magister_archive/search/{entry_id}"
    name = "api:magister_archive:search"

    async def get(self, request: web.Request, entry_id: str) -> web.Response:
        coordinator = self._get(request, entry_id)
        q = request.query.get("q", "")
        scope = request.query.get("scope", "all")
        try:
            limit = int(request.query.get("limit", "50"))
            offset = int(request.query.get("offset", "0"))
        except ValueError:
            raise web.HTTPBadRequest() from None
        data = await self.hass.async_add_executor_job(coordinator.archive.search, q, scope, limit, offset)
        return self.json(data)


class MessageView(_Base):
    url = "/api/magister_archive/message/{entry_id}/{message_id}"
    name = "api:magister_archive:message"

    async def get(self, request: web.Request, entry_id: str, message_id: str) -> web.Response:
        coordinator = self._get(request, entry_id)
        if not message_id.isdigit():
            raise web.HTTPBadRequest()
        data = await self.hass.async_add_executor_job(coordinator.archive.message, int(message_id))
        if data is None:
            raise web.HTTPNotFound()
        return self.json(data)


class AttachmentView(_Base):
    """Serves a stored attachment. The card opens it through a signed path (authSig)."""

    url = "/api/magister_archive/attachment/{entry_id}/{attachment_id}"
    # The trailing file name is ignored by the server; it gives Android apps and download
    # managers a proper file name instead of the numeric id.
    extra_urls = ["/api/magister_archive/attachment/{entry_id}/{attachment_id}/{filename}"]
    name = "api:magister_archive:attachment"

    async def get(self, request: web.Request, entry_id: str, attachment_id: str,
                  filename: str | None = None) -> web.StreamResponse:
        coordinator = self._get(request, entry_id)
        if not attachment_id.isdigit():
            raise web.HTTPBadRequest()
        found = await self.hass.async_add_executor_job(coordinator.archive.attachment, int(attachment_id))
        if found is None:
            raise web.HTTPNotFound()
        path, name, content_type = found
        ctype = (content_type or "").split(";")[0].strip().lower()
        safe_inline = ctype in SAFE_INLINE_TYPES
        if not safe_inline:
            # Never let HTML, SVG or scripts render on the Home Assistant origin.
            content_type = "application/octet-stream"
        disposition = "inline" if safe_inline and not request.query.get("download") else "attachment"
        return web.FileResponse(path, headers={
            "Content-Type": content_type,
            "Content-Disposition": _content_disposition(disposition, name),
            "Cache-Control": "private, max-age=300",
            "X-Content-Type-Options": "nosniff",
        })


def _content_disposition(disposition: str, name: str) -> str:
    """Plain filename= for clients such as Android's URLUtil, filename*= for full UTF-8 names."""
    ascii_name = re.sub(r'[^A-Za-z0-9._ ()-]+', "_", unicodedata.normalize("NFKD", name or "attachment")
                        .encode("ascii", "ignore").decode()).strip() or "attachment"
    return f'{disposition}; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(name or "attachment")}'


def register_views(hass: HomeAssistant) -> None:
    for view in (ArchivesView, SearchView, MessageView, AttachmentView):
        hass.http.register_view(view(hass))
