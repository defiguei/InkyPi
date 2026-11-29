"""Mobile web app (PWA) for InkyPi.

Everything specific to the PWA lives in this blueprint, pwa_store.py,
templates/pwa.html and static/pwa/, so upstream files stay untouched
(apart from registering the blueprint in inkypi.py).

Routes:
    GET    /app/                          the installable web app
    GET    /app/manifest.webmanifest      web app manifest
    GET    /app/sw.js                     service worker (scope /app/)
    GET    /api/v1/status                 frame status (current image, job, pin, next change)
    POST   /api/v1/display                upload a photo and show it (multipart)
    GET    /api/v1/photos                 photos sent from the app, newest first
    GET    /api/v1/photos/<id>/thumb      photo thumbnail
    POST   /api/v1/photos/<id>/display    show a previous photo again
    DELETE /api/v1/photos/<id>            forget a photo
    GET    /api/v1/playlists              playlists and their plugin instances
    POST   /api/v1/playlists/display      show one plugin instance now
    POST   /api/v1/playlists/next         show the next item of the active playlist
    DELETE /api/v1/pin                    release a pinned display
    GET    /api/v1/settings               image settings (contrast, colours...) and panel info
    POST   /api/v1/settings               save them, optionally redisplay the current image
    POST   /api/v1/settings/preview       PNG simulating the current image on the panel
    GET    /api/v1/system                 SD card space, photos, memory, Pi model
    GET    /api/v1/access                 home address, Wi-Fi, Tailscale state and HTTPS address
    POST   /api/v1/access/connect         start the Tailscale login / enable HTTPS
    POST   /api/v1/screen/welcome         show the welcome screen (QR codes) on the frame
    POST   /api/v1/screen/test            show a colour test pattern on the frame

A colour e-ink refresh can take well over a minute, so display requests
answer 202 right away and the screen is updated by a background thread.
The app follows progress through the "job" field of /api/v1/status.
"""

import io
import json
import logging
import os
import re
import shutil
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytz
from flask import (Blueprint, Response, current_app, jsonify, redirect,
                   render_template, request, send_file, url_for)
from PIL import Image, ImageOps

from blueprints import pwa_store as pwa_store_module
from display.eink_palette import DEFAULT_STRENGTH, panel_for
from plugins.plugin_registry import get_plugin_instance
from refresh_task import ManualRefresh, PlaylistRefresh, RefreshTask
from utils import remote_access, welcome
from utils.app_utils import resolve_path
from utils.setup_screen import frame_size, test_pattern

logger = logging.getLogger(__name__)
pwa_bp = Blueprint("pwa", __name__)

# Bump when the app shell (html/js/css/icons) changes, so phones pick up the new version.
PWA_VERSION = "7"

MAX_UPLOAD_BYTES = 25 * 1024 * 1024   # the app resizes on the phone; this is only a safety net
UPLOAD_PLUGIN_ID = "image_upload"     # upstream plugin reused to render photos
FIT_MODES = {"cover", "contain"}
BACKGROUNDS = {"blur": None, "white": "#ffffff", "black": "#000000"}
PIN_CHOICES = {"none", "1h", "tomorrow", "forever"}
MORNING_HOUR = 7                      # "until tomorrow morning"
PHOTO_ID = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{8}$")
KEEP_UPLOADS = pwa_store_module.KEEP_PHOTOS


def _store():
    return pwa_store_module.store


@pwa_bp.record_once
def _install_pin_guard(state):
    pwa_store_module.install_pin_guard(RefreshTask)


# --- helpers -----------------------------------------------------------------

def _display_size(device_config):
    """Width/height of the picture as seen on the frame (orientation applied)."""
    width, height = device_config.get_resolution()
    if device_config.get_config("orientation") == "vertical":
        width, height = height, width
    return width, height


def _device_now(device_config):
    tz_name = device_config.get_config("timezone", default=None) or "UTC"
    try:
        return datetime.now(pytz.timezone(tz_name))
    except pytz.UnknownTimeZoneError:
        return datetime.now(timezone.utc)


