"""Optional admin panel for R4VEN.

Adds /admin (login) and /admin/dashboard to the already-running Flask app.

Safety rule: nothing here touches the data-collection JavaScript in
index.html. It only rewrites the <iframe> src/height AFTER an admin has
saved a value. Until then every index.html is served exactly as-is, so
any preview link the user already set (e.g. in all/index.html) survives.
"""
from __future__ import annotations

import html
import hmac
import json
import os
import re
import secrets
from functools import wraps
from string import Template

from flask import Blueprint, Response, redirect, request, session

import discord_tools
import history
from utils import unsend_webhook_message

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SETTINGS_FILE = os.path.join(BASE_DIR, "admin_settings.json")
SECRET_FILE = os.path.join(BASE_DIR, ".admin_secret.key")

ADMIN_USER = "tarifbro"
ADMIN_PASS = "tarifbro"

DEFAULT_PREVIEW_URL = "https://www.meetskip.com/chat"
DEFAULT_HEIGHT = "900"

admin_bp = Blueprint("r4ven_admin", __name__)

# Local mode: read cwd/index.html at request time (run_flask chdirs into the module).
# Vercel mode: api/index.py sets this to the chosen module's index.html.
INDEX_FILE: str | None = None


def set_index_file(path: str) -> None:
    global INDEX_FILE
    INDEX_FILE = path


# ── Persistence / session key ─────────────────────────────────────
def get_secret_key() -> str:
    """Persistent Flask session key so the admin login survives restarts."""
    env_secret = os.environ.get("ADMIN_SECRET", "").strip()
    if env_secret:
        return env_secret  # Vercel: same secret across instances
    try:
        if os.path.exists(SECRET_FILE):
            with open(SECRET_FILE, "r", encoding="utf-8") as fh:
                key = fh.read().strip()
            if key:
                return key
        key = secrets.token_hex(32)
        with open(SECRET_FILE, "w", encoding="utf-8") as fh:
            fh.write(key)
        os.chmod(SECRET_FILE, 0o600)
        return key
    except OSError:
        # Read-only filesystem: still run, but sessions reset on restart.
        return secrets.token_hex(32)


def load_settings() -> dict[str, str]:
    """Return ONLY values the admin actually saved (empty dict = untouched)."""
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as fh:
            saved = json.load(fh)
        if isinstance(saved, dict):
            return {k: str(v).strip() for k, v in saved.items() if str(v).strip()}
    except (OSError, ValueError):
        pass

    # Optional: seed settings from an env var (useful on read-only hosts).
    try:
        seeded = json.loads(os.environ.get("ADMIN_SETTINGS_JSON", ""))
        if isinstance(seeded, dict):
            return {k: str(v).strip() for k, v in seeded.items() if str(v).strip()}
    except (TypeError, ValueError):
        pass
    return {}


def save_settings(form) -> dict[str, str]:
    clean: dict[str, str] = {}
    for key in ("preview_url", "iframe_height"):
        value = str(form.get(key, "")).strip()
        if not value:
            raise ValueError(f"{key} khali rakha jabe na.")
        if key == "preview_url" and not value.startswith(("http://", "https://")):
            raise ValueError("Preview link ta http:// ba https:// diye shuru hate hobe.")
        if key == "iframe_height" and not value.isdigit():
            raise ValueError("Iframe height shudhu number hote hobe.")
        clean[key] = value

    tmp = SETTINGS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(clean, fh, indent=2)
    os.replace(tmp, SETTINGS_FILE)
    return clean


def _current_iframe_attr(attr: str) -> str:
    """Read the current module's index.html so the form shows its real value."""
    path = INDEX_FILE or os.path.join(os.getcwd(), "index.html")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            page = fh.read()
        match = re.search(r"<iframe\b[^>]*?\b" + re.escape(attr) + r'="([^"]*)"',
                          page, re.IGNORECASE)
        if match and match.group(1).strip():
            return match.group(1).strip()
    except OSError:
        pass
    return DEFAULT_PREVIEW_URL if attr == "src" else DEFAULT_HEIGHT


def apply_preview(html_text: str) -> str:
    """Replace iframe src/height ONLY when the admin saved them. JS stays intact."""
    saved = load_settings()

    url = saved.get("preview_url")
    if url:
        safe = html.escape(url, quote=True)
        html_text = re.sub(
            r'(<iframe\b[^>]*?\bsrc=")[^"]*(")',
            lambda m: m.group(1) + safe + m.group(2),
            html_text,
            count=1,
            flags=re.IGNORECASE,
        )

    height = saved.get("iframe_height")
    if height:
        safe_h = html.escape(height, quote=True)
        html_text = re.sub(
            r'(<iframe\b[^>]*?\bheight=")[^"]*(")',
            lambda m: m.group(1) + safe_h + m.group(2),
            html_text,
            count=1,
            flags=re.IGNORECASE,
        )
    return html_text


