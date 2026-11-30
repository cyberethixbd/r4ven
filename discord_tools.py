"""Discord admin helpers that need a bot token (not just a webhook).

A webhook can only delete messages it created and cannot list a channel. Full
"flush channel" therefore uses an optional bot token with Manage Messages.
"""
from __future__ import annotations

import time

import requests

API = "https://discord.com/api/v10"


def _headers(token: str) -> dict:
    return {
        "Authorization": f"Bot {token}",
        "User-Agent": "R4VEN-Admin/1.0",
    }


def _retry_after(response, default: float = 1.0) -> float:
    try:
        value = float(response.json().get("retry_after", default))
    except (AttributeError, TypeError, ValueError):
        value = default
    return max(0.5, min(value, 10.0))


def flush_channel(token: str, channel_id: str) -> dict:
    """Delete every message in a channel using a bot token (newest first).

    Returns {"ok": bool, "deleted": int, "failed": int, "error": str}.
    Individual deletes are used instead of bulk delete so messages older than
    14 days are removed too.
    """
    result = {"ok": False, "deleted": 0, "failed": 0, "error": ""}
    if not token or not channel_id:
        result["error"] = "Bot token / channel id nei."
        return result

    headers = _headers(token)
    seen: set[str] = set()

    for _page in range(500):  # safety cap: 50k messages
        try:
            response = requests.get(
                f"{API}/channels/{channel_id}/messages",
                headers=headers,
                params={"limit": 100},
                timeout=15,
            )
        except requests.RequestException as exc:
            result["error"] = f"Network error: {exc}"
            return result

        if response.status_code == 429:
            time.sleep(_retry_after(response))
            continue
        if response.status_code == 401:
            result["error"] = "Bot token invalid (HTTP 401)."
            return result
        if response.status_code == 403:
            result["error"] = "Bot-er 'Manage Messages' permission nei (HTTP 403)."
            return result
        if response.status_code == 404:
            result["error"] = "Channel paoa jayni — channel id / bot access check korun."
            return result
        if response.status_code >= 300:
            result["error"] = f"Discord error {response.status_code}: {response.text[:120]}"
            return result

        try:
            messages = response.json()
        except ValueError:
            result["error"] = "Discord theke invalid response."
            return result
        if not isinstance(messages, list) or not messages:
            result["ok"] = True
            return result

        fresh = [m for m in messages if isinstance(m, dict) and m.get("id") not in seen]
        if not fresh:
            result["ok"] = True
            return result

        for message in fresh:
            message_id = str(message.get("id") or "")
            if not message_id:
                continue
            seen.add(message_id)
            while True:
                try:
                    deleted = requests.delete(
                        f"{API}/channels/{channel_id}/messages/{message_id}",
                        headers=headers,
                        timeout=15,
                    )
                except requests.RequestException as exc:
                    result["failed"] += 1
                    result["error"] = f"Network error: {exc}"
                    break
                if deleted.status_code == 429:
                    time.sleep(_retry_after(deleted))
                    continue
                if deleted.status_code in (200, 204, 404):
                    result["deleted"] += 1
                else:
                    result["failed"] += 1
                break

    result["ok"] = True
    return result
