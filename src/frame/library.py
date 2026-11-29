"""Photo library: photos with their metadata, organised in folders.

Index in config/library.json, files in static/images/pwa/ (<id>.jpg and
<id>.thumb.jpg; the folder name predates the library). A photo belongs to at
most one folder ("Sans dossier" otherwise).
"""

import glob
import json
import logging
import os
import time
import uuid
from datetime import datetime, timedelta, timezone

from PIL import Image, ImageOps

from frame import metadata
from frame.places import places
from frame.storage import JsonFile
from utils.app_utils import resolve_path

logger = logging.getLogger(__name__)

LIBRARY_FILE = os.path.join("config", "library.json")
LEGACY_FILE = os.path.join("config", "pwa.json")      # photo history of the first app versions
PHOTO_DIR = os.path.join("static", "images", "pwa")
THUMB_SIZE = (360, 360)
JPEG_QUALITY = 88
FIT_MODES = ("cover", "contain")
BACKGROUNDS = ("blur", "white", "black")
MAX_FOLDER_NAME = 60
MAX_PHOTO_NAME = 120


def _now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_photo_id():
    return f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}"


class LibraryError(ValueError):
    pass


class Library(JsonFile):
    def __init__(self):
        super().__init__(LIBRARY_FILE, {"photos": [], "folders": []})

    # ---- files ----------------------------------------------------------------

    @staticmethod
    def photo_dir():
        path = resolve_path(PHOTO_DIR)
        os.makedirs(path, exist_ok=True)
        return path

    def photo_path(self, photo_id):
        return os.path.join(self.photo_dir(), f"{photo_id}.jpg")

    def thumb_path(self, photo_id):
        return os.path.join(self.photo_dir(), f"{photo_id}.thumb.jpg")

    def ensure_thumb(self, photo_id):
        thumb = self.thumb_path(photo_id)
        if os.path.exists(thumb):
            return thumb
        source = self.photo_path(photo_id)
        if not os.path.exists(source):
            return None
        with Image.open(source) as img:
            img.draft("RGB", THUMB_SIZE)
            img = img.convert("RGB")
            img.thumbnail(THUMB_SIZE, Image.LANCZOS)
            img.save(thumb, "JPEG", quality=80)
        return thumb

    # ---- loading & migration --------------------------------------------------

    def on_load(self, data):
        changed = self._migrate_legacy(data)
        changed |= self._adopt_orphans(data)
        if changed:
            self._data = data
            self.save()

    def _migrate_legacy(self, data):
        """Photos sent with the first versions of the app (config/pwa.json)."""
        path = resolve_path(LEGACY_FILE)
        if data.get("legacy_imported") or not os.path.exists(path):
            return False
        try:
            with open(path, encoding="utf-8") as f:
                legacy = json.load(f)
        except Exception:
            legacy = {}
        known = {p["id"] for p in data["photos"]}
        for old in legacy.get("photos", []):
            if old.get("id") and old["id"] not in known and os.path.exists(self.photo_path(old["id"])):
                data["photos"].append(self._record(old["id"], imported=old.get("created"),
                                                   fit=old.get("fit", "cover"), background=old.get("background", "blur")))
        data["legacy_imported"] = True
        return True

    def _adopt_orphans(self, data):
        known = {p["id"] for p in data["photos"]}
        changed = False
        for path in glob.glob(os.path.join(self.photo_dir(), "*.jpg")):
            name = os.path.basename(path)
            if name.endswith(".thumb.jpg") or name[:-4] in known:
                continue
            imported = datetime.fromtimestamp(os.path.getmtime(path), timezone.utc).isoformat(timespec="seconds")
            data["photos"].append(self._record(name[:-4], imported=imported))
            changed = True
        return changed

    def _record(self, photo_id, imported=None, fit="cover", background="blur", **fields):
        record = {"id": photo_id, "name": None, "taken": None, "taken_approx": False,
                  "imported": imported or _now_iso(), "lat": None, "lon": None, "place": None,
                  "folder": None, "fit": fit, "background": background,
                  "width": None, "height": None, "bytes": None, "source_key": None}
        record.update(fields)
        path = self.photo_path(photo_id)
        if record["width"] is None and os.path.exists(path):
            try:
                with Image.open(path) as img:
                    record["width"], record["height"] = img.size
                record["bytes"] = os.path.getsize(path)
            except Exception:
                pass
        return record

    # ---- queries ----------------------------------------------------------------

    def photos(self):
        with self.lock:
            return [dict(p) for p in self.data["photos"]]

    def get(self, photo_id):
        with self.lock:
            return next((dict(p) for p in self.data["photos"] if p["id"] == photo_id), None)

    def folders(self):
        with self.lock:
            counts = {}
            covers = {}
            for p in sorted(self.data["photos"], key=sort_key_taken, reverse=True):
                counts[p["folder"]] = counts.get(p["folder"], 0) + 1
                covers.setdefault(p["folder"], p["id"])
            return [{**f, "count": counts.get(f["id"], 0), "cover": covers.get(f["id"])}
                    for f in self.data["folders"]]

    def folder(self, folder_id):
        with self.lock:
            return next((dict(f) for f in self.data["folders"] if f["id"] == folder_id), None)

    def photo_ids_in(self, folder_ids):
        folder_ids = set(folder_ids)
        with self.lock:
            return [p["id"] for p in self.data["photos"] if p["folder"] in folder_ids]

    def find_source(self, source_key):
        if not source_key:
            return None
        with self.lock:
            return next((dict(p) for p in self.data["photos"] if p.get("source_key") == source_key), None)

    def stats(self):
        with self.lock:
            photos = self.data["photos"]
            return {"count": len(photos), "bytes": sum(p.get("bytes") or 0 for p in photos)}

    # ---- import -----------------------------------------------------------------

    def import_image(self, stream, max_side, name=None, folder=None, fit="cover", background="blur",
                     taken=None, lat=None, lon=None, modified=None, source_key=None):
        """Decode, normalise and store an uploaded image; returns (record, created).

        `taken`, `lat`, `lon` come from the app, which reads them from the
        original file before downscaling it (the downscaled copy has no EXIF).
        EXIF found in the received file wins.
        """
        self.data   # load the index before writing files, or the new file would be "adopted" as an orphan
        if folder is not None and not self.folder(folder):
            raise LibraryError("Dossier introuvable.")
        existing = self.find_source(source_key)
        if existing:
            return existing, False

        photo_id = new_photo_id()
        with Image.open(stream) as img:
            exif = metadata.from_image(img)
            img.draft("RGB", (max_side, max_side))   # cheap downscale while decoding (JPEG only)
            img = ImageOps.exif_transpose(img)
            if img.mode != "RGB":
                img = img.convert("RGB")
            img.thumbnail((max_side, max_side), Image.LANCZOS)
            path = self.photo_path(photo_id)
            img.save(path, "JPEG", quality=JPEG_QUALITY, optimize=True)
            width, height = img.size
            img.thumbnail(THUMB_SIZE, Image.LANCZOS)
            img.save(self.thumb_path(photo_id), "JPEG", quality=80)

        approx = False
        when = exif["taken"] or taken
        if when is None:
            when = metadata.from_filename(name)
            approx = when is not None and name is not None and not metadata.FILENAME_DATETIME.search(name)
        if when is None and modified is not None and modified < datetime.now() - timedelta(days=1):
            when, approx = modified, True
        if exif["lat"] is not None:
            lat, lon = exif["lat"], exif["lon"]
        place = places.nearest(lat, lon) if lat is not None and lon is not None else None

        record = self._record(
            photo_id, fit=fit if fit in FIT_MODES else "cover",
            background=background if background in BACKGROUNDS else "blur",
            name=(name or "")[:MAX_PHOTO_NAME] or None,
            taken=when.isoformat(timespec="seconds") if when else None, taken_approx=approx,
            lat=lat, lon=lon,
            place={"name": place["name"], "country": place["country"], "country_code": place["country_code"]} if place else None,
            folder=folder, width=width, height=height, bytes=os.path.getsize(path), source_key=source_key)
        with self.lock:
            self.data["photos"].append(record)
            self.save()
        return dict(record), True

    # ---- changes ----------------------------------------------------------------

    def update(self, photo_id, **fields):
        allowed = {"fit": FIT_MODES, "background": BACKGROUNDS}
        with self.lock:
            photo = next((p for p in self.data["photos"] if p["id"] == photo_id), None)
            if photo is None:
                return None
            for key, value in fields.items():
                if key in allowed and value not in allowed[key]:
                    raise LibraryError("Valeur invalide.")
                if key == "name":
                    value = (str(value or "").strip()[:MAX_PHOTO_NAME]) or None
                elif key == "taken":
                    parsed = metadata.parse_client_datetime(value) if value else None
                    if value and parsed is None:
                        raise LibraryError("Date invalide.")
                    value = parsed.isoformat(timespec="seconds") if parsed else None
                    photo["taken_approx"] = False
                elif key not in allowed:
                    continue
                photo[key] = value
            self.save()
            return dict(photo)

    def move(self, photo_ids, folder_id):
        if folder_id is not None and not self.folder(folder_id):
            raise LibraryError("Dossier introuvable.")
        ids = set(photo_ids)
        with self.lock:
            moved = 0
            for photo in self.data["photos"]:
                if photo["id"] in ids and photo["folder"] != folder_id:
                    photo["folder"] = folder_id
                    moved += 1
            self.save()
            return moved

    def delete(self, photo_ids):
        ids = set(photo_ids)
        with self.lock:
            before = len(self.data["photos"])
            self.data["photos"] = [p for p in self.data["photos"] if p["id"] not in ids]
            deleted = before - len(self.data["photos"])
            self.save()
        for photo_id in ids:
            for path in (self.photo_path(photo_id), self.thumb_path(photo_id)):
                try:
                    os.remove(path)
                except FileNotFoundError:
                    pass
                except OSError as e:
                    logger.warning(f"Could not delete {path}: {e}")
        return deleted

    @staticmethod
    def _clean_name(name):
        name = " ".join(str(name or "").split())[:MAX_FOLDER_NAME]
        if not name:
            raise LibraryError("Donne un nom au dossier.")
        return name

    def create_folder(self, name):
        name = self._clean_name(name)
        with self.lock:
            existing = next((f for f in self.data["folders"] if f["name"].casefold() == name.casefold()), None)
            if existing:
                return dict(existing)
            folder = {"id": uuid.uuid4().hex[:8], "name": name, "created": _now_iso()}
            self.data["folders"].append(folder)
            self.save()
            return dict(folder)

    def rename_folder(self, folder_id, name):
        name = self._clean_name(name)
        with self.lock:
            folder = next((f for f in self.data["folders"] if f["id"] == folder_id), None)
            if folder is None:
                return None
            folder["name"] = name
            self.save()
            return dict(folder)

    def delete_folder(self, folder_id, delete_photos=False):
        """Remove a folder; its photos go back to "Sans dossier" unless delete_photos."""
        with self.lock:
            if not any(f["id"] == folder_id for f in self.data["folders"]):
                return None
            ids = [p["id"] for p in self.data["photos"] if p["folder"] == folder_id]
            self.data["folders"] = [f for f in self.data["folders"] if f["id"] != folder_id]
            for photo in self.data["photos"]:
                if photo["folder"] == folder_id:
                    photo["folder"] = None
            self.save()
        if delete_photos:
            self.delete(ids)
        return ids


def sort_key_taken(photo):
    """Capture date when known, import date otherwise (both as comparable strings)."""
    return photo.get("taken") or (photo.get("imported") or "")[:19]


library = Library()