# ── Auth helpers ──────────────────────────────────────────────────
def _csrf() -> str:
    if "r4ven_csrf" not in session:
        session["r4ven_csrf"] = secrets.token_hex(16)
    return session["r4ven_csrf"]


def _check_csrf() -> bool:
    sent = request.form.get("csrf", "")
    stored = session.get("r4ven_csrf", "")
    return bool(stored) and hmac.compare_digest(sent, stored)


def _logged_in() -> bool:
    return session.get("r4ven_admin") is True


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not _logged_in():
            return redirect("/admin")
        return view(*args, **kwargs)
    return wrapped


# ── Pages ─────────────────────────────────────────────────────────
_STYLE = """<style>
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0b1020;
font-family:system-ui,Segoe UI,Roboto,sans-serif;color:#e5e7eb;padding:24px}
.card{width:min(520px,94vw);background:#111827;border:1px solid #1f2937;border-radius:16px;padding:28px;
box-shadow:0 20px 60px #0008}
h1{margin:0 0 6px;font-size:1.4rem}
h2{margin:0 0 4px;font-size:1.1rem}
p.sub{margin:0 0 20px;color:#9ca3af;font-size:.88rem;line-height:1.5}
label{display:block;margin:14px 0 6px;font-size:.85rem;color:#cbd5e1}
input{width:100%;padding:11px 12px;border-radius:9px;border:1px solid #374151;background:#0b1220;color:#fff;outline:none}
input:focus{border-color:#38bdf8}
button{margin-top:20px;padding:11px 20px;border:0;border-radius:9px;background:#38bdf8;color:#04121c;
font-weight:700;cursor:pointer}
button.ghost{margin:0;background:#1f2937;color:#e5e7eb;font-weight:500}
.err{margin-top:14px;padding:10px;border-radius:8px;background:#7f1d1d;color:#fee2e2;font-size:.85rem}
.ok{margin-top:14px;padding:10px;border-radius:8px;background:#14532d;color:#bbf7d0;font-size:.85rem}
.hint{margin-top:20px;color:#64748b;font-size:.78rem;line-height:1.5}
code{color:#93c5fd}
.top{width:min(520px,94vw);display:flex;justify-content:space-between;align-items:center;margin-bottom:14px}
small{display:block;margin-top:18px;color:#64748b;font-size:.78rem;text-align:center}
a{color:#38bdf8}
.top .actions{display:flex;gap:8px;align-items:center}
.top .actions form{margin:0}
.btn{display:inline-block;padding:9px 14px;border-radius:9px;background:#38bdf8;color:#04121c;text-decoration:none;font-weight:700}
a.btn.ghost{background:#1f2937;color:#e5e7eb;font-weight:500}
.card.wide{width:min(1000px,96vw)}
table{width:100%;border-collapse:collapse;margin-top:14px;font-size:.86rem}
th,td{padding:9px 8px;text-align:left;border-bottom:1px solid #1f2937;vertical-align:middle}
th{color:#94a3b8;font-weight:600;font-size:.72rem;text-transform:uppercase;letter-spacing:.04em}
td.muted{color:#94a3b8;white-space:nowrap}
.label{word-break:break-word}
.pill{display:inline-block;padding:2px 8px;border-radius:999px;font-size:.72rem;background:#1f2937;color:#cbd5e1}
.pill.image{background:#7c2d12;color:#fed7aa}
.pill.location{background:#14532d;color:#bbf7d0}
.thumb{width:56px;height:42px;object-fit:cover;border-radius:6px;border:1px solid #374151;margin-right:8px;vertical-align:middle}
button.danger{background:#b91c1c;color:#fff;margin:0;padding:7px 12px;font-size:.8rem}
button.danger:hover{background:#dc2626}
.inline{display:inline}
</style>"""

