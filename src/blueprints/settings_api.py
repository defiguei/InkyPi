"""Settings API: frame, image rendering, Wi-Fi, access, system.

Routes:
    GET  /api/v1/settings                 frame settings (name, orientation, timezone), image settings, panel info
    POST /api/v1/settings                 save them; {"redisplay": true} redraws the current image
    POST /api/v1/settings/preview         PNG simulating the current image on the panel
    GET  /api/v1/system                   SD card space, photos, memory, Pi model
    POST /api/v1/system/power             {"action": "reboot" | "poweroff"}
    GET  /api/v1/access                   home address, Wi-Fi, Tailscale state and HTTPS address
    POST /api/v1/access/connect           start the Tailscale login / enable HTTPS
    GET  /api/v1/wifi[?scan=1]            current network, saved networks, networks in range
    POST /api/v1/wifi                     {"ssid", "password", "hidden", "connect"}: save (and switch to) a network
    POST /api/v1/wifi/connect             {"name"}: switch to a saved network
    DELETE /api/v1/wifi/<name>            forget a saved network
"""

import io
import logging
import os
import shutil
import subprocess
import threading

import pytz
from flask import Blueprint, jsonify, request, send_file
from PIL import Image

from blueprints.common import app_wrap, busy_response, device_config, error, frame, job_response
from display.eink_palette import DEFAULT_STRENGTH, panel_for
from frame import wifi
from frame.core import FrameError
from utils import remote_access, welcome
from utils.app_utils import resolve_path

logger = logging.getLogger(__name__)
settings_bp = Blueprint("settings", __name__)

# name -> (min, max, default)
IMAGE_SETTINGS = {
    "brightness": (0.0, 2.0, 1.0),
    "contrast": (0.0, 2.0, 1.0),
    "saturation": (0.0, 2.0, 1.0),
    "sharpness": (0.0, 2.0, 1.0),
}
ORIENTATIONS = ("horizontal", "vertical")
MAX_NAME = 40


def _settings_payload():
    config = device_config()
    stored = config.get_config("image_settings", default=None) or {}
    display_type = config.get_config("display_type", default=None)
    panel = panel_for(display_type)
    return {
        "frame": {
            "name": config.get_config("name", default=None) or "InkyPi",
            "orientation": config.get_config("orientation", default="horizontal"),
            "inverted": bool(config.get_config("inverted_image", default=False)),
            "timezone": config.get_config("timezone", default=None) or "UTC",
        },
        "timezones": pytz.common_timezones,
        "image": {key: float(stored.get(key, default)) for key, (_, _, default) in IMAGE_SETTINGS.items()},
        "color_strength": float(config.get_config("eink_color_strength", default=DEFAULT_STRENGTH)),
        "clear_before_display": bool(config.get_config("clear_before_display", default=False)),
        "panel": {
            "display_type": display_type,
            "label": panel["label"] if panel else None,
            "colors": [{"name": name, "hex": "#%02x%02x%02x" % rgb}
                       for name, rgb in zip(panel["names"], panel["real"])] if panel else [],
        },
    }


def _number(value, low, high):
    number = float(value)
    if not low <= number <= high:
        raise ValueError
    return round(number, 2)


def _parse_settings(data):
    """Validated settings from a request body; only the keys present are returned."""
    parsed = {}
    image = data.get("image")
    if image is not None:
        parsed["image"] = {key: _number(image[key], low, high)
                           for key, (low, high, _) in IMAGE_SETTINGS.items() if key in image}
    if "color_strength" in data:
        parsed["color_strength"] = _number(data["color_strength"], 0.0, 1.0)
    for key in ("clear_before_display", "inverted"):
        if key in data:
            if not isinstance(data[key], bool):
                raise ValueError
            parsed[key] = data[key]
    if "name" in data:
        name = " ".join(str(data["name"] or "").split())[:MAX_NAME]
        if not name:
            raise ValueError
        parsed["name"] = name
    if "orientation" in data:
        if data["orientation"] not in ORIENTATIONS:
            raise ValueError
        parsed["orientation"] = data["orientation"]
    if "timezone" in data:
        if data["timezone"] not in pytz.all_timezones_set:
            raise ValueError
        parsed["timezone"] = data["timezone"]
    return parsed


