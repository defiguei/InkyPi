"""The frame's web app (PWA): app shell, status and screen controls.

Routes:
    GET    /                              -> /app/
    GET    /app/                          the installable web app
    GET    /app/manifest.webmanifest      web app manifest
    GET    /app/sw.js                     service worker (scope /app/)
    GET    /api/v1/status                 what is on the frame, running job, pin, playlist, next change
    GET    /api/v1/current-image          the image on the frame
    DELETE /api/v1/pin                    release a kept image / playlist
    POST   /api/v1/frame/next             next image of the running playlist
    POST   /api/v1/screen/welcome         welcome screen (QR codes) on the frame
    POST   /api/v1/screen/test            colour test pattern on the frame

The other API routes are in library_api (photos and folders), playlists_api,
widgets_api and settings_api.
"""

import logging
import os

from flask import Blueprint, Response, jsonify, redirect, render_template, send_file, url_for

from blueprints.common import (PWA_VERSION, app_wrap, busy_response, device_config, error, frame, git_commit,
                               job_response, status_payload)
from frame.core import FrameError
from utils import welcome
from utils.app_utils import resolve_path
from utils.setup_screen import test_pattern

logger = logging.getLogger(__name__)
pwa_bp = Blueprint("pwa", __name__)


# --- app shell ---------------------------------------------------------------

@pwa_bp.route("/")
def root():
    # answers 200 (the auto-update health check calls "/"), and sends browsers to the app
    return ('<!DOCTYPE html><meta http-equiv="refresh" content="0; url=/app/">'
            '<a href="/app/">InkyPi</a>', 200, {"Content-Type": "text/html; charset=utf-8"})


@pwa_bp.route("/app")
def app_redirect():
    return redirect(url_for("pwa.app_page"))


@pwa_bp.route("/app/")
def app_page():
    return render_template("pwa.html", version=PWA_VERSION)


@pwa_bp.route("/app/manifest.webmanifest")
def manifest():
    name = device_config().get_config("name", default=None) or "InkyPi"

    def icon(size, purpose):
        suffix = "-maskable" if purpose == "maskable" else ""
        return {"src": url_for("static", filename=f"pwa/icons/icon-{size}{suffix}.png"),
                "sizes": f"{size}x{size}", "type": "image/png", "purpose": purpose}

    response = jsonify({
        "name": name, "short_name": "InkyPi", "description": "Piloter le cadre e-ink InkyPi",
        "id": "/app/", "start_url": "/app/", "scope": "/app/", "display": "standalone",
        "orientation": "portrait", "background_color": "#f4f1ea", "theme_color": "#1f2a2e", "lang": "fr",
        "icons": [icon(192, "any"), icon(512, "any"), icon(512, "maskable")],
    })
    response.mimetype = "application/manifest+json"
    return response


@pwa_bp.route("/app/sw.js")
def service_worker():
    # The version is injected so a PWA_VERSION bump refreshes the phone's cache.
    with open(resolve_path(os.path.join("static", "pwa", "sw.js")), encoding="utf-8") as f:
        script = f.read().replace("__PWA_VERSION__", PWA_VERSION)
    return Response(script, mimetype="application/javascript", headers={"Cache-Control": "no-cache"})


# --- status & controls -------------------------------------------------------

@pwa_bp.route("/api/v1/status")
def status():
    return jsonify(status_payload())


@pwa_bp.route("/api/v1/current-image")
def current_image():
    path = device_config().current_image_file
    if not os.path.exists(path):
        return error("Aucune image.", 404)
    return send_file(path, mimetype="image/png", max_age=0)


@pwa_bp.route("/api/v1/pin", methods=["DELETE"])
def pin_release():
    frame().clear_pin()
    return jsonify({"success": True, "status": status_payload()})


@pwa_bp.route("/api/v1/frame/next", methods=["POST"])
def frame_next():
    if frame().jobs.busy():
        return busy_response()
    try:
        return job_response(frame().show_next_now(wrap=app_wrap()))
    except FrameError as e:
        return error(str(e), 409)


@pwa_bp.route("/api/v1/screen/welcome", methods=["POST"])
def screen_welcome():
    f = frame()
    if f.jobs.busy():
        return busy_response()
    config, version = device_config(), git_commit()

    def show(image):
        f.show_image(image, {"kind": "screen", "id": "welcome", "label": "Écran d'accueil"})

    job = f.jobs.start(lambda: welcome.show(config, show, version), label="Écran d'accueil", wrap=app_wrap())
    return job_response(job)


@pwa_bp.route("/api/v1/screen/test", methods=["POST"])
def screen_test():
    f = frame()
    if f.jobs.busy():
        return busy_response()
    image = test_pattern(f.size(), device_config().get_config("display_type", default=None))
    job = f.jobs.start(lambda: f.show_image(image, {"kind": "screen", "id": "test", "label": "Mire de test"}),
                       label="Mire de test", wrap=app_wrap())
    return job_response(job)
