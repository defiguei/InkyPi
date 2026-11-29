"""The frame: decides what the screen shows and draws it.

- photos and widgets are shown from the app ("Afficher"), optionally kept
  ("garder 1 h / jusqu'à demain / toujours": the pin);
- otherwise the active playlist changes the image at its frequency;
- a widget on screen (clock, weather...) is redrawn at its own pace.

State in config/frame.json: playlists, widget settings, pin, what is on
screen and where each playlist is in its sequence.
"""

import hashlib
import logging
import os
import random
import threading
from datetime import datetime, timedelta, timezone

import pytz

from frame import playlists as pl
from frame.jobs import DisplayJobs
from frame.library import library as default_library, sort_key_taken
from frame.render import render_photo
from frame.storage import JsonFile
from utils.app_utils import resolve_path
from widgets import NothingToShow, RenderContext, all_widgets, get_widget
from widgets.sources import SourceError

logger = logging.getLogger(__name__)

STATE_FILE = os.path.join("config", "frame.json")
WIDGET_PREVIEW_DIR = os.path.join("static", "images", "widgets")
TICK_SECONDS = 30
RETRY_AFTER = timedelta(minutes=5)     # after a failed playlist change (no network...)
MORNING_HOUR = 7                       # "until tomorrow morning"
PIN_CHOICES = ("none", "1h", "tomorrow", "forever")


class FrameError(RuntimeError):
    def __init__(self, message):
        super().__init__(message)
        self.user_message = message


class FrameState(JsonFile):
    def __init__(self):
        super().__init__(STATE_FILE, {"playlists": [], "widgets": {}, "location": None, "calendars": [],
                                      "pin": None, "now": None, "cursors": {}})


def system_timezone():
    """The Pi's own timezone (set by Raspberry Pi Imager / timedatectl), used when device.json has none."""
    try:
        path = os.path.realpath("/etc/localtime")
        marker = "zoneinfo" + os.sep
        if marker in path:
            name = path.split(marker, 1)[1].replace(os.sep, "/")
            if name in pytz.all_timezones_set:
                return name
    except OSError:
        pass
    try:
        with open("/etc/timezone", encoding="utf-8") as f:
            name = f.read().strip()
        if name in pytz.all_timezones_set:
            return name
    except OSError:
        pass
    return "UTC"


def _parse(iso):
    try:
        return datetime.fromisoformat(iso) if iso else None
    except ValueError:
        return None