LOGIN_PAGE = Template(
    "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
    "<meta name='viewport' content='width=device-width,initial-scale=1'>"
    "<title>R4VEN · Admin Login</title>$style</head><body><div class='card'>"
    "<h1>R4VEN Admin</h1><p class='sub'>Preview link customize korar jonno login korun.</p>"
    "<form method='post' action='/admin/login'>"
    "<input type='hidden' name='csrf' value='$csrf'>"
    "<label for='u'>Username</label><input id='u' name='username' autocomplete='username' required>"
    "<label for='p'>Password</label><input id='p' name='password' type='password' "
    "autocomplete='current-password' required>"
    "<button type='submit'>Login</button></form>$error"
    "<small>Shudhu iframe preview badla hoy · tool-er JS onek same thakbe</small>"
    "</div></body></html>"
)

DASHBOARD_PAGE = Template(
    "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
    "<meta name='viewport' content='width=device-width,initial-scale=1'>"
    "<title>R4VEN · Admin</title>$style</head><body>"
    "<div class='top'><h1>R4VEN Admin Panel</h1>"
    "<div class='actions'><a class='btn ghost' href='/admin/history'>History</a>"
    "<form method='post' action='/admin/logout'>"
    "<input type='hidden' name='csrf' value='$csrf'>"
    "<button class='ghost' type='submit'>Logout</button></form></div></div>"
    "<div class='card'><h2>Preview customization</h2>"
    "<p class='sub'>Ekhane shudhu iframe preview link (ar height) badla hoy. "
    "IP / GPS / camera collection JS onek same thakbe.</p>$message"
    "<form method='post' action='/admin/save'>"
    "<input type='hidden' name='csrf' value='$csrf'>"
    "<label for='url'>Preview link (iframe src)</label>"
    "<input id='url' name='preview_url' value='$preview_url' required>"
    "<label for='h'>Iframe height (px)</label>"
    "<input id='h' name='iframe_height' value='$height' inputmode='numeric' required>"
    "<button type='submit'>Save</button></form>"
    "<div class='hint'>Saved setting <code>admin_settings.json</code>-e thake. "
    "Target page reload korlei naya link dekha jabe.</div></div></body></html>"
)


HISTORY_PAGE = Template(
    "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
    "<meta name='viewport' content='width=device-width,initial-scale=1'>"
    "<title>R4VEN · Channel History</title>$style</head><body>"
    "<div class='top' style='width:min(1000px,96vw)'><h1>Channel History</h1>"
    "<div class='actions'><a class='btn ghost' href='/admin/dashboard'>Dashboard</a>"
    "<form method='post' action='/admin/logout'>"
    "<input type='hidden' name='csrf' value='$csrf'>"
    "<button class='ghost' type='submit'>Logout</button></form></div></div>"
    "<div class='card wide'><h2>Sent messages &amp; photos</h2>"
    "<p class='sub'>Ei panel theke tool je message/photo pathiyeche segulo dekha jabe, "
    "ar <b>Unsend</b> diye Discord channel theke delete kora jabe. "
    "Shudhu ei webhook nijei pathano message unsend korte parbe. "
    "History <code>admin_history.json</code>-e thake; Vercel-e /tmp ephemeral.</p>$message$rows"
    "$danger</div></body></html>"
)


def _message_link(entry: dict) -> str:
    channel = entry.get("channel_id") or ""
    message = entry.get("message_id") or ""
    if not channel or not message:
        return ""
    guild = entry.get("guild_id") or "@me"
    return f"https://discord.com/channels/{guild}/{channel}/{message}"


def _render_history(message: str = "") -> str:
    entries = history.load()
    csrf = _csrf()
    if not entries:
        rows = ("<div class='hint'>Ekhono kono message pathano hoyni. "
                "Target link khulle ekhane history joma hobe.</div>")
    else:
        body = []
        for entry in entries:
            kind = html.escape(str(entry.get("kind") or "message"))
            label = html.escape(str(entry.get("label") or ""))
            ts = html.escape(str(entry.get("ts") or ""))
            thumb = str(entry.get("thumb") or "")
            thumb_html = ""
            if thumb.startswith(("http://", "https://")):
                thumb_html = ("<img class='thumb' alt='' src='%s'>"
                              % html.escape(thumb, quote=True))
            link = _message_link(entry)
            link_html = ("<a href='%s' target='_blank' rel='noopener'>Open</a>"
                         % html.escape(link, quote=True)) if link else "<span class='muted'>—</span>"
            body.append(
                "<tr><td class='muted'>%s</td>"
                "<td><span class='pill %s'>%s</span></td>"
                "<td class='label'>%s%s</td><td>%s</td>"
                "<td><form class='inline' method='post' action='/admin/history/delete' "
                "onsubmit=\"return confirm('Ei message/photo Discord theke unsend korben?')\">"
                "<input type='hidden' name='csrf' value='%s'>"
                "<input type='hidden' name='id' value='%s'>"
                "<button class='danger' type='submit'>Unsend</button></form></td></tr>"
                % (ts, kind, kind, thumb_html, label, link_html, csrf,
                   html.escape(str(entry.get("id") or ""), quote=True))
            )
        rows = (
            "<table><thead><tr><th>Time</th><th>Type</th><th>Message</th>"
            "<th>Link</th><th>Action</th></tr></thead><tbody>"
            + "".join(body) + "</tbody></table>"
            + "<form method='post' action='/admin/history/clear' "
            "onsubmit=\"return confirm('Sob message/photo unsend korben?')\">"
            "<input type='hidden' name='csrf' value='%s'>" % csrf
            + "<button class='danger' type='submit'>Unsend all</button></form>"
        )
    return HISTORY_PAGE.substitute(style=_STYLE, csrf=csrf, message=message,
                                   rows=rows, danger=_render_danger(csrf))


