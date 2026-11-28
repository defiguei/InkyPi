"""Persistent state for the PWA: photo history and display pin.

Stored in src/config/pwa.json (untracked, like device.json) so it survives
restarts. Upstream files are not modified: the pin is enforced by wrapping
RefreshTask._determine_next_plugin (see install_pin_guard).
"""

import glob
import json
import logging
import os
import threading
from datetime import datetime, timezone

from PIL import Image

from utils.app_utils import resolve_path

logger = logging.getLogger(__name__)

STATE_FILE = os.path.join("config", "pwa.json")
PHOTO_DIR = os.path.join("static", "images", "pwa")
THUMB_SIZE = (320, 320)
KEEP_PHOTOS = 20


def _now():
    return datetime.now(timezone.utc)


def _parse(iso):
    return datetime.fromisoformat(iso) if iso else None


class PwaStore:
    def __init__(self):
        self._lock = threading.RLock()
        self._state = None

    # ---- paths & persistence ------------------------------------------------

    @staticmethod
    def photo_dir():
        path = resolve_path(PHOTO_DIR)
        os.makedirs(path, exist_ok=True)
        return path

    def photo_path(self, photo_id):
        return os.path.join(self.photo_dir(), f"{photo_id}.jpg")

    def thumb_path(self, photo_id):
        return os.path.join(self.photo_dir(), f"{photo_id}.thumb.jpg")

    def _load(self):
        if self._state is not None:
            return self._state
        state = {"photos": [], "pin": None}
        try:
            with open(resolve_path(STATE_FILE), encoding="utf-8") as f:
                state.update(json.load(f))
        except FileNotFoundError:
            pass
        except Exception as e:
            logger.warning(f"Could not read {STATE_FILE}, starting fresh: {e}")
        self._state = state
        self._adopt_orphans()
        return state

    def _save(self):
        path = resolve_path(STATE_FILE)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self._state, f, indent=2)
        os.replace(tmp, path)

    def _adopt_orphans(self):
        """Photos uploaded before the index existed (or after a lost index) join the history."""
        known = {p["id"] for p in self._state["photos"]}
        for path in glob.glob(os.path.join(self.photo_dir(), "*.jpg")):
            name = os.path.basename(path)
            if name.endswith(".thumb.jpg"):
                continue
            photo_id = name[:-4]
            if photo_id not in known:
                created = datetime.fromtimestamp(os.path.getmtime(path), timezone.utc).isoformat()
                self._state["photos"].append({"id": photo_id, "fit": "cover", "background": "blur", "created": created})
        self._state["photos"].sort(key=lambda p: p["created"], reverse=True)

    def reset_cache(self):
        with self._lock:
            self._state = None

    # ---- photos -------------------------------------------------------------

    def photos(self):
        with self._lock:
            return [dict(p) for p in self._load()["photos"]]

    def get_photo(self, photo_id):
        with self._lock:
            return next((dict(p) for p in self._load()["photos"] if p["id"] == photo_id), None)

    def add_photo(self, photo_id, fit, background):
        with self._lock:
            state = self._load()   # may already have adopted this file as an orphan
            state["photos"] = [p for p in state["photos"] if p["id"] != photo_id]
            state["photos"].insert(0, {"id": photo_id, "fit": fit, "background": background,
                                       "created": _now().isoformat()})
            for old in state["photos"][KEEP_PHOTOS:]:
                self._delete_files(old["id"])
            del state["photos"][KEEP_PHOTOS:]
            self._save()

    def delete_photo(self, photo_id):
        with self._lock:
            state = self._load()
            before = len(state["photos"])
            state["photos"] = [p for p in state["photos"] if p["id"] != photo_id]
            if len(state["photos"]) == before:
                return False
            self._delete_files(photo_id)
            if state["pin"] and state["pin"].get("photo_id") == photo_id:
                state["pin"]["photo_id"] = None   # the screen still shows it; keep the pin itself
            self._save()
            return True

    def _delete_files(self, photo_id):
        for path in (self.photo_path(photo_id), self.thumb_path(photo_id)):
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
            except OSError as e:
                logger.warning(f"Could not delete {path}: {e}")

    def ensure_thumb(self, photo_id):
        """Return the thumbnail path, creating it from the photo if needed (None if the photo is gone)."""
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

    # ---- pin ----------------------------------------------------------------

    def set_pin(self, until, photo_id=None):
        """Pin the current display. `until` is an aware datetime, or None for 'until released'."""
        with self._lock:
            self._load()["pin"] = {"until": until.isoformat() if until else None, "photo_id": photo_id,
                                   "since": _now().isoformat()}
            self._save()

    def clear_pin(self):
        with self._lock:
            state = self._load()
            if state["pin"] is not None:
                state["pin"] = None
                self._save()

    def pin(self):
        """Active pin as a dict, or None. Expired pins are cleared."""
        with self._lock:
            state = self._load()
            pin = state["pin"]
            if pin is None:
                return None
            until = _parse(pin.get("until"))
            if until is not None and until <= _now():
                state["pin"] = None
                self._save()
                return None
            return dict(pin)


store = PwaStore()


def install_pin_guard(refresh_task_cls, get_store=None):
    """Make the playlist cycle skip while the display is pinned.

    Wraps RefreshTask._determine_next_plugin instead of editing refresh_task.py,
    so upstream updates merge cleanly. Returns False (and logs) if the method
    disappeared upstream: the PWA keeps working, only pinning is ineffective.
    """
    original = getattr(refresh_task_cls, "_determine_next_plugin", None)
    if original is None:
        logger.warning("PWA pin disabled: RefreshTask._determine_next_plugin not found (upstream change?)")
        return False
    if getattr(original, "_pwa_pin_guard", False):
        return True
    get_store = get_store or (lambda: store)   # looked up at call time, never cached

    def guarded(self, playlist_manager, latest_refresh_info, current_dt):
        pin = get_store().pin()
        if pin is not None:
            logger.info(f"Display pinned from the PWA (until {pin.get('until') or 'released'}), skipping playlist refresh.")
            return None, None
        return original(self, playlist_manager, latest_refresh_info, current_dt)

    guarded._pwa_pin_guard = True
    guarded.__wrapped__ = original
    refresh_task_cls._determine_next_plugin = guarded
    return True
