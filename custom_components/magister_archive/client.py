"""Blocking Magister client used from the executor.

Login and request handling come from the bundled ``magister_lib`` module, which is the
MIT-licensed script of the Magister School integration (OdynBrouwer), itself based on
nlitsme/magister-tool. This module only adds message details and attachment downloads.
"""
from __future__ import annotations

import argparse
import base64
import json
import re
import time
import urllib.error
import urllib.request
from typing import Any

from . import magister_lib as M

DEFAULT_AUTHCODE = "00000000000000000000000000000000"
_SCHOOL_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")


class MagisterAuthError(Exception):
    """Login was rejected."""


def normalize_school(value: str | None) -> str | None:
    """Turn 'Trevianum', 'trevianum.magister.net' or a URL into 'trevianum'."""
    if not value:
        return None
    school = str(value).strip().lower().split("://", 1)[-1]
    school = school.split("/", 1)[0].split("?", 1)[0]
    if school.endswith(".magister.net"):
        school = school[: -len(".magister.net")]
    return school if _SCHOOL_RE.match(school) else None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # noqa: D102
        return None


class MagisterClient:
    """Small wrapper around the Magister object with token reuse and re-login."""

    def __init__(self, school: str, username: str, password: str, totp_secret: str | None) -> None:
        self.school = normalize_school(school) or school
        self.username = username
        self.password = password
        self.totp_secret = totp_secret or None
        self._mg: M.Magister | None = None
        self._expires = 0.0

    # ----- session -----
    def _new(self) -> M.Magister:
        args = argparse.Namespace(
            debug=False, json=True, verbose=False, dump_raw=None,
            xsrftoken=None, accesstoken=None,
            magisterserver="accounts.magister.net",
            schoolserver=f"{self.school}.magister.net",
            authcode=DEFAULT_AUTHCODE,
            totp_secret=self.totp_secret,
            username=self.username, password=self.password,
        )
        return M.Magister(args)

    def login(self) -> None:
        mg = self._new()
        if not mg.login(self.username, self.password) or not mg.access_token:
            raise MagisterAuthError("Magister login failed")
        self._mg = mg
        self._expires = time.time() + 3600
        try:
            part = mg.access_token.split(".")[1]
            part += "=" * (-len(part) % 4)
            self._expires = float(json.loads(base64.urlsafe_b64decode(part))["exp"])
        except Exception:  # noqa: BLE001 - fall back to one hour
            pass

    def _session(self) -> M.Magister:
        if self._mg is None or self._expires < time.time() + 120:
            self.login()
        assert self._mg is not None
        return self._mg

    def req(self, *args: Any) -> dict:
        try:
            return M.object_data(self._session().req(*args))
        except (urllib.error.HTTPError, RuntimeError) as err:
            if getattr(err, "code", None) in (401, 403) or "expired" in str(err):
                self.login()
                return M.object_data(self._session().req(*args))
            raise

    # ----- messages -----
    def folders(self) -> list[dict]:
        return list(self.req("berichten", "mappen", "alle").get("items") or [])

    def messages(self, folder_id: int, top: int) -> list[dict]:
        return list(self.req("berichten", "mappen", folder_id, "berichten", {"top": top}).get("items") or [])

    def message(self, message_id: int) -> dict:
        """Full message. Reading it does not mark it as read in Magister."""
        return self.req("berichten", "berichten", message_id)

    def attachments(self, message_id: int) -> list[dict]:
        return list(self.req("berichten", "berichten", message_id, "bijlagen").get("items") or [])

    def download(self, href: str) -> bytes:
        """Magister answers 302 to Azure blob storage; follow it without the bearer header."""
        mg = self._session()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(mg.cj), _NoRedirect)
        request = urllib.request.Request(
            f"https://{mg.schoolserver}{href}",
            headers={"Authorization": "Bearer " + mg.access_token},
        )
        try:
            with opener.open(request, timeout=60) as response:
                return response.read()
        except urllib.error.HTTPError as err:
            location = err.headers.get("location") if err.code in (301, 302, 303, 307, 308) else None
            if not location:
                raise
            with urllib.request.urlopen(location, timeout=180) as response:  # noqa: S310
                return response.read()

    @staticmethod
    def sender_name(item: dict) -> str:
        return M._afzender_naam(item)  # noqa: SLF001

    @staticmethod
    def html_to_text(html: str) -> str:
        return M.dehtml(html or "")
