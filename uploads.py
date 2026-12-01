"""Last-5 uploaded index.html files that can become the R4VEN homepage.

Only metadata + HTML text are stored (one small JSON file, atomically written).
The browser data-collection JS is never rewritten — an uploaded file is served
as-is (with the admin's preview/YouTube setting applied at request time).
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOADS_FILE = os.path.join(BASE_DIR, "admin_uploads.json")
MAX_ENTRIES = 5
MAX_BYTES = 2 * 1024 * 1024  # stay well under Vercel's 4.5 MB request limit

_lock = threading.Lock()


def _path() -> str:
    return os.environ.get("ADMIN_UPLOADS_JSON", "").strip() or UPLOADS_FILE


def load() -> list[dict]:
    try:
        with open(_path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, list):
            return [e for e in data if isinstance(e, dict)]
    except (OSError, ValueError):
        pass
    return []


def _write(entries: list[dict]) -> None:
    path = _path()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(entries[:MAX_ENTRIES], fh, indent=2)
    os.replace(tmp, path)


def add(name: str, html_text: str) -> dict:
    """Save an uploaded HTML file, keeping only the newest five."""
    entry = {
        "id": uuid.uuid4().hex,
        "ts": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()),
        "name": str(name)[:120],
        "html": html_text,
    }
    with _lock:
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
