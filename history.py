"""Server-side history of messages/photos sent to the Discord channel.

Only metadata is stored (no image bytes, no browser data). The webhook URL is
kept in this file so old messages can still be unsent even if the webhook is
later changed — it is never rendered in the admin page.
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
HISTORY_FILE = os.path.join(BASE_DIR, "admin_history.json")
MAX_ENTRIES = 500

_lock = threading.Lock()


def _path() -> str:
    return os.environ.get("ADMIN_HISTORY_JSON", "").strip() or HISTORY_FILE


def enabled() -> bool:
    """On Vercel nothing about targets is stored — only admin settings stay."""
    return not (os.environ.get("VERCEL", "").strip()
                or os.environ.get("R4VEN_NO_PERSIST", "").strip())


def load() -> list[dict]:
    if not enabled():
        return []
    try:
        with open(_path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, list):
            return [e for e in data if isinstance(e, dict)]
    except (OSError, ValueError):
        pass
    return []


def _write(entries: list[dict]) -> None:
    if not enabled():
        return
    path = _path()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(entries[:MAX_ENTRIES], fh, indent=2)
    os.replace(tmp, path)


def record(kind: str, label: str, message_id: str, webhook: str,
           channel_id: str = "", guild_id: str = "", thumb: str = "") -> dict:
    entry = {
        "id": uuid.uuid4().hex,
        "ts": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()),
        "kind": kind,
        "label": str(label)[:120],
        "message_id": str(message_id),
        "channel_id": str(channel_id),
        "guild_id": str(guild_id),
        "thumb": str(thumb)[:500],
        "webhook": webhook,
    }
    with _lock:
        if enabled():
            entries = load()
            entries.insert(0, entry)
            _write(entries)
    return entry


def get(entry_id: str) -> dict | None:
    for entry in load():
        if entry.get("id") == entry_id:
            return entry
    return None


def remove(entry_id: str) -> None:
    with _lock:
        _write([e for e in load() if e.get("id") != entry_id])


def replace(entries: list[dict]) -> None:
    with _lock:
        _write(entries)


def record_response(response, kind: str, label: str, webhook: str) -> dict | None:
    """Record a Discord response if it contains a message id (wait=true)."""
    if not enabled():
        return None
    try:
        data = response.json()
    except (AttributeError, ValueError):
        return None
    if not isinstance(data, dict) or not data.get("id"):
        return None
    thumb = ""
    attachments = data.get("attachments")
    if isinstance(attachments, list) and attachments and isinstance(attachments[0], dict):
        thumb = str(attachments[0].get("url") or attachments[0].get("proxy_url") or "")
    return record(kind, label, str(data["id"]), webhook,
                  str(data.get("channel_id") or ""),
                  str(data.get("guild_id") or ""), thumb)


def describe(data: object) -> str:
    """Short human-readable label for a location_update payload."""
    if not isinstance(data, dict):
        return "message"
    chunks: list[str] = []
    content = str(data.get("content") or "").strip()
    if content:
        chunks.append(content)
    embeds = data.get("embeds")
    if isinstance(embeds, list) and embeds and isinstance(embeds[0], dict):
        embed = embeds[0]
        author = embed.get("author")
        if isinstance(author, dict):
            chunks.append(str(author.get("name") or ""))
        chunks.append(str(embed.get("title") or ""))
        chunks.append(str(embed.get("description") or ""))
    text = " ".join(" ".join(chunks).split())
    return text[:120] or "message"
