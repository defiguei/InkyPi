"""Photo library API: import, folders, moving, display.

Routes:
    GET    /api/v1/library                          photos (with metadata) and folders
    POST   /api/v1/library/import                   add one photo (multipart; the app sends them one by one)
    POST   /api/v1/library/move                     {"ids", "folder": id|null} or {"ids", "new_folder": name}
    POST   /api/v1/library/delete                   {"ids"}
    PATCH  /api/v1/library/photos/<id>              {"fit", "background", "name", "taken"}
    GET    /api/v1/library/photos/<id>/thumb        thumbnail
    GET    /api/v1/library/photos/<id>/image        stored photo (for the detail view)
    POST   /api/v1/library/photos/<id>/display      {"pin"}: show it on the frame
    POST   /api/v1/library/folders                  {"name"}
    PATCH  /api/v1/library/folders/<id>             {"name"}
    DELETE /api/v1/library/folders/<id>[?photos=1]  delete a folder (and its photos)
    POST   /api/v1/display                          import a photo and show it right away (Cadre tab)
"""

import logging
import re
from datetime import datetime

from flask import Blueprint, jsonify, request, send_file, url_for

from blueprints.common import app_wrap, busy_response, error, frame, job_response, thumb_url
from frame import metadata
from frame.core import FrameError
from frame.library import LibraryError, library
from frame.places import place_label

logger = logging.getLogger(__name__)
library_bp = Blueprint("library", __name__)

PHOTO_ID = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{8}$")
MAX_IDS = 5000


def _photo_view(photo):
    return {
        **{k: photo.get(k) for k in ("id", "name", "taken", "taken_approx", "imported", "lat", "lon", "folder",
                                     "fit", "background", "width", "height", "bytes")},
        "place": place_label(photo.get("place")),
        "country": (photo.get("place") or {}).get("country"),
        "thumb_url": thumb_url(photo["id"]),
        "image_url": url_for("library.photo_image", photo_id=photo["id"]),
    }


def _ids(data):
    ids = data.get("ids")
    if not isinstance(ids, list) or not ids or len(ids) > MAX_IDS or not all(isinstance(i, str) and PHOTO_ID.match(i) for i in ids):
        raise LibraryError("Sélection invalide.")
    return ids


def _max_side():
    width, height = frame().size()
    return 2 * max(width, height)


def _import_from_request():
    file = request.files.get("image")
    if not file or not file.filename:
        raise LibraryError("Aucune image reçue.")
    form = request.form
    folder = form.get("folder") or None
    modified = None
    if form.get("modified"):
        try:
            modified = datetime.fromtimestamp(int(form["modified"]) / 1000)
        except (ValueError, OverflowError, OSError):
            modified = None
    try:
        return library.import_image(
            file.stream, _max_side(), name=form.get("name") or file.filename, folder=folder,
            fit=form.get("fit", "cover"), background=form.get("background", "blur"),
            taken=metadata.parse_client_datetime(form.get("taken")),
            lat=metadata.parse_coordinate(form.get("lat"), 90), lon=metadata.parse_coordinate(form.get("lon"), 180),
            modified=modified, source_key=(form.get("source_key") or "")[:200] or None)
    except LibraryError:
        raise
    except Exception as e:
        logger.warning(f"Rejected upload '{file.filename}': {e}")
        raise LibraryError("Fichier illisible : ce n'est pas une image prise en charge.")


# --- library -----------------------------------------------------------------

@library_bp.route("/api/v1/library")
def library_list():
    photos = library.photos()
    return jsonify({"photos": [_photo_view(p) for p in photos], "folders": library.folders(),
                    "stats": library.stats()})


@library_bp.route("/api/v1/library/import", methods=["POST"])
def library_import():
    try:
        photo, created = _import_from_request()
    except LibraryError as e:
        return error(str(e), 400)
    return jsonify({"success": True, "created": created, "photo": _photo_view(photo)}), 201 if created else 200


