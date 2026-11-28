"""Mobile web app (PWA) for InkyPi.

Everything specific to the PWA lives in this blueprint and in
templates/pwa.html + static/pwa/, so the upstream files stay untouched
(apart from registering the blueprint in inkypi.py).

Routes:
    GET  /app/                     the installable web app
    GET  /app/manifest.webmanifest web app manifest
    GET  /app/sw.js                service worker (scope /app/)
    GET  /api/v1/status            frame status as JSON (includes the display job)
    POST /api/v1/display           upload an image; it is shown in the background

A colour e-ink refresh can take well over a minute, so /api/v1/display
answers 202 right away and the screen is updated by a background thread.
The app follows progress through the "job" field of /api/v1/status.
"""

import glob
import logging
import os
import threading
import time
import uuid

from flask import (Blueprint, Response, current_app, jsonify, redirect,
                   render_template, request, url_for)
from PIL import Image, ImageOps

from plugins.plugin_registry import get_plugin_instance
from refresh_task import ManualRefresh
from utils.app_utils import resolve_path

logger = logging.getLogger(__name__)
pwa_bp = Blueprint("pwa", __name__)

# Bump when the app shell (html/js/css/icons) changes, so phones pick up the new version.
PWA_VERSION = "2"

UPLOAD_DIR = os.path.join("static", "images", "pwa")
MAX_UPLOAD_BYTES = 25 * 1024 * 1024   # the app resizes on the phone; this is only a safety net
KEEP_UPLOADS = 20                     # most recent uploads kept on disk
UPLOAD_PLUGIN_ID = "image_upload"     # upstream plugin reused to render the image
FIT_MODES = {"cover", "contain"}
BACKGROUNDS = {"blur": None, "white": "#ffffff", "black": "#000000"}


def _display_size(device_config):
    """Width/height of the picture as seen on the frame (orientation applied)."""
    width, height = device_config.get_resolution()
    if device_config.get_config("orientation") == "vertical":
        width, height = height, width
    return width, height


def _upload_dir():
    path = resolve_path(UPLOAD_DIR)
    os.makedirs(path, exist_ok=True)
    return path


def _prune_uploads(directory):
    files = sorted(glob.glob(os.path.join(directory, "*.jpg")), key=os.path.getmtime, reverse=True)
    for old in files[KEEP_UPLOADS:]:
        try:
            os.remove(old)
        except OSError as e:
            logger.warning(f"Could not delete old upload {old}: {e}")


def _save_upload(file_storage, device_config):
    """Decode, normalise (EXIF rotation, RGB, size) and save the upload as JPEG.

    Phones already resize before sending, but a raw photo (or a HEIC that the
    phone could not decode) may still arrive: keep memory use low by asking the
    JPEG decoder for a reduced size and capping the stored size.
    """
    width, height = _display_size(device_config)
    max_side = 2 * max(width, height)

    with Image.open(file_storage.stream) as img:
        img.draft("RGB", (max_side, max_side))   # cheap downscale while decoding (JPEG only)
        img = ImageOps.exif_transpose(img)
        if img.mode != "RGB":
            img = img.convert("RGB")
        img.thumbnail((max_side, max_side), Image.LANCZOS)

        directory = _upload_dir()
        name = f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}.jpg"
        path = os.path.join(directory, name)
        img.save(path, "JPEG", quality=90)

    _prune_uploads(directory)
    return path


def _show_now(plugin_id, settings):
    """Same path as upstream's /update_now: go through the refresh task when it runs."""
    device_config = current_app.config["DEVICE_CONFIG"]
    refresh_task = current_app.config["REFRESH_TASK"]

    if refresh_task.running:
        refresh_task.manual_update(ManualRefresh(plugin_id, settings))
        return

    plugin_config = device_config.get_plugin(plugin_id)
    if not plugin_config:
        raise ValueError(f"Plugin '{plugin_id}' not found")
    plugin = get_plugin_instance(plugin_config)
    image = plugin.generate_image(settings, device_config)
    current_app.config["DISPLAY_MANAGER"].display_image(
        image, image_settings=plugin_config.get("image_settings", []))


class DisplayJobs:
    """Tracks the single in-flight display job (an e-ink panel shows one image at a time)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._job = None
        self._last_duration = None   # seconds taken by the last successful job, used as an estimate

    def busy(self):
        with self._lock:
            return self._job is not None and self._job["state"] == "processing"

    def start(self, app, plugin_id, settings):
        """Start a background job; returns its public view, or None if one is already running."""
        with self._lock:
            if self._job is not None and self._job["state"] == "processing":
                return None
            job = {
                "id": uuid.uuid4().hex[:12],
                "state": "processing",
                "started": time.monotonic(),
                "finished": None,
                "error": None,
                "estimate": self._last_duration,
            }
            self._job = job

        threading.Thread(target=self._run, args=(app, job, plugin_id, settings),
                         name=f"pwa-display-{job['id']}", daemon=True).start()
        return self.view()

    def _run(self, app, job, plugin_id, settings):
        with app.app_context():
            try:
                _show_now(plugin_id, settings)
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
        logger.info(f"PWA display job {job['id']} {job['state']} in {duration:.1f}s")

    def view(self):
        with self._lock:
            job = self._job
            if job is None:
                return None
            end = job["finished"] or time.monotonic()
            return {
                "id": job["id"],
                "state": job["state"],
                "elapsed_seconds": round(end - job["started"], 1),
                "estimate_seconds": round(job["estimate"]) if job["estimate"] else None,
                "error": job["error"],
            }


display_jobs = DisplayJobs()


def _status_payload():
    device_config = current_app.config["DEVICE_CONFIG"]
    width, height = _display_size(device_config)

    refresh = device_config.get_refresh_info().to_dict()
    refresh.pop("image_hash", None)

    image_url = None
    if os.path.exists(device_config.current_image_file):
        version = int(os.path.getmtime(device_config.current_image_file))
        image_url = url_for("main.get_current_image", v=version)

    return {
        "name": device_config.get_config("name", default=None) or "InkyPi",
        "width": width,
        "height": height,
        "orientation": device_config.get_config("orientation", default="horizontal"),
        "cycle_interval_seconds": device_config.get_config("plugin_cycle_interval_seconds", default=None),
        "refresh": refresh,
        "current_image": image_url,
        "job": display_jobs.view(),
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


# --- API ---------------------------------------------------------------------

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
    if fit not in FIT_MODES or background not in BACKGROUNDS:
        return jsonify({"success": False, "error": "Options d'affichage invalides."}), 400

    if display_jobs.busy():
        return _busy_response()

    try:
        path = _save_upload(file, device_config)
    except Exception as e:
        logger.warning(f"Rejected PWA upload '{file.filename}': {e}")
        return jsonify({"success": False, "error": "Fichier illisible : ce n'est pas une image prise en charge."}), 400

    settings = {
        "imageFiles[]": [path],
        "padImage": "true" if fit == "contain" else "false",
        "backgroundOption": "blur" if background == "blur" else "color",
        "backgroundColor": BACKGROUNDS[background] or "#ffffff",
    }

    job = display_jobs.start(current_app._get_current_object(), UPLOAD_PLUGIN_ID, settings)
    if job is None:   # another upload slipped in between the busy check and now
        return _busy_response()
    logger.info(f"PWA display job {job['id']} started: {os.path.basename(path)}")
    return jsonify({"success": True, "job": job, "status": _status_payload()}), 202


def _busy_response():
    return jsonify({
        "success": False,
        "error": "Le cadre est déjà en train d'afficher une image. Réessaie quand c'est fini.",
        "job": display_jobs.view(),
    }), 409
