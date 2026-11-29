"""Widgets API.

Routes:
    GET  /api/v1/widgets                 widgets, their settings and the shared sources (place, calendars)
    PUT  /api/v1/widgets/sources         {"location", "calendars"}
    PUT  /api/v1/widgets/<id>            widget settings
    POST /api/v1/widgets/<id>/preview    draw it now (not on the frame); returns its image URL
    GET  /api/v1/widgets/<id>/image      last drawing
    POST /api/v1/widgets/<id>/display    {"pin"}: show it on the frame
    GET  /api/v1/places?q=               town search (offline)
"""

import logging

from flask import Blueprint, jsonify, request, send_file

from blueprints.common import app_wrap, busy_response, error, frame, job_response, widget_preview_url
from frame.core import FrameError
from frame.places import places
from widgets import all_widgets, get_widget
from widgets.sources import SourceError, _fetch_calendar

logger = logging.getLogger(__name__)
widgets_bp = Blueprint("widgets", __name__)

CALENDAR_COLORS = ("red", "blue", "green", "yellow", "black")
MAX_CALENDARS = 6


def _missing(widget, sources, photo_count):
    missing = []
    if "location" in widget.needs and not sources["location"]:
        missing.append("location")
    if "calendars" in widget.needs and not sources["calendars"]:
        missing.append("calendars")
    if "photos" in widget.needs and not photo_count:
        missing.append("photos")
    # the dashboard works with either source
    if widget.id == "today" and len(missing) < 2:
        missing = []
    return missing


def _payload():
    f = frame()
    sources = f.sources()
    photo_count = len(f.library.photos())
    return {
        "widgets": [{
            "id": w.id, "name": w.name, "description": w.description, "needs": list(w.needs),
            "fields": w.all_fields(), "settings": f.widget_settings(w.id),
            "preview_url": widget_preview_url(w.id), "missing": _missing(w, sources, photo_count),
        } for w in all_widgets().values()],
        "location": sources["location"],
        "calendars": [{**c, "url": _mask(c["url"])} for c in sources["calendars"]],
        "colors": CALENDAR_COLORS,
    }


def _mask(url):
    """Calendar links are secret: only their start is sent back to the app."""
    return url[:32] + "…" if len(url) > 36 else url


@widgets_bp.route("/api/v1/widgets")
def widgets_list():
    return jsonify(_payload())


@widgets_bp.route("/api/v1/widgets/sources", methods=["PUT"])
def widgets_sources():
    f = frame()
    data = request.get_json(silent=True) or {}
    current = f.sources()
    updates = {}
    if "location" in data:
        loc = data["location"]
        if loc is None:
            updates["location"] = None
        else:
            try:
                lat, lon = float(loc["lat"]), float(loc["lon"])
                name = str(loc.get("name") or "").strip()[:60]
            except (TypeError, KeyError, ValueError):
                return error("Lieu invalide.")
            if not (-90 <= lat <= 90 and -180 <= lon <= 180) or not name:
                return error("Lieu invalide.")
            updates["location"] = {"name": name, "country": str(loc.get("country") or "")[:60], "lat": lat, "lon": lon}
    if "calendars" in data:
        items = data["calendars"]
        if not isinstance(items, list) or len(items) > MAX_CALENDARS:
            return error("Calendriers invalides.")
        known = {_mask(c["url"]): c["url"] for c in current["calendars"]}
        calendars = []
        for item in items:
            url = str(item.get("url") or "").strip()
            url = known.get(url, url)          # unchanged (masked) links keep their full value
            name = str(item.get("name") or "").strip()[:40] or "Calendrier"
            color = item.get("color") if item.get("color") in CALENDAR_COLORS else "blue"
            if not url.startswith(("https://", "http://", "webcal://")):
                return error(f"« {name} » : le lien doit commencer par https:// ou webcal://")
            if url not in known.values():
                try:
                    _fetch_calendar(url)
                except SourceError as e:
                    return error(f"« {name} » : {e}")
            calendars.append({"name": name, "url": url, "color": color})
        updates["calendars"] = calendars
    f.save_sources(**updates)
    return jsonify({"success": True, **_payload()})


@widgets_bp.route("/api/v1/widgets/<widget_id>", methods=["PUT"])
def widget_settings(widget_id):
    if not get_widget(widget_id):
        return error("Widget inconnu.", 404)
    try:
        frame().save_widget_settings(widget_id, request.get_json(silent=True) or {})
    except ValueError as e:
        return error(str(e))
    return jsonify({"success": True, **_payload()})


@widgets_bp.route("/api/v1/widgets/<widget_id>/preview", methods=["POST"])
def widget_preview(widget_id):
    if not get_widget(widget_id):
        return error("Widget inconnu.", 404)
    try:
        frame().render_widget(widget_id)
    except FrameError as e:
        return error(str(e), 422)
    return jsonify({"success": True, "preview_url": widget_preview_url(widget_id)})


@widgets_bp.route("/api/v1/widgets/<widget_id>/image")
def widget_image(widget_id):
    if not get_widget(widget_id):
        return error("Widget inconnu.", 404)
    path = frame().widget_preview_path(widget_id)
    try:
        return send_file(path, mimetype="image/png", max_age=31536000)
    except FileNotFoundError:
        return error("Pas encore d'aperçu.", 404)


@widgets_bp.route("/api/v1/widgets/<widget_id>/display", methods=["POST"])
def widget_display(widget_id):
    widget = get_widget(widget_id)
    if not widget:
        return error("Widget inconnu.", 404)
    f = frame()
    if f.jobs.busy():
        return busy_response()
    pin_choice = (request.get_json(silent=True) or {}).get("pin") or "none"
    try:
        job = f.start_display(lambda: f.render_item(f"widget:{widget_id}"), widget.name, pin_choice,
                              preview_url=widget_preview_url(widget_id), wrap=app_wrap())
    except FrameError as e:
        return error(str(e))
    return job_response(job)


@widgets_bp.route("/api/v1/places")
def places_search():
    return jsonify({"places": places.search(request.args.get("q", ""))})
