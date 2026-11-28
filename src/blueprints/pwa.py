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

A colour e-ink refresh can take well over a minute, so display requests
answer 202 right away and the screen is updated by a background thread.
The app follows progress through the "job" field of /api/v1/status.
"""

import json
import logging
import os
import re
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytz
from flask import (Blueprint, Response, current_app, jsonify, redirect,
                   render_template, request, send_file, url_for)
from PIL import Image, ImageOps

from blueprints import pwa_store as pwa_store_module
from plugins.plugin_registry import get_plugin_instance
from refresh_task import ManualRefresh, PlaylistRefresh, RefreshTask
from utils.app_utils import resolve_path

logger = logging.getLogger(__name__)
pwa_bp = Blueprint("pwa", __name__)

# Bump when the app shell (html/js/css/icons) changes, so phones pick up the new version.
PWA_VERSION = "4"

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
        """Start a background job; returns its public view, or None if one is already running."""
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