def _pin_until(choice, device_config):
    """Expiry for a pin choice ('forever' -> None). Only called for choices other than 'none'."""
    now = _device_now(device_config)
    if choice == "1h":
        return now + timedelta(hours=1)
    if choice == "tomorrow":
        morning = now.replace(hour=MORNING_HOUR, minute=0, second=0, microsecond=0)
        return morning if now < morning else morning + timedelta(days=1)
    return None


def _save_upload(file_storage, device_config):
    """Decode, normalise (EXIF rotation, RGB, size) and save the upload as JPEG; returns its id.

    Phones already resize before sending, but a raw photo (or a HEIC that the
    phone could not decode) may still arrive: keep memory use low by asking the
    JPEG decoder for a reduced size and capping the stored size.
    """
    width, height = _display_size(device_config)
    max_side = 2 * max(width, height)
    photo_id = f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}"

    with Image.open(file_storage.stream) as img:
        img.draft("RGB", (max_side, max_side))   # cheap downscale while decoding (JPEG only)
        img = ImageOps.exif_transpose(img)
        if img.mode != "RGB":
            img = img.convert("RGB")
        img.thumbnail((max_side, max_side), Image.LANCZOS)
        img.save(_store().photo_path(photo_id), "JPEG", quality=90)

    _store().ensure_thumb(photo_id)
    return photo_id


def _photo_action(photo):
    settings = {
        "imageFiles[]": [_store().photo_path(photo["id"])],
        "padImage": "true" if photo["fit"] == "contain" else "false",
        "backgroundOption": "blur" if photo["background"] == "blur" else "color",
        "backgroundColor": BACKGROUNDS.get(photo["background"]) or "#ffffff",
    }
    return ManualRefresh(UPLOAD_PLUGIN_ID, settings)


def _show_now(action):
    """Same path as upstream's /update_now: go through the refresh task when it runs."""
    device_config = current_app.config["DEVICE_CONFIG"]
    refresh_task = current_app.config["REFRESH_TASK"]

    if refresh_task.running:
        refresh_task.manual_update(action)
        return

    plugin_config = device_config.get_plugin(action.get_plugin_id())
    if not plugin_config:
        raise ValueError(f"Plugin '{action.get_plugin_id()}' not found")
    plugin = get_plugin_instance(plugin_config)
    image = action.execute(plugin, device_config, _device_now(device_config))
    current_app.config["DISPLAY_MANAGER"].display_image(
        image, image_settings=plugin_config.get("image_settings", []))


def _thumb_url(photo_id):
    return url_for("pwa.photo_thumb", photo_id=photo_id)


def _photo_view(photo):
    return {
        "id": photo["id"],
        "created": photo["created"],
        "fit": photo["fit"],
        "background": photo["background"],
        "thumb_url": _thumb_url(photo["id"]),
    }


def _instance_image_url(device_config, playlist, instance):
    path = os.path.join(device_config.plugin_image_dir, instance.get_image_path())
    if not os.path.exists(path):
        return None
    return url_for("plugin.plugin_instance_image", playlist_name=playlist.name,
                   plugin_id=instance.plugin_id, instance_name=instance.name,
                   v=int(os.path.getmtime(path)))


def _plugin_name(device_config, plugin_id):
    plugin = device_config.get_plugin(plugin_id) or {}
    return plugin.get("display_name") or plugin_id


# --- display jobs ------------------------------------------------------------