@library_bp.route("/api/v1/library/move", methods=["POST"])
def library_move():
    data = request.get_json(silent=True) or {}
    try:
        ids = _ids(data)
        if data.get("new_folder"):
            folder = library.create_folder(data["new_folder"])
        elif data.get("folder"):
            folder = library.folder(data["folder"])
            if not folder:
                raise LibraryError("Dossier introuvable.")
        else:
            folder = None
        moved = library.move(ids, folder["id"] if folder else None)
    except LibraryError as e:
        return error(str(e))
    return jsonify({"success": True, "moved": moved, "folder": folder})


@library_bp.route("/api/v1/library/delete", methods=["POST"])
def library_delete():
    try:
        ids = _ids(request.get_json(silent=True) or {})
    except LibraryError as e:
        return error(str(e))
    return jsonify({"success": True, "deleted": library.delete(ids)})


@library_bp.route("/api/v1/library/photos/<photo_id>", methods=["PATCH"])
def photo_update(photo_id):
    data = request.get_json(silent=True) or {}
    try:
        photo = library.update(photo_id, **{k: v for k, v in data.items() if k in ("fit", "background", "name", "taken")})
    except LibraryError as e:
        return error(str(e))
    if photo is None:
        return error("Photo introuvable.", 404)
    return jsonify({"success": True, "photo": _photo_view(photo)})


@library_bp.route("/api/v1/library/photos/<photo_id>/thumb")
def photo_thumb(photo_id):
    path = library.ensure_thumb(photo_id) if PHOTO_ID.match(photo_id) else None
    if not path:
        return error("Photo introuvable.", 404)
    return send_file(path, mimetype="image/jpeg", max_age=31536000)   # ids are never reused


@library_bp.route("/api/v1/library/photos/<photo_id>/image")
def photo_image(photo_id):
    if not PHOTO_ID.match(photo_id) or not library.get(photo_id):
        return error("Photo introuvable.", 404)
    return send_file(library.photo_path(photo_id), mimetype="image/jpeg", max_age=31536000)


def _display_photo(photo_id, pin_choice):
    f = frame()
    if f.jobs.busy():
        return busy_response()
    try:
        job = f.start_display(lambda: f.render_item(f"photo:{photo_id}"), "Photo", pin_choice,
                              preview_url=thumb_url(photo_id), wrap=app_wrap())
    except FrameError as e:
        return error(str(e))
    return job_response(job)


@library_bp.route("/api/v1/library/photos/<photo_id>/display", methods=["POST"])
def photo_display(photo_id):
    if not PHOTO_ID.match(photo_id) or not library.get(photo_id):
        return error("Photo introuvable.", 404)
    return _display_photo(photo_id, (request.get_json(silent=True) or {}).get("pin") or "none")


@library_bp.route("/api/v1/display", methods=["POST"])
def upload_and_display():
    if frame().jobs.busy():
        return busy_response()
    try:
        photo, _ = _import_from_request()
    except LibraryError as e:
        return error(str(e))
    return _display_photo(photo["id"], request.form.get("pin") or "none")


# --- folders -----------------------------------------------------------------

@library_bp.route("/api/v1/library/folders", methods=["POST"])
def folder_create():
    try:
        folder = library.create_folder((request.get_json(silent=True) or {}).get("name"))
    except LibraryError as e:
        return error(str(e))
    return jsonify({"success": True, "folder": folder}), 201


@library_bp.route("/api/v1/library/folders/<folder_id>", methods=["PATCH"])
def folder_rename(folder_id):
    try:
        folder = library.rename_folder(folder_id, (request.get_json(silent=True) or {}).get("name"))
    except LibraryError as e:
        return error(str(e))
    if folder is None:
        return error("Dossier introuvable.", 404)
    return jsonify({"success": True, "folder": folder})


@library_bp.route("/api/v1/library/folders/<folder_id>", methods=["DELETE"])
def folder_delete(folder_id):
    ids = library.delete_folder(folder_id, delete_photos=request.args.get("photos") == "1")
    if ids is None:
        return error("Dossier introuvable.", 404)
    return jsonify({"success": True, "photos": len(ids)})