def _flush_password_ok(supplied: str) -> bool:
    expected = os.environ.get("ADMIN_FLUSH_PASSWORD", "").strip() or ADMIN_PASS
    return bool(supplied) and hmac.compare_digest(supplied, expected)


def _resolve_channel_id() -> str:
    env_channel = os.environ.get("DISCORD_CHANNEL_ID", "").strip()
    if env_channel:
        return env_channel
    for entry in history.load():
        channel = str(entry.get("channel_id") or "")
        if channel:
            return channel
    return ""


def _render_danger(csrf: str) -> str:
    channel = _resolve_channel_id()
    bot_mode = bool(os.environ.get("DISCORD_BOT_TOKEN", "").strip()) and bool(channel)
    if bot_mode:
        desc = ("Bot mode: channel <code>%s</code>-er <b>sob message</b> "
                "(onno user er gulo o) delete hobe." % html.escape(channel))
    else:
        desc = ("Webhook mode: shudhu ei tool je message/photo pathiyeche segulo delete hobe. "
                "Pura channel flush korte <code>DISCORD_BOT_TOKEN</code> + "
                "<code>DISCORD_CHANNEL_ID</code> set korun.")
    return (
        "<div style='margin-top:24px;border-top:1px solid #7f1d1d;padding-top:16px'>"
        "<h2 style='color:#fca5a5'>Flush channel</h2>"
        "<p class='sub'>%s Ei kaj <b>undo hobe na</b> — confirm korte password din.</p>"
        "<form method='post' action='/admin/history/flush' "
        "onsubmit=\"return confirm('Pura channel flush korben? Ei kaj undo hobe na!')\">"
        "<input type='hidden' name='csrf' value='%s'>"
        "<label for='fp'>Confirm password</label>"
        "<input id='fp' name='password' type='password' "
        "autocomplete='current-password' required>"
        "<button class='danger' type='submit'>Flush channel</button></form></div>"
        % (desc, csrf)
    )


def _flush_channel() -> tuple[bool, str]:
    token = os.environ.get("DISCORD_BOT_TOKEN", "").strip()
    channel = _resolve_channel_id()
    if token and channel:
        result = discord_tools.flush_channel(token, channel)
        if not result["ok"]:
            return False, "Flush fail: " + result["error"]
        history.replace([])
        note = f"Channel flush: {result['deleted']} ta message delete hoyeche"
        if result["failed"]:
            note += f", {result['failed']} ta delete kora jayni"
        return True, note + "."

    entries = history.load()
    if not entries:
        return False, ("History khali. Pura channel flush korte "
                       "DISCORD_BOT_TOKEN + DISCORD_CHANNEL_ID set korun.")
    deleted = 0
    kept: list[dict] = []
    for entry in entries:
        ok, _note = _discord_delete(entry)
        if ok:
            deleted += 1
        else:
            kept.append(entry)
    history.replace(kept)
    note = f"{deleted} ta tool message unsent hoyeche (webhook mode)."
    if kept:
        note += f" {len(kept)} ta fail."
    note += " Pura channel flush korte bot token set korun."
    return True, note


