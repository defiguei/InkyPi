"""Playlists API.

Routes:
    GET    /api/v1/playlists                    playlists with their status (active, scheduled...)
    POST   /api/v1/playlists                    create
    PUT    /api/v1/playlists/<id>               edit (any subset of the fields)
    DELETE /api/v1/playlists/<id>
    POST   /api/v1/playlists/<id>/add           {"photos", "folders", "widgets"}: add to the content
    POST   /api/v1/playlists/<id>/play          {"pin"}: start it now (kept for 1 h, until tomorrow, always)
"""

from flask import Blueprint, jsonify, request

from blueprints.common import app_wrap, busy_response, error, frame, item_preview_url, job_response, thumb_url
from frame import playlists as pl
from frame.core import FrameError
from frame.library import library
from widgets import get_widget

playlists_bp = Blueprint("playlists", __name__)


def _status(playlist, active_id, forced, now):
    naive = now.replace(tzinfo=None)
    if playlist["id"] == active_id:
        return ("forced" if forced else "active"), None
    if not playlist.get("enabled", True):
        return "paused", None
    if pl.is_over(playlist, naive.date()):
        return "over", None
    start = pl.next_start(playlist, now, horizon_days=400)
    if pl.is_active(playlist, naive):
        return "overridden", None          # active by schedule, but a more specific one runs
    return ("scheduled", start.isoformat()) if start else ("idle", None)


def _view(f, playlist, active_id, forced, now, folders):
    items = f.playlist_items(playlist)
    photo_keys = [k[6:] for k in items if k.startswith("photo:")]
    covers = [thumb_url(pid) for pid in photo_keys[:4]]
    status, next_start = _status(playlist, active_id, forced, now)
    return {
        **playlist,
        "photo_count": len(photo_keys),
        "widget_count": len(playlist.get("widgets") or []),
        "folder_names": [folders[i] for i in playlist.get("folders") or [] if i in folders],
        "widget_names": [get_widget(w).name for w in playlist.get("widgets") or [] if get_widget(w)],
        "covers": covers or [item_preview_url("widget", w) for w in (playlist.get("widgets") or [])[:1] if item_preview_url("widget", w)],
        "status": status,
        "next_start": next_start,
    }


def _payload():
    f = frame()
    now = f.now()
    active, forced = f.active_playlist(now)
    folders = {x["id"]: x["name"] for x in library.folders()}
    return {
        "playlists": [_view(f, p, active["id"] if active else None, forced, now, folders) for p in f.playlists()],
        "active": active["id"] if active else None,
        "frequencies": pl.FREQUENCIES,
    }


@playlists_bp.route("/api/v1/playlists")
def playlists_list():
    return jsonify(_payload())


@playlists_bp.route("/api/v1/playlists", methods=["POST"])
def playlist_create():
    try:
        playlist = frame().save_playlist(request.get_json(silent=True) or {})
    except pl.PlaylistError as e:
        return error(str(e))
    return jsonify({"success": True, "playlist": playlist, **_payload()}), 201


@playlists_bp.route("/api/v1/playlists/<playlist_id>", methods=["PUT"])
def playlist_update(playlist_id):
    try:
        playlist = frame().save_playlist(request.get_json(silent=True) or {}, playlist_id)
    except pl.PlaylistError as e:
        return error(str(e))
    if playlist is None:
        return error("Playlist introuvable.", 404)
    return jsonify({"success": True, "playlist": playlist, **_payload()})


@playlists_bp.route("/api/v1/playlists/<playlist_id>", methods=["DELETE"])
def playlist_delete(playlist_id):
    if not frame().delete_playlist(playlist_id):
        return error("Playlist introuvable.", 404)
    return jsonify({"success": True, **_payload()})


@playlists_bp.route("/api/v1/playlists/<playlist_id>/add", methods=["POST"])
def playlist_add(playlist_id):
    f = frame()
    playlist = f.get_playlist(playlist_id)
    if playlist is None:
        return error("Playlist introuvable.", 404)
    data = request.get_json(silent=True) or {}
    merged = {}
    for key in ("photos", "folders", "widgets"):
        extra = data.get(key) or []
        if not isinstance(extra, list):
            return error("Contenu invalide.")
        merged[key] = list(dict.fromkeys((playlist.get(key) or []) + [str(x) for x in extra]))
    try:
        playlist = f.save_playlist(merged, playlist_id)
    except pl.PlaylistError as e:
        return error(str(e))
    return jsonify({"success": True, "playlist": playlist, **_payload()})


@playlists_bp.route("/api/v1/playlists/<playlist_id>/play", methods=["POST"])
def playlist_play(playlist_id):
    f = frame()
    playlist = f.get_playlist(playlist_id)
    if playlist is None:
        return error("Playlist introuvable.", 404)
    if f.jobs.busy():
        return busy_response()
    pin_choice = (request.get_json(silent=True) or {}).get("pin") or "none"
    try:
        job = f.start_display(lambda: _first(f, playlist), playlist["name"], pin_choice,
                              pin_playlist=playlist_id, playlist_id=playlist_id, wrap=app_wrap())
    except FrameError as e:
        return error(str(e))
    return job_response(job)


def _first(f, playlist):
    for _ in range(min(len(f.playlist_items(playlist)), 6) or 1):
        key = f.next_item(playlist)
        if key is None:
            break
        try:
            return f.render_item(key)
        except FrameError:
            continue
    raise FrameError(f"Rien à afficher dans « {playlist['name']} ».")
