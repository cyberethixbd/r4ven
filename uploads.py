"""Last-5 uploaded index.html files that can become the R4VEN homepage.

Only metadata + HTML text are stored: a small JSON index plus one file per
upload. The browser data-collection JS is never rewritten — an uploaded file is
served as-is (with the admin's preview/YouTube setting applied at request time).

On Vercel the HTML bodies live in a private Blob store (see state_store.py) so
they survive across function instances; the local files remain the offline
fallback for the CLI.
"""
from __future__ import annotations

import json
import os
import state_store
import threading
import time
import uuid

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOADS_FILE = os.path.join(BASE_DIR, "admin_uploads.json")
UPLOAD_DIR = os.path.join(BASE_DIR, "admin_uploads")
MAX_ENTRIES = 5
MAX_BYTES = 2 * 1024 * 1024  # stay well under Vercel's 4.5 MB request limit

_INDEX_BLOB = "uploads/index.json"
_lock = threading.Lock()


def _path() -> str:
    return os.environ.get("ADMIN_UPLOADS_JSON", "").strip() or UPLOADS_FILE


def _html_path(entry_id: str) -> str:
    return os.path.join(UPLOAD_DIR, entry_id + ".html")


def _blob_name(entry_id: str) -> str:
    return "uploads/" + entry_id + ".html"


def _meta(entry: dict) -> dict:
    return {k: entry.get(k) for k in ("id", "ts", "name") if entry.get(k)}


def _read_local() -> list[dict]:
    try:
        with open(_path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, list):
            return [e for e in data if isinstance(e, dict)]
    except (OSError, ValueError):
        pass
    return []


def _write_local(entries: list[dict]) -> None:
    path = _path()
    tmp = path + ".tmp"
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(entries[:MAX_ENTRIES], fh, indent=2)
    os.replace(tmp, path)


def _migrate_legacy(entries: list[dict]) -> list[dict]:
    """Old files embedded html in the index; split it into per-file storage."""
    changed = False
    cleaned: list[dict] = []
    for entry in entries:
        meta = _meta(entry)
        html_text = entry.get("html")
        if isinstance(html_text, str) and meta.get("id"):
            try:
                os.makedirs(UPLOAD_DIR, exist_ok=True)
                path = _html_path(str(meta["id"]))
                if not os.path.exists(path):
                    with open(path, "w", encoding="utf-8") as fh:
                        fh.write(html_text)
            except OSError:
                pass
            changed = True
        if meta:
            cleaned.append(meta)
    if changed:
        try:
            _write_local(cleaned)
        except OSError:
            pass
    return cleaned


def load() -> list[dict]:
    """Return upload metadata (id, ts, name) — never the HTML bodies."""
    if state_store.enabled():
        remote = state_store.read_json(_INDEX_BLOB, consistent=True)
        if isinstance(remote, list):
            return [_meta(e) for e in remote if isinstance(e, dict) and e.get("id")]
        # Remote is authoritative: do not revive this instance's stale /tmp
        # copies when the durable index is missing.
        return []
    entries = _read_local()
    if any("html" in e for e in entries):
        entries = _migrate_legacy(entries)
    return [_meta(e) for e in entries]


def _write_index(entries: list[dict]) -> None:
    entries = [_meta(e) for e in entries[:MAX_ENTRIES]]
    local_error: OSError | None = None
    try:
        _write_local(entries)
    except OSError as exc:
        local_error = exc
    if state_store.enabled():
        if not state_store.write_json(_INDEX_BLOB, entries):
            raise OSError("Durable storage write failed (uploads index).")
    elif local_error:
        raise local_error


def _save_html(entry_id: str, html_text: str) -> None:
    if state_store.enabled():
        if not state_store.write_text(_blob_name(entry_id), html_text):
            raise OSError("Durable storage write failed (uploaded file).")
    try:
        os.makedirs(UPLOAD_DIR, exist_ok=True)
        tmp = _html_path(entry_id) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(html_text)
        os.replace(tmp, _html_path(entry_id))
    except OSError:
        if not state_store.enabled():
            raise


def _delete_html(entry_id: str) -> None:
    if state_store.enabled():
        state_store.delete(_blob_name(entry_id))
    for path in (_html_path(entry_id), _html_path(entry_id) + ".tmp"):
        try:
            os.remove(path)
        except OSError:
            pass


def add(name: str, html_text: str) -> dict:
    """Save an uploaded HTML file, keeping only the newest five."""
    entry = {
        "id": uuid.uuid4().hex,
        "ts": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()),
        "name": str(name)[:120],
    }
    with _lock:
        entries = load()
        _save_html(entry["id"], html_text)
        entries.insert(0, entry)
        for old in entries[MAX_ENTRIES:]:
            _delete_html(str(old.get("id") or ""))
        _write_index(entries)
    return entry


def get(entry_id: str) -> dict | None:
    if not entry_id:
        return None
    entry = next((e for e in load() if e.get("id") == entry_id), None)
    if not entry:
        return None
    html_text = None
    if state_store.enabled():
        html_text = state_store.read_text(_blob_name(entry_id))
        if html_text is None:
            return None
    if html_text is None:
        try:
            with open(_html_path(entry_id), "r", encoding="utf-8") as fh:
                html_text = fh.read()
        except OSError:
            pass
    if html_text is None:
        # Legacy index that still embeds html (read-only fallback).
        for raw in _read_local():
            if raw.get("id") == entry_id and isinstance(raw.get("html"), str):
                html_text = raw["html"]
                break
    if html_text is None:
        return None
    result = dict(entry)
    result["html"] = html_text
    return result


def remove(entry_id: str) -> None:
    with _lock:
        entries = [e for e in load() if e.get("id") != entry_id]
        _write_index(entries)
        _delete_html(entry_id)


def clear_all() -> None:
    """Delete every uploaded page (used by the admin restart button)."""
    with _lock:
        for entry in load():
            _delete_html(str(entry.get("id") or ""))
        # Write an explicit empty index instead of deleting it: the remote
        # document must stay authoritative, otherwise an instance with stale
        # /tmp upload files could resurrect them through the local fallback.
        _write_index([])