def _redraw_current():
    """Draw the current image again: re-rendered (new orientation) when possible, else as it is."""
    f = frame()
    current = f.current() or {}
    if current.get("kind") in ("photo", "widget"):
        try:
            image, meta = f.render_item(f"{current['kind']}:{current['id']}")
            f.show_image(image, meta, current.get("playlist"))
            return
        except FrameError:
            pass
    with Image.open(device_config().current_image_file) as img:
        image = img.copy()
    if current.get("kind") == "screen" and current.get("id") == "welcome":
        image = welcome.build(device_config())[0]
    f.show_image(image, {k: current.get(k) for k in ("kind", "id", "label")} if current else {"kind": "screen", "label": "Image"},
                 current.get("playlist"))


@settings_bp.route("/api/v1/settings")
def settings_get():
    return jsonify(_settings_payload())


@settings_bp.route("/api/v1/settings", methods=["POST"])
def settings_save():
    config = device_config()
    data = request.get_json(silent=True) or {}
    try:
        parsed = _parse_settings(data)
    except (ValueError, TypeError, KeyError):
        return error("Réglages invalides.")

    redisplay = bool(data.get("redisplay"))
    if redisplay:
        if not os.path.exists(config.current_image_file):
            return error("Aucune image à réafficher.")
        if frame().jobs.busy():
            return busy_response()

    if "image" in parsed:
        image_settings = dict(config.get_config("image_settings", default=None) or {})
        image_settings.update(parsed["image"])
        config.update_value("image_settings", image_settings)
    simple = {"color_strength": "eink_color_strength", "clear_before_display": "clear_before_display",
              "name": "name", "orientation": "orientation", "timezone": "timezone", "inverted": "inverted_image"}
    for key, config_key in simple.items():
        if key in parsed:
            config.update_value(config_key, parsed[key])
    config.write_config()
    if "timezone" in parsed:
        _set_system_timezone(parsed["timezone"])
    frame().wake()
    logger.info(f"Settings saved: {parsed}")

    payload = {"success": True, "settings": _settings_payload()}
    if redisplay:
        job = frame().jobs.start(_redraw_current, label="Nouveaux réglages", wrap=app_wrap())
        if job is None:
            return busy_response()
        payload["job"] = job
        return jsonify(payload), 202
    return jsonify(payload)


def _set_system_timezone(name):
    """Keep the Pi's clock in the same zone (logs, cron). Best effort."""
    if shutil.which("timedatectl"):
        try:
            subprocess.run(["timedatectl", "set-timezone", name], timeout=10, capture_output=True)
        except (OSError, subprocess.SubprocessError) as e:
            logger.warning(f"timedatectl failed: {e}")


@settings_bp.route("/api/v1/settings/preview", methods=["POST"])
def settings_preview():
    config = device_config()
    data = request.get_json(silent=True) or {}
    try:
        parsed = _parse_settings(data)
    except (ValueError, TypeError, KeyError):
        return error("Réglages invalides.")
    if not os.path.exists(config.current_image_file):
        return error("Aucune image affichée pour l'instant.", 404)

    current = _settings_payload()
    enhancement = {**current["image"], **parsed.get("image", {})}
    strength = parsed.get("color_strength", current["color_strength"])
    with Image.open(config.current_image_file) as img:
        image = img.convert("RGB")
    preview = frame().display_manager.preview_image(image, enhancement, strength)

    buf = io.BytesIO()
    preview.save(buf, "PNG", compress_level=1)   # dithered pixels: JPEG would blur them
    buf.seek(0)
    return send_file(buf, mimetype="image/png", max_age=0)


# --- system ------------------------------------------------------------------

def _dir_size(path):
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def _pi_model():
    try:
        with open("/proc/device-tree/model", encoding="utf-8") as f:
            return f.read().strip("\x00\n ")
    except OSError:
        return None


@settings_bp.route("/api/v1/system")
def system():
    disk = shutil.disk_usage(resolve_path(""))
    stats = frame().library.stats()
    payload = {
        "storage": {"total": disk.total, "used": disk.used, "free": disk.free,
                    "photos_bytes": _dir_size(frame().library.photo_dir()), "photos_count": stats["count"]},
        "memory": None,
        "model": _pi_model(),
    }
    try:
        import psutil
        memory = psutil.virtual_memory()
        payload["memory"] = {"total": memory.total, "available": memory.available}
    except Exception:
        pass
    return jsonify(payload)


