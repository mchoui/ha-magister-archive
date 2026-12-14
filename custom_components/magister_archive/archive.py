"""Local archive: SQLite with an FTS5 full-text index, plus attachment files on disk.

All methods are blocking and must run in the executor.
"""
from __future__ import annotations

import html
import logging
import os
import re
import sqlite3
import threading
import zipfile
from datetime import datetime, timezone
from typing import Any

_LOGGER = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages(
    id INTEGER PRIMARY KEY, subject TEXT, sender TEXT, recipients TEXT, sent_at TEXT,
    folder TEXT, is_read INTEGER, priority INTEGER, removed INTEGER DEFAULT 0,
    body_html TEXT, body_text TEXT, attachment_count INTEGER);
CREATE TABLE IF NOT EXISTS attachments(
    id INTEGER PRIMARY KEY, message_id INTEGER, name TEXT, content_type TEXT, size INTEGER,
    file TEXT, method TEXT, text TEXT);
CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5(
    kind UNINDEXED, ref UNINDEXED, message_id UNINDEXED, title, body,
    tokenize="unicode61 remove_diacritics 2");
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
"""

_START, _END = "\x02", "\x03"
_WORD = re.compile(r"[\w]+", re.UNICODE)


def extract_text(path: str, name: str, content_type: str | None) -> tuple[str, str]:
    """Return (text, method). Images get no text: OCR is not available inside Home Assistant."""
    lower = (name or path).lower()
    ctype = (content_type or "").lower()
    try:
        if lower.endswith(".pdf") or "pdf" in ctype:
            from pypdf import PdfReader  # imported lazily: only needed for PDFs

            reader = PdfReader(path)
            text = "\n".join((page.extract_text() or "") for page in reader.pages[:200])
            return text, "pdf" if text.strip() else "pdf-no-text"
        if lower.endswith((".docx", ".xlsx", ".pptx")):
            with zipfile.ZipFile(path) as archive:
                parts = [
                    archive.read(n).decode("utf-8", "ignore")
                    for n in archive.namelist()
                    if n.endswith(".xml") and (
                        n.startswith("word/document") or "sharedStrings" in n or n.startswith("ppt/slides/slide")
                    )
                ]
            text = re.sub(r"<[^>]+>", " ", " ".join(parts))
            return html.unescape(re.sub(r"\s+", " ", text)), "office"
        if lower.endswith((".txt", ".csv", ".md")) or ctype.startswith("text/plain"):
            with open(path, encoding="utf-8", errors="ignore") as handle:
                return handle.read(), "text"
        if lower.endswith((".htm", ".html")) or ctype.startswith("text/html"):
            with open(path, encoding="utf-8", errors="ignore") as handle:
                return html.unescape(re.sub(r"<[^>]+>", " ", handle.read())), "html"
    except Exception as err:  # noqa: BLE001 - one bad file must not stop the sync
        _LOGGER.warning("Could not read text from attachment %s: %s", name, err)
        return "", "error"
    return "", "none"


def build_match(query: str) -> str | None:
    """Turn free user input into a safe FTS5 query: every word must match (prefix search)."""
    words = _WORD.findall(query or "")
    if not words:
        return None
    return " AND ".join(f'"{w}"*' for w in words[:12])


def _snippet_html(raw: str | None) -> str:
    text = html.escape(raw or "")
    return text.replace(_START, "<mark>").replace(_END, "</mark>")


class Archive:
    """One archive per config entry."""

    def __init__(self, base_dir: str) -> None:
        self.base_dir = base_dir
        self.files_dir = os.path.join(base_dir, "attachments")
        self.db_path = os.path.join(base_dir, "archive.db")
        self._lock = threading.Lock()
        os.makedirs(self.files_dir, exist_ok=True)
        with self._connect() as con:
            con.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.db_path, timeout=30)
        con.row_factory = sqlite3.Row
        return con

    # ----- writing -----
    def known_ids(self) -> set[int]:
        with self._connect() as con:
            return {row[0] for row in con.execute("SELECT id FROM messages")}

    def update_flags(self, message_id: int, is_read: bool, folder: str) -> None:
        with self._lock, self._connect() as con:
            con.execute("UPDATE messages SET is_read=?, folder=?, removed=0 WHERE id=?",
                        (int(is_read), folder, message_id))

    def mark_removed(self, present: set[int]) -> None:
        with self._lock, self._connect() as con:
            rows = [r[0] for r in con.execute("SELECT id FROM messages")]
            gone = [(i,) for i in rows if i not in present]
            if present and gone:
                con.executemany("UPDATE messages SET removed=1 WHERE id=?", gone)

    def save_file(self, attachment_id: int, name: str, data: bytes) -> str:
        safe = re.sub(r"[^\w.\- ]+", "_", name or "attachment").strip(" .")[:120] or "attachment"
        file_name = f"{attachment_id}_{safe}"
        path = os.path.join(self.files_dir, file_name)
        with open(path + ".part", "wb") as handle:
            handle.write(data)
        os.replace(path + ".part", path)
        return file_name

    def add_message(self, msg: dict[str, Any], attachments: list[dict[str, Any]]) -> None:
        with self._lock, self._connect() as con:
            con.execute("DELETE FROM search WHERE message_id=?", (msg["id"],))
            con.execute("DELETE FROM attachments WHERE message_id=?", (msg["id"],))
            con.execute(
                "INSERT OR REPLACE INTO messages VALUES(?,?,?,?,?,?,?,?,0,?,?,?)",
                (msg["id"], msg["subject"], msg["sender"], msg["recipients"], msg["sent_at"], msg["folder"],
                 int(msg["is_read"]), int(msg["priority"]), msg["body_html"], msg["body_text"], len(attachments)),
            )
            con.execute("INSERT INTO search VALUES('message',?,?,?,?)",
                        (msg["id"], msg["id"], msg["subject"],
                         f"{msg['sender']} {msg['recipients']}\n{msg['body_text']}"))
            for att in attachments:
                con.execute("INSERT OR REPLACE INTO attachments VALUES(?,?,?,?,?,?,?,?)",
                            (att["id"], msg["id"], att["name"], att["content_type"], att["size"],
                             att["file"], att["method"], att["text"]))
                con.execute("INSERT INTO search VALUES('attachment',?,?,?,?)",
                            (att["id"], msg["id"], att["name"], att["text"]))

    def reindex_attachments(self) -> int:
        """Read the text of every stored attachment again (e.g. after an update of the extractor)."""
        with self._connect() as con:
            rows = [dict(r) for r in con.execute("SELECT * FROM attachments WHERE file IS NOT NULL")]
        for row in rows:
            text, method = extract_text(os.path.join(self.files_dir, row["file"]), row["name"], row["content_type"])
            with self._lock, self._connect() as con:
                con.execute("UPDATE attachments SET text=?, method=? WHERE id=?", (text, method, row["id"]))
                con.execute("DELETE FROM search WHERE kind='attachment' AND ref=?", (row["id"],))
                con.execute("INSERT INTO search VALUES('attachment',?,?,?,?)",
                            (row["id"], row["message_id"], row["name"], text))
        return len(rows)

    def set_meta(self, key: str, value: str) -> None:
        with self._lock, self._connect() as con:
            con.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (key, value))

    # ----- reading -----
    def stats(self) -> dict[str, Any]:
        with self._connect() as con:
            total, unread = con.execute(
                "SELECT COUNT(*), COALESCE(SUM(is_read=0),0) FROM messages WHERE removed=0").fetchone()
            att, att_text = con.execute(
                "SELECT COUNT(*), COALESCE(SUM(length(text)>20),0) FROM attachments").fetchone()
            last = con.execute(
                "SELECT subject, sender, sent_at FROM messages ORDER BY sent_at DESC LIMIT 1").fetchone()
            synced = con.execute("SELECT value FROM meta WHERE key='last_sync'").fetchone()
        return {
            "messages": total, "unread": unread, "attachments": att, "attachments_with_text": att_text,
            "last_message": dict(last) if last else None, "last_sync": synced[0] if synced else None,
        }

    def search(self, query: str, scope: str = "all", limit: int = 50, offset: int = 0) -> dict[str, Any]:
        limit = max(1, min(int(limit), 200))
        offset = max(0, int(offset))
        match = build_match(query)
        with self._connect() as con:
            if not match:
                rows = con.execute(
                    "SELECT id, subject, sender, sent_at, is_read, attachment_count, removed FROM messages "
                    "ORDER BY sent_at DESC LIMIT ? OFFSET ?", (limit, offset)).fetchall()
                total = con.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
                return {"total": total, "results": [
                    {**dict(r), "hits": []} for r in rows]}
            kinds = {"messages": ("message",), "attachments": ("attachment",)}.get(scope, ("message", "attachment"))
            hits = con.execute(
                f"SELECT kind, ref, message_id, title, "
                f"snippet(search, 4, '{_START}', '{_END}', ' … ', 18) AS snip, "
                f"highlight(search, 3, '{_START}', '{_END}') AS title_hl, bm25(search) AS score "
                f"FROM search WHERE search MATCH ? AND kind IN ({','.join('?' * len(kinds))}) "
                f"ORDER BY score LIMIT 1000", (match, *kinds)).fetchall()
            grouped: dict[int, dict[str, Any]] = {}
            order: list[int] = []
            for hit in hits:
                mid = hit["message_id"]
                if mid not in grouped:
                    grouped[mid] = {"hits": [], "score": hit["score"]}
                    order.append(mid)
                grouped[mid]["hits"].append({
                    "kind": hit["kind"], "ref": hit["ref"], "title": _snippet_html(hit["title_hl"]),
                    "snippet": _snippet_html(hit["snip"]),
                })
            page = order[offset: offset + limit]
            results = []
            for mid in page:
                row = con.execute(
                    "SELECT id, subject, sender, sent_at, is_read, attachment_count, removed FROM messages WHERE id=?",
                    (mid,)).fetchone()
                if row:
                    results.append({**dict(row), "hits": grouped[mid]["hits"][:4]})
        return {"total": len(order), "results": results}

    def message(self, message_id: int) -> dict[str, Any] | None:
        with self._connect() as con:
            row = con.execute("SELECT * FROM messages WHERE id=?", (message_id,)).fetchone()
            if not row:
                return None
            atts = con.execute(
                "SELECT id, name, content_type, size, file IS NOT NULL AS available, method FROM attachments "
                "WHERE message_id=? ORDER BY id", (message_id,)).fetchall()
        return {**dict(row), "attachments": [dict(a) for a in atts]}

    def attachment(self, attachment_id: int) -> tuple[str, str, str] | None:
        with self._connect() as con:
            row = con.execute("SELECT file, name, content_type FROM attachments WHERE id=?",
                              (attachment_id,)).fetchone()
        if not row or not row["file"]:
            return None
        path = os.path.join(self.files_dir, row["file"])
        if not os.path.realpath(path).startswith(os.path.realpath(self.files_dir) + os.sep):
            return None
        return (path, row["name"], row["content_type"] or "application/octet-stream") if os.path.exists(path) else None


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

