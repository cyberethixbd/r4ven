"""Vercel serverless entrypoint for R4VEN.

The local CLI (r4ven.py / port_forward.py) is untouched. This file exposes
the same browser endpoints without stdin, SSH tunnels or disk writes:
  /                 -> selected module's index.html (with saved preview link)
  /location_update  -> forward browser JSON to Discord webhook
  /image            -> forward captured camera frame to Discord webhook
  /get_target       -> absolute /image URL for the browser
  /admin            -> login + preview customization (session based)
"""
import os
import sys
import time
from urllib.parse import parse_qs, urlencode

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from flask import Flask, Response, request  # noqa: E402

import admin_panel  # noqa: E402
import history  # noqa: E402
import uploads  # noqa: E402
from utils import send_webhook_image, update_webhook  # noqa: E402

ALLOWED_MODULES = ("all", "cam", "gps", "ip")

# On Vercel the repo is read-only and each instance is ephemeral. Use /tmp
# for admin state; set ADMIN_SECRET / ADMIN_SETTINGS_JSON for stable values.
if os.environ.get("VERCEL"):
    admin_panel.SETTINGS_FILE = "/tmp/r4ven_admin_settings.json"
    admin_panel.SECRET_FILE = "/tmp/r4ven_admin_secret.key"
    history.HISTORY_FILE = "/tmp/r4ven_admin_history.json"
    uploads.UPLOADS_FILE = "/tmp/r4ven_admin_uploads.json"
    uploads.UPLOAD_DIR = "/tmp/r4ven_admin_uploads"
    # Purge any history written by older deployments — no target data on host.
    for stale in (history.HISTORY_FILE, history.HISTORY_FILE + ".tmp"):
        try:
            os.remove(stale)
        except OSError:
            pass

app = Flask(__name__)
app.secret_key = admin_panel.get_secret_key()
app.register_blueprint(admin_panel.admin_bp)


class _StripFunctionPrefix:
    """Vercel passes the rewritten path (/api/index) to the WSGI app.

    Strip it so the same Flask routes work both locally and on Vercel.
    """

    def __init__(self, wsgi_app):
        self.wsgi_app = wsgi_app

    def __call__(self, environ, start_response):
        query = environ.get("QUERY_STRING", "")
        params = parse_qs(query, keep_blank_values=True)
        original = params.pop("r4ven_path", None)
        if original:
            # Vercel rewrite encodes the public path in the query string.
            environ["PATH_INFO"] = original[0]
            environ["QUERY_STRING"] = urlencode(params, doseq=True)
        else:
            path = environ.get("PATH_INFO", "")
            if path == "/api/index":
                environ["PATH_INFO"] = "/"
            elif path.startswith("/api/index/"):
                environ["PATH_INFO"] = path[len("/api/index"):]
        return self.wsgi_app(environ, start_response)


app.wsgi_app = _StripFunctionPrefix(app.wsgi_app)


def _module_index_path() -> str:
    module = os.environ.get("R4VEN_MODULE", "all").strip()
    if module not in ALLOWED_MODULES:
        module = "all"
    path = os.path.join(BASE_DIR, module, "index.html")
    admin_panel.set_index_file(path)  # so /admin form shows the right preview link
    return path


def _webhook_url() -> str:
    url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if not url.startswith(("https://discord.com/api/webhooks/",
                           "https://discordapp.com/api/webhooks/")):
        raise RuntimeError("DISCORD_WEBHOOK_URL is missing or invalid")
    return url


@app.route("/", methods=["GET"])
def home():
    try:
        with open(_module_index_path(), "r", encoding="utf-8") as fh:
            html_data = fh.read()
    except OSError:
        return Response("index.html not found", status=500, content_type="text/plain")
    return Response(admin_panel.render_home(html_data, base_href="/"),
                    content_type="text/html")


@app.route("/location_update", methods=["POST"])
def location_update():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return Response("Invalid JSON", status=400)
    hook = _webhook_url()
    try:
        response = update_webhook(hook, data)
    except Exception as exc:  # noqa: BLE001 - surface config errors clearly
        return Response(f"Webhook error: {exc}", status=500)
    history.record_response(response, "location", history.describe(data), hook)
    return "OK"


@app.route("/image", methods=["POST"])
def image():
    if "image" not in request.files:
        return Response("No image uploaded", status=400)
    uploaded = request.files["image"]
    # canvas.toBlob() sends filename "blob", so always generate a real .jpeg
    # name — Discord needs the extension + attachment:// embed to show a photo.
    filename = time.strftime("%Y%m%d-%H%M%S") + ".jpeg"
    hook = _webhook_url()
    try:
        result = send_webhook_image(hook, uploaded.read(), filename)
    except Exception as exc:  # noqa: BLE001
        return Response(f"Webhook error: {exc}", status=500)
    if result.status_code >= 300:
        return Response(
            f"Discord error: {result.status_code} {result.text}", status=502
        )
    history.record_response(result, "image", filename, hook)
    return Response("Image sent to Discord webhook")


@app.route("/dwebhook.js", methods=["GET"])
def dwebhook_js():
    # Local mode serves dwebhook.js as a plain text file containing the webhook
    # URL. On Vercel the webhook lives in DISCORD_WEBHOOK_URL (server-side), so
    # keep the script tag happy without exposing the URL to the browser.
    return Response("// Webhook configured server-side (DISCORD_WEBHOOK_URL)\n",
                    content_type="application/javascript")


@app.route("/get_target", methods=["GET"])
def get_target():
    target = os.environ.get("TARGET_URL", "").strip()
    if not target:
        scheme = request.headers.get("x-forwarded-proto", "https")
        host = request.headers.get("host", request.host)
        target = f"{scheme}://{host}/image"
    return Response(target, content_type="text/plain")


@app.route("/health", methods=["GET"])
def health():
    return Response("ok", content_type="text/plain")


@app.route("/<path:unknown>", methods=["GET", "HEAD"])
def unknown_path(unknown):
    """Any unknown URL (except /admin*) serves the homepage; URL stays as-is."""
    try:
        with open(_module_index_path(), "r", encoding="utf-8") as fh:
            html_data = fh.read()
    except OSError:
        return Response("index.html not found", status=500, content_type="text/plain")
    return Response(admin_panel.render_home(html_data, base_href="/"),
                    content_type="text/html")