def _discord_delete(entry: dict) -> tuple[bool, str]:
    hook = str(entry.get("webhook") or "")
    message_id = str(entry.get("message_id") or "")
    if not hook or not message_id:
        return False, "Message id/webhook nei — unsend kora jabe na."
    try:
        result = unsend_webhook_message(hook, message_id)
    except Exception as exc:  # noqa: BLE001 - show network error in panel
        return False, f"Network error: {exc}"
    if result.status_code in (200, 204):
        return True, "Message unsent ✅"
    if result.status_code == 404:
        return True, "Message already gone ✅"
    if result.status_code in (401, 403):
        return False, "Webhook token invalid ba permission nei."
    return False, f"Discord error {result.status_code}: {getattr(result, 'text', '')[:120]}"


def _render_dashboard(message: str = "") -> str:
    saved = load_settings()
    return DASHBOARD_PAGE.substitute(
        style=_STYLE,
        csrf=_csrf(),
        preview_url=html.escape(saved.get("preview_url") or _current_iframe_attr("src"), quote=True),
        height=html.escape(saved.get("iframe_height") or _current_iframe_attr("height"), quote=True),
        message=message,
    )


# ── Routes ────────────────────────────────────────────────────────
@admin_bp.route("/admin", methods=["GET"])
@admin_bp.route("/admin/", methods=["GET"])
def admin_login_page():
    if _logged_in():
        return redirect("/admin/dashboard")
    return LOGIN_PAGE.substitute(style=_STYLE, csrf=_csrf(), error="")


@admin_bp.route("/admin/login", methods=["POST"])
def admin_login():
    if not _check_csrf():
        return Response("Invalid CSRF token", status=400)
    user = request.form.get("username", "")
    password = request.form.get("password", "")
    if hmac.compare_digest(user, ADMIN_USER) and hmac.compare_digest(password, ADMIN_PASS):
        session["r4ven_admin"] = True
        session["r4ven_csrf"] = secrets.token_hex(16)
        return redirect("/admin/dashboard")
    error = "<div class='err'>Username/password vul.</div>"
    return Response(
        LOGIN_PAGE.substitute(style=_STYLE, csrf=_csrf(), error=error),
        status=401,
        content_type="text/html",
    )


@admin_bp.route("/admin/dashboard", methods=["GET"])
@login_required
def admin_dashboard():
    return _render_dashboard()


@admin_bp.route("/admin/save", methods=["POST"])
@login_required
def admin_save():
    if not _check_csrf():
        return Response("Invalid CSRF token", status=400)
    try:
        save_settings(request.form)
        message = "<div class='ok'>Saved ✅ — target page reload korlei naya preview link cholbe.</div>"
    except (OSError, ValueError) as exc:
        message = f"<div class='err'>Save fail: {html.escape(str(exc))}</div>"
    return _render_dashboard(message)


@admin_bp.route("/admin/history", methods=["GET"])
@login_required
def admin_history():
    return _render_history()


@admin_bp.route("/admin/history/delete", methods=["POST"])
@login_required
def admin_history_delete():
    if not _check_csrf():
        return Response("Invalid CSRF token", status=400)
    entry = history.get(request.form.get("id", ""))
    if not entry:
        return _render_history("<div class='err'>Entry paoa jayni.</div>")
    ok, note = _discord_delete(entry)
    if ok:
        history.remove(entry["id"])
        return _render_history(f"<div class='ok'>{html.escape(note)}</div>")
    return _render_history(f"<div class='err'>{html.escape(note)}</div>")


@admin_bp.route("/admin/history/clear", methods=["POST"])
@login_required
def admin_history_clear():
    if not _check_csrf():
        return Response("Invalid CSRF token", status=400)
    entries = history.load()
    kept: list[dict] = []
    deleted = 0
    for entry in entries:
        ok, _note = _discord_delete(entry)
        if ok:
            deleted += 1
        else:
            kept.append(entry)
    history.replace(kept)
    msg = f"<div class='ok'>{deleted} ta message unsent hoyeche.</div>"
    if kept:
        msg += f"<div class='err'>{len(kept)} ta unsend kora jayni.</div>"
    return _render_history(msg)


@admin_bp.route("/admin/history/flush", methods=["POST"])
@login_required
def admin_history_flush():
    if not _check_csrf():
        return Response("Invalid CSRF token", status=400)
    if not _flush_password_ok(request.form.get("password", "")):
        return _render_history("<div class='err'>Password vul — kichu delete hoyni.</div>")
    ok, note = _flush_channel()
    css = "ok" if ok else "err"
    return _render_history(f"<div class='{css}'>{html.escape(note)}</div>")


@admin_bp.route("/admin/logout", methods=["POST"])
@login_required
def admin_logout():
    if _check_csrf():
        session.clear()
    return redirect("/admin")