@settings_bp.route("/api/v1/system/power", methods=["POST"])
def system_power():
    action = (request.get_json(silent=True) or {}).get("action")
    if action not in ("reboot", "poweroff"):
        return error("Action invalide.")
    if not shutil.which("systemctl"):
        return error("Impossible sur cet appareil.", 501)
    logger.info(f"Power action requested from the app: {action}")
    threading.Timer(2, lambda: subprocess.run(["systemctl", action], capture_output=True)).start()
    return jsonify({"success": True})


# --- access (home network, Tailscale) ------------------------------------------

def _request_is_https():
    # behind `tailscale serve` the app sees plain HTTP from 127.0.0.1
    return (request.is_secure or request.headers.get("X-Forwarded-Proto") == "https"
            or request.host.split(":")[0].endswith(".ts.net"))


def _access_payload(remote=None):
    config = device_config()
    if remote is None:
        if not welcome.remote_enabled(config):
            remote = {"state": "off"}
        else:
            remote = welcome.remote_state(config) or {"state": "absent"}
    try:
        port = int(request.environ.get("SERVER_PORT") or 80)
    except ValueError:
        port = 80
    return {"local": remote_access.local_info(port), "remote": remote, "https": _request_is_https()}


@settings_bp.route("/api/v1/access")
def access():
    return jsonify(_access_payload())


@settings_bp.route("/api/v1/access/connect", methods=["POST"])
def access_connect():
    config = device_config()
    if not welcome.remote_enabled(config) or not remote_access.tailscale_installed():
        return error("Tailscale n'est pas installé sur le cadre.")
    remote = welcome.remote_state(config, start_login=True)
    if remote["state"] == "needs_login":
        remote_access.watch_login(lambda: None)   # enables HTTPS once the login is done
    if remote["state"] == "needs_login" and not remote.get("auth_url"):
        return error("Tailscale ne répond pas, réessaie dans un instant.", 503, **_access_payload(remote))
    return jsonify({"success": True, **_access_payload(remote)})


# --- Wi-Fi -------------------------------------------------------------------

def _wifi_payload(scan=False):
    status = wifi.status()
    payload = {"available": status["available"], "current": status["ssid"], "signal": status["signal"],
               "last_switch": status["last_switch"], "saved": [], "networks": None}
    if not status["available"]:
        return payload
    try:
        payload["saved"] = wifi.saved()
        if scan:
            payload["networks"] = wifi.scan()
    except wifi.WifiError as e:
        payload["error"] = str(e)
    return payload


@settings_bp.route("/api/v1/wifi")
def wifi_get():
    return jsonify(_wifi_payload(scan=request.args.get("scan") == "1"))


@settings_bp.route("/api/v1/wifi", methods=["POST"])
def wifi_add():
    if not wifi.available():
        return error("La gestion du Wi-Fi n'est pas disponible sur cet appareil.", 501)
    data = request.get_json(silent=True) or {}
    try:
        name = wifi.add(data.get("ssid"), data.get("password") or "", bool(data.get("hidden")))
        switching = wifi.switch(name) if data.get("connect") else None
    except wifi.WifiError as e:
        return error(str(e))
    return jsonify({"success": True, "switching": switching, **_wifi_payload()})


@settings_bp.route("/api/v1/wifi/connect", methods=["POST"])
def wifi_connect():
    if not wifi.available():
        return error("La gestion du Wi-Fi n'est pas disponible sur cet appareil.", 501)
    try:
        switching = wifi.switch((request.get_json(silent=True) or {}).get("name"))
    except wifi.WifiError as e:
        return error(str(e))
    return jsonify({"success": True, "switching": switching})


@settings_bp.route("/api/v1/wifi/<path:name>", methods=["DELETE"])
def wifi_forget(name):
    if not wifi.available():
        return error("La gestion du Wi-Fi n'est pas disponible sur cet appareil.", 501)
    try:
        wifi.forget(name)
    except wifi.WifiError as e:
        return error(str(e))
    return jsonify({"success": True, **_wifi_payload()})