class DisplayJobs:
    """Tracks the single in-flight display job (an e-ink panel shows one image at a time)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._job = None
        self._last_duration = None   # seconds taken by the last successful job, used as an estimate

    def busy(self):
        with self._lock:
            return self._job is not None and self._job["state"] == "processing"

    def start(self, app, action, label=None, preview_url=None, on_success=None):
        """Start a background job; returns its public view, or None if one is already running.

        `action` is a refresh action, or a callable that drives the display itself.
        """
        with self._lock:
            if self._job is not None and self._job["state"] == "processing":
                return None
            job = {
                "id": uuid.uuid4().hex[:12],
                "state": "processing",
                "label": label,
                "preview_url": preview_url,
                "started": time.monotonic(),
                "finished": None,
                "error": None,
                "estimate": self._last_duration,
            }
            self._job = job

        threading.Thread(target=self._run, args=(app, job, action, on_success),
                         name=f"pwa-display-{job['id']}", daemon=True).start()
        return self.view()

    def _run(self, app, job, action, on_success):
        with app.app_context():
            try:
                if callable(action):
                    action()
                else:
                    _show_now(action)
                if on_success:
                    on_success()
                error = None
            except Exception as e:
                logger.exception("PWA display failed")
                error = f"Échec de l'affichage : {e}"

        with self._lock:
            job["finished"] = time.monotonic()
            duration = job["finished"] - job["started"]
            if error:
                job["state"], job["error"] = "error", error
            else:
                job["state"] = "done"
                self._last_duration = duration
        logger.info(f"PWA display job {job['id']} ({job['label']}) {job['state']} in {duration:.1f}s")

    def view(self):
        with self._lock:
            job = self._job
            if job is None:
                return None
            end = job["finished"] or time.monotonic()
            return {
                "id": job["id"],
                "state": job["state"],
                "label": job["label"],
                "preview_url": job["preview_url"],
                "elapsed_seconds": round(end - job["started"], 1),
                "estimate_seconds": round(job["estimate"]) if job["estimate"] is not None else None,
                "error": job["error"],
            }


display_jobs = DisplayJobs()


def _busy_response():
    return jsonify({
        "success": False,
        "error": "Le cadre est déjà en train d'afficher une image. Réessaie quand c'est fini.",
        "job": display_jobs.view(),
    }), 409


def _start_job(action, label, pin_choice="none", photo_id=None, preview_url=None):
    """Start a display job; the pin is applied (or released) only once the screen shows the image."""
    device_config = current_app.config["DEVICE_CONFIG"]
    if pin_choice == "none":
        on_success = _store().clear_pin
    else:
        until = _pin_until(pin_choice, device_config)
        on_success = lambda: _store().set_pin(until, photo_id)

    job = display_jobs.start(current_app._get_current_object(), action, label=label,
                             preview_url=preview_url, on_success=on_success)
    if job is None:
        return _busy_response()
    return jsonify({"success": True, "job": job, "status": _status_payload()}), 202


def _pin_choice(value):
    value = value or "none"
    return value if value in PIN_CHOICES else None


# --- status ------------------------------------------------------------------

def _git_commit():
    """Short hash of the deployed commit, read from .git without running git (the app runs as root)."""
    # realpath: on the Pi, src is reached through the /usr/local/inkypi/src symlink
    git_dir = os.path.join(os.path.dirname(os.path.realpath(resolve_path(""))), ".git")
    try:
        with open(os.path.join(git_dir, "HEAD"), encoding="utf-8") as f:
            head = f.read().strip()
        if not head.startswith("ref: "):
            return head[:7]
        ref = head[5:]
        ref_path = os.path.join(git_dir, *ref.split("/"))
        if os.path.exists(ref_path):
            with open(ref_path, encoding="utf-8") as f:
                return f.read().strip()[:7]
        with open(os.path.join(git_dir, "packed-refs"), encoding="utf-8") as f:
            for line in f:
                if line.rstrip().endswith(" " + ref):
                    return line[:7]
    except OSError:
        pass
    return None


def _deploy_info():
    """Deployed version and the last auto-update outcome (written by install/autoupdate)."""
    info = {"commit": _git_commit(), "autoupdate": None}
    try:
        with open(resolve_path(os.path.join("config", "autoupdate.json")), encoding="utf-8") as f:
            data = json.load(f)
        info["autoupdate"] = {key: data.get(key) for key in ("result", "message", "time")}
    except (OSError, ValueError):
        pass
    return info


def _next_change(device_config, pin):
    """When the playlist should next replace the image (approximate), or None."""
    if pin is not None:
        return None
    playlist = device_config.get_playlist_manager().determine_active_playlist(_device_now(device_config))
    if not playlist or not playlist.plugins:
        return None
    interval = device_config.get_config("plugin_cycle_interval_seconds", default=None) or 3600
    last = device_config.get_refresh_info().get_refresh_datetime()
    if last is None:
        return None
    return (last + timedelta(seconds=interval)).isoformat()


def _status_payload():
    device_config = current_app.config["DEVICE_CONFIG"]
    width, height = _display_size(device_config)

    refresh = device_config.get_refresh_info().to_dict()
    refresh.pop("image_hash", None)

    image_url = None
    if os.path.exists(device_config.current_image_file):
        version = int(os.path.getmtime(device_config.current_image_file))
        image_url = url_for("main.get_current_image", v=version)

    pin = _store().pin()
    return {
        "name": device_config.get_config("name", default=None) or "InkyPi",
        "width": width,
        "height": height,
        "orientation": device_config.get_config("orientation", default="horizontal"),
        "cycle_interval_seconds": device_config.get_config("plugin_cycle_interval_seconds", default=None),
        "refresh": refresh,
        "current_image": image_url,
        "job": display_jobs.view(),
        "pin": {"until": pin.get("until")} if pin else None,
        "next_change": _next_change(device_config, pin),
        "deploy": _deploy_info(),
        "pwa_version": PWA_VERSION,
    }


# --- app shell ---------------------------------------------------------------

@pwa_bp.route("/app")
def app_redirect():
    return redirect(url_for("pwa.app_page"))


@pwa_bp.route("/app/")
def app_page():
    return render_template("pwa.html", version=PWA_VERSION)


@pwa_bp.route("/app/manifest.webmanifest")
def manifest():
    device_config = current_app.config["DEVICE_CONFIG"]
    name = device_config.get_config("name", default=None) or "InkyPi"

    def icon(size, purpose):
        suffix = "-maskable" if purpose == "maskable" else ""
        return {
            "src": url_for("static", filename=f"pwa/icons/icon-{size}{suffix}.png"),
            "sizes": f"{size}x{size}",
            "type": "image/png",
            "purpose": purpose,
        }

    response = jsonify({
        "name": name,
        "short_name": "InkyPi",
        "description": "Piloter le cadre e-ink InkyPi",
        "id": "/app/",
        "start_url": "/app/",
        "scope": "/app/",
        "display": "standalone",
        "orientation": "portrait",
        "background_color": "#f4f1ea",
        "theme_color": "#1f2a2e",
        "lang": "fr",
        "icons": [icon(192, "any"), icon(512, "any"), icon(512, "maskable")],
    })
    response.mimetype = "application/manifest+json"
    return response


@pwa_bp.route("/app/sw.js")
def service_worker():
    # Served under /app/ so its scope covers the app only, not the upstream UI.
    # The version is injected so a PWA_VERSION bump refreshes the phone's cache.
    with open(resolve_path(os.path.join("static", "pwa", "sw.js")), encoding="utf-8") as f:
        script = f.read().replace("__PWA_VERSION__", PWA_VERSION)
    return Response(script, mimetype="application/javascript", headers={"Cache-Control": "no-cache"})


# --- API: status & upload ----------------------------------------------------

@pwa_bp.route("/api/v1/status")
def status():
    return jsonify(_status_payload())


@pwa_bp.route("/api/v1/display", methods=["POST"])
def display():
    device_config = current_app.config["DEVICE_CONFIG"]

    if request.content_length and request.content_length > MAX_UPLOAD_BYTES:
        return jsonify({"success": False, "error": "Image trop lourde (25 Mo max)."}), 413

    file = request.files.get("image")
    if not file or not file.filename:
        return jsonify({"success": False, "error": "Aucune image reçue."}), 400

    fit = request.form.get("fit", "cover")
    background = request.form.get("background", "blur")
    pin_choice = _pin_choice(request.form.get("pin"))
    if fit not in FIT_MODES or background not in BACKGROUNDS or pin_choice is None:
        return jsonify({"success": False, "error": "Options d'affichage invalides."}), 400

    if display_jobs.busy():
        return _busy_response()

    try:
        photo_id = _save_upload(file, device_config)
    except Exception as e:
        logger.warning(f"Rejected PWA upload '{file.filename}': {e}")
        return jsonify({"success": False, "error": "Fichier illisible : ce n'est pas une image prise en charge."}), 400

    _store().add_photo(photo_id, fit, background)
    photo = _store().get_photo(photo_id)
    logger.info(f"PWA photo saved: {photo_id}")
    return _start_job(_photo_action(photo), "Photo", pin_choice, photo_id, _thumb_url(photo_id))


# --- API: photo history ------------------------------------------------------

def _find_photo(photo_id):
    if not PHOTO_ID.match(photo_id):
        return None
    return _store().get_photo(photo_id)


@pwa_bp.route("/api/v1/photos")
def photos():
    return jsonify({"photos": [_photo_view(p) for p in _store().photos()]})


@pwa_bp.route("/api/v1/photos/<photo_id>/thumb")
def photo_thumb(photo_id):
    if not _find_photo(photo_id):
        return jsonify({"error": "Photo introuvable."}), 404
    path = _store().ensure_thumb(photo_id)
    if not path:
        return jsonify({"error": "Photo introuvable."}), 404
    return send_file(path, mimetype="image/jpeg", max_age=31536000)   # ids are never reused


@pwa_bp.route("/api/v1/photos/<photo_id>/display", methods=["POST"])
def photo_display(photo_id):
    photo = _find_photo(photo_id)
    if not photo or not os.path.exists(_store().photo_path(photo_id)):
        return jsonify({"success": False, "error": "Photo introuvable."}), 404
    pin_choice = _pin_choice((request.get_json(silent=True) or {}).get("pin"))
    if pin_choice is None:
        return jsonify({"success": False, "error": "Option d'épinglage invalide."}), 400
    if display_jobs.busy():
        return _busy_response()
    return _start_job(_photo_action(photo), "Photo", pin_choice, photo_id, _thumb_url(photo_id))


@pwa_bp.route("/api/v1/photos/<photo_id>", methods=["DELETE"])
def photo_delete(photo_id):
    if not _find_photo(photo_id) or not _store().delete_photo(photo_id):
        return jsonify({"success": False, "error": "Photo introuvable."}), 404
    return jsonify({"success": True})


# --- API: playlists ----------------------------------------------------------

@pwa_bp.route("/api/v1/playlists")
def playlists():
    device_config = current_app.config["DEVICE_CONFIG"]
    manager = device_config.get_playlist_manager()
    active = manager.determine_active_playlist(_device_now(device_config))

    result = []
    for playlist in manager.playlists:
        result.append({
            "name": playlist.name,
            "start_time": playlist.start_time,
            "end_time": playlist.end_time,
            "active": active is not None and playlist.name == active.name,
            "plugins": [{
                "plugin_id": inst.plugin_id,
                "name": inst.name,
                "plugin_name": _plugin_name(device_config, inst.plugin_id),
                "icon_url": url_for("plugin.image", plugin_id=inst.plugin_id, filename="icon.png"),
                "image_url": _instance_image_url(device_config, playlist, inst),
                "latest_refresh": inst.latest_refresh_time,
            } for inst in playlist.plugins],
        })

    return jsonify({
        "playlists": result,
        "cycle_interval_seconds": device_config.get_config("plugin_cycle_interval_seconds", default=None) or 3600,
        "manage_url": url_for("playlist.playlists"),
    })


@pwa_bp.route("/api/v1/playlists/display", methods=["POST"])
def playlist_display():
    device_config = current_app.config["DEVICE_CONFIG"]
    data = request.get_json(silent=True) or {}
    playlist = device_config.get_playlist_manager().get_playlist(data.get("playlist") or "")
    instance = playlist.find_plugin(data.get("plugin_id"), data.get("instance")) if playlist else None
    if not instance:
        return jsonify({"success": False, "error": "Élément de playlist introuvable."}), 404
    if display_jobs.busy():
        return _busy_response()
    label = f"{_plugin_name(device_config, instance.plugin_id)} · {instance.name}"
    return _start_job(PlaylistRefresh(playlist, instance, force=True), label,
                      preview_url=_instance_image_url(device_config, playlist, instance))


@pwa_bp.route("/api/v1/playlists/next", methods=["POST"])
def playlist_next():
    device_config = current_app.config["DEVICE_CONFIG"]
    playlist = device_config.get_playlist_manager().determine_active_playlist(_device_now(device_config))
    if not playlist or not playlist.plugins:
        return jsonify({"success": False, "error": "Aucune playlist active avec du contenu."}), 409
    if display_jobs.busy():
        return _busy_response()
    instance = playlist.get_next_plugin()
    label = f"{_plugin_name(device_config, instance.plugin_id)} · {instance.name}"
    return _start_job(PlaylistRefresh(playlist, instance, force=True), label,
                      preview_url=_instance_image_url(device_config, playlist, instance))


# --- API: pin ----------------------------------------------------------------

@pwa_bp.route("/api/v1/pin", methods=["DELETE"])
def pin_release():
    _store().clear_pin()
    return jsonify({"success": True, "status": _status_payload()})


# --- API: image settings -----------------------------------------------------

# name -> (min, max, default); the same ranges as upstream's settings page
IMAGE_SETTINGS = {
    "brightness": (0.0, 2.0, 1.0),
    "contrast": (0.0, 2.0, 1.0),
    "saturation": (0.0, 2.0, 1.0),
    "sharpness": (0.0, 2.0, 1.0),
}


def _settings_payload():
    device_config = current_app.config["DEVICE_CONFIG"]
    stored = device_config.get_config("image_settings", default=None) or {}
    display_type = device_config.get_config("display_type", default=None)
    panel = panel_for(display_type)
    return {
        "image": {key: float(stored.get(key, default)) for key, (_, _, default) in IMAGE_SETTINGS.items()},
        "color_strength": float(device_config.get_config("eink_color_strength", default=DEFAULT_STRENGTH)),
        "clear_before_display": bool(device_config.get_config("clear_before_display", default=False)),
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
    if "clear_before_display" in data:
        if not isinstance(data["clear_before_display"], bool):
            raise ValueError
        parsed["clear_before_display"] = data["clear_before_display"]
    return parsed


def _redisplay_current():
    """Show the current image again with the new settings (same image: the playlist would skip it)."""
    device_config = current_app.config["DEVICE_CONFIG"]
    with Image.open(device_config.current_image_file) as img:
        image = img.copy()
    _show_on_frame(image)


@pwa_bp.route("/api/v1/settings")
def settings_get():
    return jsonify(_settings_payload())


@pwa_bp.route("/api/v1/settings", methods=["POST"])
def settings_save():
    device_config = current_app.config["DEVICE_CONFIG"]
    data = request.get_json(silent=True) or {}
    try:
        parsed = _parse_settings(data)
    except (ValueError, TypeError, KeyError):
        return jsonify({"success": False, "error": "Réglages invalides."}), 400

    redisplay = bool(data.get("redisplay"))
    if redisplay:
        if not os.path.exists(device_config.current_image_file):
            return jsonify({"success": False, "error": "Aucune image à réafficher."}), 400
        if display_jobs.busy():
            return _busy_response()

    if "image" in parsed:
        # keep keys this app does not manage (e.g. inky_saturation)
        image_settings = dict(device_config.get_config("image_settings", default=None) or {})
        image_settings.update(parsed["image"])
        device_config.update_value("image_settings", image_settings)
    if "color_strength" in parsed:
        device_config.update_value("eink_color_strength", parsed["color_strength"])
    if "clear_before_display" in parsed:
        device_config.update_value("clear_before_display", parsed["clear_before_display"])
    device_config.write_config()
    logger.info(f"PWA settings saved: {parsed}")

    payload = {"success": True, "settings": _settings_payload()}
    if redisplay:
        job = display_jobs.start(current_app._get_current_object(), _redisplay_current,
                                 label="Nouveaux réglages")
        if job is None:
            return _busy_response()
        payload.update(job=job, status=_status_payload())
        return jsonify(payload), 202
    return jsonify(payload)


@pwa_bp.route("/api/v1/settings/preview", methods=["POST"])
def settings_preview():
    device_config = current_app.config["DEVICE_CONFIG"]
    data = request.get_json(silent=True) or {}
    try:
        parsed = _parse_settings(data)
    except (ValueError, TypeError, KeyError):
        return jsonify({"success": False, "error": "Réglages invalides."}), 400
    if not os.path.exists(device_config.current_image_file):
        return jsonify({"success": False, "error": "Aucune image affichée pour l'instant."}), 404

    current = _settings_payload()
    enhancement = {**current["image"], **parsed.get("image", {})}
    strength = parsed.get("color_strength", current["color_strength"])
    with Image.open(device_config.current_image_file) as img:
        image = img.convert("RGB")
    preview = current_app.config["DISPLAY_MANAGER"].preview_image(image, enhancement, strength)

    buf = io.BytesIO()
    preview.save(buf, "PNG", compress_level=1)   # dithered pixels: JPEG would blur them
    buf.seek(0)
    return send_file(buf, mimetype="image/png", max_age=0)


# --- API: system (SD card, memory) -------------------------------------------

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


@pwa_bp.route("/api/v1/system")
def system():
    disk = shutil.disk_usage(resolve_path(""))
    payload = {
        "storage": {
            "total": disk.total, "used": disk.used, "free": disk.free,
            "photos_bytes": _dir_size(_store().photo_dir()),
            "photos_count": len(_store().photos()),
            "images_bytes": _dir_size(resolve_path(os.path.join("static", "images"))),
        },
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


# --- API: access (home network, Tailscale) and frame screens -----------------

def _request_is_https():
    # behind `tailscale serve` the app sees plain HTTP from 127.0.0.1
    return (request.is_secure or request.headers.get("X-Forwarded-Proto") == "https"
            or request.host.split(":")[0].endswith(".ts.net"))


def _access_payload(remote=None):
    device_config = current_app.config["DEVICE_CONFIG"]
    if remote is None:
        if not welcome.remote_enabled(device_config):
            remote = {"state": "off"}
        else:
            remote = welcome.remote_state(device_config) or {"state": "absent"}
    try:
        port = int(request.environ.get("SERVER_PORT") or 80)
    except ValueError:
        port = 80
    return {"local": remote_access.local_info(port), "remote": remote, "https": _request_is_https()}


@pwa_bp.route("/api/v1/access")
def access():
    return jsonify(_access_payload())


@pwa_bp.route("/api/v1/access/connect", methods=["POST"])
def access_connect():
    """Start the Tailscale login (or enable HTTPS); the app opens the returned page."""
    device_config = current_app.config["DEVICE_CONFIG"]
    if not welcome.remote_enabled(device_config) or not remote_access.tailscale_installed():
        return jsonify({"success": False, "error": "Tailscale n'est pas installé sur le cadre."}), 400
    remote = welcome.remote_state(device_config, start_login=True)
    if remote["state"] == "needs_login":
        remote_access.watch_login(lambda: None)   # enables HTTPS once the login is done
    if remote["state"] == "needs_login" and not remote.get("auth_url"):
        return jsonify({"success": False, "error": "Tailscale ne répond pas, réessaie dans un instant.",
                        **_access_payload(remote)}), 503
    return jsonify({"success": True, **_access_payload(remote)})


def _show_on_frame(image):
    """Display an image generated by the frame itself (not a plugin), between playlist refreshes."""
    refresh_task = current_app.config["REFRESH_TASK"]
    lock = getattr(refresh_task, "condition", None) or threading.Lock()
    with lock:
        current_app.config["DISPLAY_MANAGER"].display_image(image)


@pwa_bp.route("/api/v1/screen/welcome", methods=["POST"])
def screen_welcome():
    if display_jobs.busy():
        return _busy_response()
    app = current_app._get_current_object()
    device_config = current_app.config["DEVICE_CONFIG"]
    refresh_task = current_app.config["REFRESH_TASK"]
    lock = getattr(refresh_task, "condition", None) or threading.Lock()
    version = _git_commit()

    def run():
        with app.app_context():
            welcome.show(device_config, current_app.config["DISPLAY_MANAGER"], lock, version)

    job = display_jobs.start(app, run, label="Écran d'accueil")
    if job is None:
        return _busy_response()
    return jsonify({"success": True, "job": job, "status": _status_payload()}), 202


@pwa_bp.route("/api/v1/screen/test", methods=["POST"])
def screen_test():
    if display_jobs.busy():
        return _busy_response()
    device_config = current_app.config["DEVICE_CONFIG"]
    image = test_pattern(frame_size(device_config), device_config.get_config("display_type", default=None))
    job = display_jobs.start(current_app._get_current_object(), lambda: _show_on_frame(image),
                             label="Mire de test")
    if job is None:
        return _busy_response()
    return jsonify({"success": True, "job": job, "status": _status_payload()}), 202