class Frame:
    def __init__(self, device_config, display_manager, library=None, state=None):
        self.device_config = device_config
        self.display_manager = display_manager
        self.library = library or default_library
        self.state = state or FrameState()
        self.lock = threading.Lock()          # one panel refresh at a time
        self.jobs = DisplayJobs()
        self._wake = threading.Condition()
        self._thread = None
        self._running = False
        self._retry_at = None

    # ---- basics -----------------------------------------------------------------

    def tz(self):
        try:
            return pytz.timezone(self.device_config.get_config("timezone", default=None) or system_timezone())
        except pytz.UnknownTimeZoneError:
            return pytz.utc

    def now(self):
        return datetime.now(self.tz())

    def size(self):
        width, height = self.device_config.get_resolution()
        if self.device_config.get_config("orientation") == "vertical":
            width, height = height, width
        return width, height

    # ---- widgets ----------------------------------------------------------------

    def widget_settings(self, widget_id):
        widget = get_widget(widget_id)
        with self.state.lock:
            return widget.settings(self.state.data["widgets"].get(widget_id))

    def save_widget_settings(self, widget_id, data):
        widget = get_widget(widget_id)
        clean = widget.validate(data)
        with self.state.lock:
            stored = self.state.data["widgets"].setdefault(widget_id, {})
            stored.update(clean)
            self.state.save()
        return widget.settings(stored)

    def sources(self):
        with self.state.lock:
            return {"location": self.state.data.get("location"), "calendars": list(self.state.data.get("calendars") or [])}

    def save_sources(self, location=..., calendars=...):
        with self.state.lock:
            if location is not ...:
                self.state.data["location"] = location
            if calendars is not ...:
                self.state.data["calendars"] = calendars
            self.state.save()

    def render_widget(self, widget_id, size=None):
        widget = get_widget(widget_id)
        if widget is None:
            raise FrameError("Widget inconnu.")
        sources = self.sources()
        ctx = RenderContext(size=size or self.size(), now=self.now(), settings=self.widget_settings(widget_id),
                            location=sources["location"], calendars=sources["calendars"], library=self.library)
        try:
            image = widget.render(ctx)
        except (SourceError, NothingToShow) as e:
            raise FrameError(str(e))
        self._save_widget_preview(widget_id, image)
        return image

    @staticmethod
    def widget_preview_path(widget_id):
        return resolve_path(os.path.join(WIDGET_PREVIEW_DIR, f"{widget_id}.png"))

    def _save_widget_preview(self, widget_id, image):
        path = self.widget_preview_path(widget_id)
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            image.save(path)
        except OSError as e:
            logger.warning(f"Could not save widget preview: {e}")

    # ---- items ------------------------------------------------------------------

    def label_for(self, key):
        kind, _, item_id = key.partition(":")
        if kind == "widget":
            widget = get_widget(item_id)
            return widget.name if widget else "Widget"
        photo = self.library.get(item_id)
        return (photo or {}).get("name") or "Photo"

    def render_item(self, key):
        """(image, meta) for "photo:<id>" or "widget:<id>"; raises FrameError if it can't be shown."""
        kind, _, item_id = key.partition(":")
        if kind == "widget":
            return self.render_widget(item_id), {"kind": "widget", "id": item_id, "label": self.label_for(key)}
        photo = self.library.get(item_id)
        path = self.library.photo_path(item_id)
        if not photo or not os.path.exists(path):
            raise FrameError("Photo introuvable.")
        image = render_photo(path, self.size(), photo.get("fit", "cover"), photo.get("background", "blur"))
        return image, {"kind": "photo", "id": item_id, "label": photo.get("name") or "Photo"}

    # ---- display ----------------------------------------------------------------

    def show_image(self, image, meta, playlist_id=None):
        """Put an image on the panel (blocking, ~30-60 s) and remember what it is."""
        with self.lock:
            self.display_manager.display_image(image)
        now = self.now().isoformat(timespec="seconds")
        with self.state.lock:
            self.state.data["now"] = {**meta, "playlist": playlist_id, "since": now, "rendered": now}
            self.state.save()

    def _refresh_widget(self, current):
        """Redraw the widget on screen without changing what is shown."""
        image = self.render_widget(current["id"])
        with self.lock:
            self.display_manager.display_image(image)
        with self.state.lock:
            if self.state.data.get("now"):
                self.state.data["now"]["rendered"] = self.now().isoformat(timespec="seconds")
                self.state.save()

    def start_display(self, produce, label, pin_choice="none", pin_playlist=None, preview_url=None,
                      playlist_id=None, source="app", wrap=None):
        """Background job: produce() -> (image, meta), shown on the panel; then the pin is applied.

        Returns the job view, or None when the frame is busy.
        """
        if pin_choice not in PIN_CHOICES:
            raise FrameError("Option invalide.")

        def action():
            image, meta = produce()
            self.show_image(image, meta, playlist_id)

        def on_success():
            if pin_choice == "none":
                self.clear_pin(wake=False)
            else:
                self.set_pin(self.pin_until(pin_choice), pin_playlist)

        return self.jobs.start(action, label=label, preview_url=preview_url, on_success=on_success,
                               source=source, wrap=wrap)

    # ---- pin --------------------------------------------------------------------

    def pin_until(self, choice):
        now = self.now()
        if choice == "1h":
            return now + timedelta(hours=1)
        if choice == "tomorrow":
            morning = now.replace(hour=MORNING_HOUR, minute=0, second=0, microsecond=0)
            return morning if now < morning else morning + timedelta(days=1)
        return None

    def set_pin(self, until, playlist_id=None):
        with self.state.lock:
            self.state.data["pin"] = {"until": until.isoformat(timespec="seconds") if until else None,
                                      "playlist": playlist_id, "since": self.now().isoformat(timespec="seconds")}
            self.state.save()
        self.wake()

    def clear_pin(self, wake=True):
        with self.state.lock:
            if self.state.data.get("pin") is not None:
                self.state.data["pin"] = None
                self.state.save()
        if wake:
            self.wake()

    def pin(self):
        with self.state.lock:
            pin = self.state.data.get("pin")
            if not pin:
                return None
            until = _parse(pin.get("until"))
            if until is not None and until <= self.now():
                self.state.data["pin"] = None
                self.state.save()
                return None
            return dict(pin)

    def current(self):
        with self.state.lock:
            current = self.state.data.get("now")
            return dict(current) if current else None

    # ---- playlists --------------------------------------------------------------

    def playlists(self):
        with self.state.lock:
            return [dict(p) for p in self.state.data["playlists"]]

    def get_playlist(self, playlist_id):
        with self.state.lock:
            return next((dict(p) for p in self.state.data["playlists"] if p["id"] == playlist_id), None)

    def save_playlist(self, data, playlist_id=None):
        with self.state.lock:
            existing = self.get_playlist(playlist_id) if playlist_id else None
            if playlist_id and existing is None:
                return None
            playlist = pl.validate(data, existing, known_widgets=set(all_widgets()))
            items = self.state.data["playlists"]
            index = next((i for i, p in enumerate(items) if p["id"] == playlist["id"]), None)
            if index is None:
                items.append(playlist)
            else:
                items[index] = playlist
            self.state.save()
        self.wake()
        return dict(playlist)

    def delete_playlist(self, playlist_id):
        with self.state.lock:
            before = len(self.state.data["playlists"])
            self.state.data["playlists"] = [p for p in self.state.data["playlists"] if p["id"] != playlist_id]
            self.state.data["cursors"].pop(playlist_id, None)
            pin = self.state.data.get("pin")
            if pin and pin.get("playlist") == playlist_id:
                self.state.data["pin"] = None
            deleted = len(self.state.data["playlists"]) < before
            self.state.save()
        self.wake()
        return deleted

    def playlist_items(self, playlist):
        """Keys of what the playlist shows: photos (explicit + folders), then widgets."""
        wanted = set(playlist.get("photos") or [])
        folders = set(playlist.get("folders") or [])
        photos = [p for p in self.library.photos() if p["id"] in wanted or (p["folder"] and p["folder"] in folders)]
        if playlist.get("order") == "newest":
            photos.sort(key=sort_key_taken, reverse=True)
        else:
            photos.sort(key=sort_key_taken)
        widgets = [w for w in playlist.get("widgets") or [] if get_widget(w)]
        return [f"widget:{w}" for w in widgets] + [f"photo:{p['id']}" for p in photos]

    def next_item(self, playlist):
        items = self.playlist_items(playlist)
        if not items:
            return None
        order = playlist.get("order", "shuffle")
        signature = hashlib.sha1(f"{order}|{'|'.join(sorted(items))}".encode()).hexdigest()[:16]
        def build(last):
            queue = list(items)
            if order == "shuffle":
                random.shuffle(queue)
                if len(queue) > 1 and queue[0] == last:   # never the same image twice in a row
                    queue.append(queue.pop(0))
            return queue

        with self.state.lock:
            cursor = self.state.data["cursors"].get(playlist["id"]) or {}
            last = cursor.get("last")
            queue, pos = cursor.get("queue") or [], cursor.get("pos", 0)
            if cursor.get("sig") != signature or not queue:
                queue, pos = build(last), 0
                if order != "shuffle" and last in queue:   # an edited ordered playlist resumes where it was
                    pos = (queue.index(last) + 1) % len(queue)
            elif pos >= len(queue):
                queue, pos = (build(last), 0) if order == "shuffle" else (queue, 0)
            key = queue[pos]
            self.state.data["cursors"][playlist["id"]] = {"sig": signature, "queue": queue, "pos": pos + 1, "last": key}
            self.state.save()
        return key

    def active_playlist(self, moment=None):
        """(playlist, forced): the pinned playlist, or the one whose schedule is active."""
        pin = self.pin()
        if pin and pin.get("playlist"):
            playlist = self.get_playlist(pin["playlist"])
            if playlist:
                return playlist, True
        if pin:
            return None, False
        moment = (moment or self.now()).replace(tzinfo=None)
        return pl.active_playlist(self.playlists(), moment), False

    def next_change(self):
        """Approximate time of the next automatic change, or None."""
        playlist, _ = self.active_playlist()
        if not playlist:
            return None
        current = self.current() or {}
        since = _parse(current.get("since"))
        if since is None or current.get("playlist") not in (None, playlist["id"]):
            return self.now().isoformat(timespec="seconds")
        return (since + timedelta(minutes=playlist["frequency"])).isoformat(timespec="seconds")

    # ---- scheduler --------------------------------------------------------------

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._running = True
        self._thread = threading.Thread(target=self._loop, name="frame-scheduler", daemon=True)
        self._thread.start()

    def stop(self):
        with self._wake:
            self._running = False
            self._wake.notify_all()

    def wake(self):
        with self._wake:
            self._wake.notify_all()

    def _loop(self):
        logger.info("Frame scheduler started")
        while True:
            with self._wake:
                self._wake.wait(timeout=TICK_SECONDS)
                if not self._running:
                    return
            try:
                self.tick()
            except Exception:
                logger.exception("Frame scheduler tick failed")

    def _due(self, current, minutes, now):
        last = _parse((current or {}).get("rendered") or (current or {}).get("since"))
        return last is None or now >= last + timedelta(minutes=minutes)

    def tick(self, now=None, run=None):
        """One scheduling decision. `run(action, label, preview)` starts the display (a job by default).

        Returns a short description of what was decided (for logs and tests).
        """
        now = now or self.now()
        if self.jobs.busy():
            return "busy"
        if self._retry_at and now < self._retry_at:
            return "waiting"
        run = run or self._run_job
        pin = self.pin()
        current = self.current() or {}

        widget_refresh = None
        if current.get("kind") == "widget" and get_widget(current.get("id")):
            minutes = self.widget_settings(current["id"]).get("refresh", 60)
            if self._due(current, minutes, now):
                widget_refresh = current

        if pin and not pin.get("playlist"):
            if widget_refresh:
                run(lambda: self._refresh_widget(widget_refresh), self.label_for(f"widget:{current['id']}"), None)
                return "refresh-widget"
            return "pinned"

        playlist, forced = self.active_playlist(now)
        if pin and pin.get("playlist") and not forced:
            self.clear_pin(wake=False)          # the pinned playlist was deleted
        if playlist is None:
            if widget_refresh:
                run(lambda: self._refresh_widget(widget_refresh), self.label_for(f"widget:{current['id']}"), None)
                return "refresh-widget"
            return "idle"

        since = _parse(current.get("since"))
        switching = current.get("playlist") not in (None, playlist["id"])
        if switching or since is None or now >= since + timedelta(minutes=playlist["frequency"]):
            run(lambda: self._show_next(playlist), playlist["name"], None)
            return "next"
        if widget_refresh and current.get("playlist") == playlist["id"]:
            run(lambda: self._refresh_widget(widget_refresh), self.label_for(f"widget:{current['id']}"), None)
            return "refresh-widget"
        return "wait"

    def _run_job(self, action, label, preview_url):
        def guarded():
            try:
                action()
                self._retry_at = None
            except Exception:
                self._retry_at = self.now() + RETRY_AFTER
                raise
        self.jobs.start(guarded, label=label, preview_url=preview_url, source="playlist")

    def _show_next(self, playlist):
        """Show the next item that can be drawn (widgets may fail without network)."""
        tries = min(len(self.playlist_items(playlist)), 6)
        last_error = None
        for _ in range(tries):
            key = self.next_item(playlist)
            if key is None:
                break
            try:
                image, meta = self.render_item(key)
            except FrameError as e:
                logger.info(f"Playlist '{playlist['name']}': skipping {key}: {e}")
                last_error = e
                continue
            self.show_image(image, meta, playlist["id"])
            return key
        raise last_error or FrameError(f"La playlist « {playlist['name']} » est vide.")

    def show_next_now(self, wrap=None):
        """'Suivante' button: next item of the running playlist."""
        playlist, _ = self.active_playlist()
        if not playlist:
            raise FrameError("Aucune playlist en cours.")
        return self.jobs.start(lambda: self._show_next(playlist), label=playlist["name"], wrap=wrap)
