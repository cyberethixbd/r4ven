"""Durable admin state for serverless deployments.

On Vercel the function filesystem lives in ``/tmp`` and is not shared between
instances, so a setting saved on one request can look "lost" on the next one.
When a Blob store is connected we keep the admin settings and uploaded pages in
a private Vercel Blob store instead, and use the local file only as a cache /
offline fallback.

Local development keeps using the JSON files next to the project — nothing is
sent anywhere unless ``VERCEL`` and Blob credentials are present.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time

PREFIX = "r4ven-state/"
CACHE_TTL = 0.25

_lock = threading.Lock()
_cache: dict[str, tuple[object, float]] = {}


def _request_cache():
    """Per-request memo so one page render reads each document once.

    State is re-read from Blob on every request; a longer cross-request cache
    would make a saved camera/permission choice look reverted when the next
    reload lands on another instance.
    """
    try:
        from flask import g, has_request_context
        if has_request_context():
            return g.setdefault("_r4ven_state_cache", {})
    except Exception:  # noqa: BLE001 - state_store also works outside Flask
        pass
    return None


def enabled() -> bool:
    """True when this process should talk to the remote Blob store."""
    if not os.environ.get("VERCEL", "").strip():
        return False
    return bool(
        os.environ.get("BLOB_READ_WRITE_TOKEN", "").strip()
        or (
            os.environ.get("BLOB_STORE_ID", "").strip()
            and os.environ.get("VERCEL_OIDC_TOKEN", "").strip()
        )
    )


def _sdk():
    from vercel.blob import sync as blob  # imported lazily for local runs
    return blob


def _log(action: str, name: str, exc: Exception) -> None:
    sys.stderr.write(f"[r4ven-state] {action} {name} failed: {exc}\n")


def _cached(name: str):
    with _lock:
        hit = _cache.get(name)
    if hit and time.time() - hit[1] < CACHE_TTL:
        return hit[0]
    return None


def _remember(name: str, value) -> None:
    with _lock:
        _cache[name] = (value, time.time())


def _lookup(name: str):
    """Request memo first, then the short process cache."""
    request_cache = _request_cache()
    if request_cache is not None and name in request_cache:
        return request_cache[name]
    return _cached(name)


def _store(name: str, value) -> None:
    request_cache = _request_cache()
    if request_cache is not None:
        request_cache[name] = value
    _remember(name, value)


def clear_cache() -> None:
    with _lock:
        _cache.clear()
    request_cache = _request_cache()
    if request_cache is not None:
        request_cache.clear()


def _read_blob(name: str, consistent: bool):
    """Download one document.

    ``consistent=True`` adds ``?cache=0`` so the read bypasses the Blob CDN and
    reflects an overwrite immediately. Without it a write can look reverted for
    up to 60 seconds when the same pathname is reused (settings/index).
    """
    sdk = _sdk()
    if consistent:
        head = sdk.head_blob(PREFIX + name)
        separator = "&" if "?" in head.url else "?"
        return sdk.get_blob(head.url + separator + "cache=0", access="private")
    return sdk.get_blob(PREFIX + name, access="private")


def read_json(name: str, *, consistent: bool = False):
    """Return the parsed document, or None when absent / unavailable."""
    cached = _lookup(name)
    if cached is not None:
        return cached
    if not enabled():
        return None
    try:
        result = _read_blob(name, consistent)
        data = json.loads(result.body.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001 - missing blob is normal
        if exc.__class__.__name__ != "BlobNotFoundError":
            _log("read", name, exc)
        return None
    _store(name, data)
    return data


def write_json(name: str, data) -> bool:
    if not enabled():
        return False
    payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
    try:
        _sdk().put_blob(
            PREFIX + name,
            payload,
            access="private",
            allow_overwrite=True,
            content_type="application/json",
            cache_control_max_age=60,
        )
    except Exception as exc:  # noqa: BLE001 - caller decides how loud to be
        _log("write", name, exc)
        return False
    _store(name, data)
    return True


def read_text(name: str, *, consistent: bool = False) -> str | None:
    cached = _lookup(name)
    if cached is not None:
        return cached
    if not enabled():
        return None
    try:
        result = _read_blob(name, consistent)
        text = result.body.decode("utf-8")
    except Exception as exc:  # noqa: BLE001
        if exc.__class__.__name__ != "BlobNotFoundError":
            _log("read", name, exc)
        return None
    _store(name, text)
    return text


def write_text(name: str, text: str, content_type: str = "text/html") -> bool:
    if not enabled():
        return False
    try:
        _sdk().put_blob(
            PREFIX + name,
            text.encode("utf-8"),
            access="private",
            allow_overwrite=True,
            content_type=content_type,
            cache_control_max_age=60,
        )
    except Exception as exc:  # noqa: BLE001
        _log("write", name, exc)
        return False
    _store(name, text)
    return True


def delete(name: str) -> bool:
    _forget(name)
    if not enabled():
        return False
    try:
        _sdk().delete_blob(PREFIX + name)
    except Exception as exc:  # noqa: BLE001
        _log("delete", name, exc)
        return False
    return True


def _forget(name: str) -> None:
    with _lock:
        _cache.pop(name, None)
    request_cache = _request_cache()
    if request_cache is not None:
        request_cache.pop(name, None)
