"""Helpers shared by the app's API blueprints."""

import json
import os

from flask import current_app, jsonify, url_for

from utils.app_utils import resolve_path

# Bump when the app shell (html/js/css/icons) changes, so phones pick up the new version.
PWA_VERSION = "8"


def frame():
    return current_app.config["FRAME"]


def device_config():
    return current_app.config["DEVICE_CONFIG"]


def error(message, status=400, **extra):
    return jsonify({"success": False, "error": message, **extra}), status


def busy_response():
    return error("Le cadre est déjà en train d'afficher une image. Réessaie quand c'est fini.", 409,
                 job=frame().jobs.view())


def app_wrap():
    """Run a background job inside the Flask app context (url_for, current_app...)."""
    app = current_app._get_current_object()

    def wrap(fn):
        with app.app_context():
            fn()
    return wrap


def job_response(job):
    if job is None:
        return busy_response()
    return jsonify({"success": True, "job": job, "status": status_payload()}), 202


def git_commit():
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


def deploy_info():
    """Deployed version and the last auto-update outcome (written by install/autoupdate)."""
    info = {"commit": git_commit(), "autoupdate": None}
    try:
        with open(resolve_path(os.path.join("config", "autoupdate.json")), encoding="utf-8") as f:
            data = json.load(f)
        info["autoupdate"] = {key: data.get(key) for key in ("result", "message", "time")}
    except (OSError, ValueError):
        pass
    return info


def thumb_url(photo_id):
    return url_for("library.photo_thumb", photo_id=photo_id)


def widget_preview_url(widget_id):
    path = frame().widget_preview_path(widget_id)
    if not os.path.exists(path):
        return None
    return url_for("widgets.widget_image", widget_id=widget_id, v=int(os.path.getmtime(path)))


def item_preview_url(kind, item_id):
    if kind == "photo":
        return thumb_url(item_id)
    if kind == "widget":
        return widget_preview_url(item_id)
    return None


def status_payload():
    f = frame()
    config = device_config()
    width, height = f.size()
    image_url = None
    if os.path.exists(config.current_image_file):
        image_url = url_for("pwa.current_image", v=int(os.path.getmtime(config.current_image_file)))

    pin = f.pin()
    current = f.current()
    playlist, forced = f.active_playlist()
    upcoming = None
    if playlist is None and not pin:
        upcoming = upcoming_playlist(f)
    return {
        "name": config.get_config("name", default=None) or "InkyPi",
        "width": width,
        "height": height,
        "orientation": config.get_config("orientation", default="horizontal"),
        "current_image": image_url,
        "current": current,
        "job": f.jobs.view(),
        "pin": {"until": pin.get("until"), "playlist": pin.get("playlist")} if pin else None,
        "playlist": {"id": playlist["id"], "name": playlist["name"], "forced": forced,
                     "frequency": playlist["frequency"]} if playlist else None,
        "upcoming": upcoming,
        "next_change": f.next_change(),
        "deploy": deploy_info(),
        "pwa_version": PWA_VERSION,
    }


def upcoming_playlist(f):
    from frame import playlists as pl
    now = f.now()
    best = None
    for p in f.playlists():
        start = pl.next_start(p, now, horizon_days=60)
        if start and (best is None or start < best[0]):
            best = (start, p)
    if not best:
        return None
    return {"id": best[1]["id"], "name": best[1]["name"], "start": best[0].isoformat()}
