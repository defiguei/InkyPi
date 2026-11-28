"""Tests for the PWA blueprint (run with: PYTHONPATH=src pytest tests/test_pwa.py)."""
import io
import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
from flask import Flask
from PIL import Image

import blueprints.pwa as pwa
from blueprints import pwa_store
from blueprints.main import main_bp
from blueprints.playlist import playlist_bp
from blueprints.plugin import plugin_bp
from blueprints.pwa import KEEP_UPLOADS, DisplayJobs, pwa_bp
from model import PlaylistManager, RefreshInfo
from refresh_task import ManualRefresh, PlaylistRefresh, RefreshTask

MULTIPART = "multipart/form-data"


class FakeConfig:
    def __init__(self, tmp_path):
        self.values = {"name": "Test Frame", "orientation": "horizontal", "resolution": [800, 480],
                       "timezone": "Europe/Zurich", "plugin_cycle_interval_seconds": 1800}
        self.current_image_file = str(tmp_path / "current_image.png")
        self.plugin_image_dir = str(tmp_path / "plugin_images")
        os.makedirs(self.plugin_image_dir, exist_ok=True)
        self.refresh_info = RefreshInfo("Manual Update", "image_upload", datetime.now(timezone.utc).isoformat(), "abc")
        self.playlist_manager = PlaylistManager.from_dict({"playlists": [
            {"name": "Default", "start_time": "00:00", "end_time": "24:00", "plugins": [
                {"plugin_id": "clock", "name": "Horloge", "plugin_settings": {}, "refresh": {"interval": 300}},
                {"plugin_id": "weather", "name": "Météo Berne", "plugin_settings": {}, "refresh": {"interval": 900}},
            ]},
            {"name": "Vide", "start_time": "00:00", "end_time": "00:01", "plugins": []},
        ]})

    def get_config(self, key=None, default={}):
        return self.values.get(key, default)

    def get_resolution(self):
        return tuple(self.values["resolution"])

    def get_refresh_info(self):
        return self.refresh_info

    def get_playlist_manager(self):
        return self.playlist_manager

    def get_plugin(self, plugin_id):
        names = {"clock": "Clock", "weather": "Weather", "image_upload": "Image Upload"}
        return {"id": plugin_id, "display_name": names.get(plugin_id, plugin_id)}


class FakeRefreshTask:
    running = True

    def __init__(self):
        self.actions = []
        self.gate = threading.Event()   # cleared = the "screen refresh" blocks
        self.gate.set()
        self.fail = None

    def manual_update(self, action):
        self.gate.wait(5)
        if self.fail:
            raise self.fail
        self.actions.append(action)


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setenv("SRC_DIR", str(tmp_path))
    monkeypatch.setattr(pwa, "display_jobs", DisplayJobs())            # fresh job state per test
    monkeypatch.setattr(pwa_store, "store", pwa_store.PwaStore())      # fresh photo index / pin
    app = Flask(__name__, template_folder=os.path.join(os.path.dirname(__file__), "..", "src", "templates"))
    app.config["DEVICE_CONFIG"] = FakeConfig(tmp_path)
    app.config["REFRESH_TASK"] = FakeRefreshTask()
    app.config["DISPLAY_MANAGER"] = None
    for bp in (main_bp, plugin_bp, playlist_bp, pwa_bp):
        app.register_blueprint(bp)
    return app, app.test_client(), tmp_path


def jpeg_bytes(size=(4000, 3000), orientation=None):
    buf = io.BytesIO()
    img = Image.new("RGB", size, "#3a6ea5")
    exif = img.getexif()
    if orientation:
        exif[0x0112] = orientation
    img.save(buf, "JPEG", exif=exif)
    buf.seek(0)
    return buf


def upload(client, name="a.jpg", size=(80, 80), **form):
    return client.post("/api/v1/display", data={"image": (jpeg_bytes(size), name), **form}, content_type=MULTIPART)


def wait_job(client, timeout=5):
    """Poll /api/v1/status until the display job leaves the processing state."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = client.get("/api/v1/status").get_json()["job"]
        if job and job["state"] != "processing":
            return job
        time.sleep(0.02)
    raise AssertionError("display job did not finish")


def photo_files(tmp_path):
    return sorted(p.name for p in (tmp_path / "static" / "images" / "pwa").glob("*.jpg"))


# --- status & upload ---------------------------------------------------------

def test_status(ctx):
    _, client, _ = ctx
    data = client.get("/api/v1/status").get_json()
    assert data["name"] == "Test Frame"
    assert (data["width"], data["height"]) == (800, 480)
    assert data["refresh"]["plugin_id"] == "image_upload"
    assert "image_hash" not in data["refresh"]
    assert data["pin"] is None
    # active playlist with content: next change = last refresh + interval
    expected = datetime.fromisoformat(data["refresh"]["refresh_time"]) + timedelta(seconds=1800)
    assert datetime.fromisoformat(data["next_change"]) == expected


def test_status_vertical_swaps_dimensions(ctx):
    app, client, _ = ctx
    app.config["DEVICE_CONFIG"].values["orientation"] = "vertical"
    data = client.get("/api/v1/status").get_json()
    assert (data["width"], data["height"]) == (480, 800)


def test_display_saves_normalised_jpeg_and_triggers_refresh(ctx):
    app, client, tmp_path = ctx
    response = client.post("/api/v1/display", data={
        "image": (jpeg_bytes(orientation=6), "image.jpg"), "fit": "contain", "background": "black",
    }, content_type=MULTIPART)
    assert response.status_code == 202, response.get_json()
    job = response.get_json()["job"]
    assert job["state"] in ("processing", "done") and job["label"] == "Photo"
    assert job["preview_url"].endswith("/thumb")
    assert wait_job(client)["state"] == "done"

    action = app.config["REFRESH_TASK"].actions[-1]
    assert isinstance(action, ManualRefresh) and action.plugin_id == "image_upload"
    settings = action.plugin_settings
    assert settings["padImage"] == "true"
    assert settings["backgroundOption"] == "color" and settings["backgroundColor"] == "#000000"

    saved = settings["imageFiles[]"][0]
    assert saved.startswith(str(tmp_path / "static" / "images" / "pwa"))
    with Image.open(saved) as img:
        assert img.size == (1200, 1600)   # EXIF rotation applied, capped to 2x the display


def test_same_filename_does_not_overwrite(ctx):
    app, client, _ = ctx
    for _ in range(2):
        upload(client, name="image.jpg")
        wait_job(client)
    paths = [a.plugin_settings["imageFiles[]"][0] for a in app.config["REFRESH_TASK"].actions]
    assert paths[0] != paths[1]


def test_old_photos_are_pruned_with_their_thumbnails(ctx):
    _, client, tmp_path = ctx
    for _ in range(KEEP_UPLOADS + 3):
        upload(client)
        wait_job(client)
    files = photo_files(tmp_path)
    assert len([f for f in files if not f.endswith(".thumb.jpg")]) == KEEP_UPLOADS
    assert len([f for f in files if f.endswith(".thumb.jpg")]) == KEEP_UPLOADS
    assert len(client.get("/api/v1/photos").get_json()["photos"]) == KEEP_UPLOADS


@pytest.mark.parametrize("data,expected", [
    ({}, 400),
    ({"image": (io.BytesIO(b"not an image"), "fake.jpg")}, 400),
    ({"image": (io.BytesIO(b"x"), "a.jpg"), "fit": "stretch"}, 400),
    ({"image": (io.BytesIO(b"x"), "a.jpg"), "pin": "week"}, 400),
])
def test_display_rejects_bad_input(ctx, data, expected):
    app, client, _ = ctx
    response = client.post("/api/v1/display", data=data, content_type=MULTIPART)
    assert response.status_code == expected
    assert response.get_json()["success"] is False
    assert app.config["REFRESH_TASK"].actions == []


def test_second_upload_is_refused_while_screen_refreshes(ctx):
    app, client, tmp_path = ctx
    task = app.config["REFRESH_TASK"]
    task.gate.clear()
    first = upload(client, "a.jpg")
    assert first.status_code == 202

    # the status endpoint keeps answering while the refresh runs
    job = client.get("/api/v1/status").get_json()["job"]
    assert job["state"] == "processing" and job["estimate_seconds"] is None

    second = upload(client, "b.jpg")
    assert second.status_code == 409
    assert second.get_json()["job"]["id"] == first.get_json()["job"]["id"]
    assert client.post("/api/v1/playlists/next").status_code == 409
    assert len([f for f in photo_files(tmp_path) if not f.endswith(".thumb.jpg")]) == 1   # nothing saved

    task.gate.set()
    assert wait_job(client)["state"] == "done"

    # the next job gets the previous duration as its estimate
    task.gate.clear()
    upload(client, "c.jpg")
    assert client.get("/api/v1/status").get_json()["job"]["estimate_seconds"] is not None
    task.gate.set()
    wait_job(client)


def test_display_error_is_reported_in_job(ctx):
    app, client, _ = ctx
    app.config["REFRESH_TASK"].fail = RuntimeError("SPI timeout")
    assert upload(client, pin="forever").status_code == 202
    job = wait_job(client)
    assert job["state"] == "error" and "SPI timeout" in job["error"]
    assert client.get("/api/v1/status").get_json()["pin"] is None   # failed display does not pin


# --- photo history -----------------------------------------------------------

def test_photo_history_thumb_redisplay_and_delete(ctx):
    app, client, tmp_path = ctx
    upload(client, size=(1600, 1200), fit="contain", background="white")
    wait_job(client)

    photos = client.get("/api/v1/photos").get_json()["photos"]
    assert len(photos) == 1
    photo = photos[0]
    assert (photo["fit"], photo["background"]) == ("contain", "white")

    thumb = client.get(photo["thumb_url"])
    assert thumb.status_code == 200 and thumb.mimetype == "image/jpeg"
    with Image.open(io.BytesIO(thumb.data)) as img:
        assert max(img.size) <= 320
    thumb.close()   # Windows cannot delete a file that is still open

    response = client.post(f"/api/v1/photos/{photo['id']}/display", json={"pin": "1h"})
    assert response.status_code == 202
    wait_job(client)
    settings = app.config["REFRESH_TASK"].actions[-1].plugin_settings
    assert settings["padImage"] == "true" and settings["backgroundColor"] == "#ffffff"   # same options as sent

    assert client.delete(f"/api/v1/photos/{photo['id']}").get_json()["success"] is True
    assert client.get("/api/v1/photos").get_json()["photos"] == []
    assert photo_files(tmp_path) == []
    assert client.post(f"/api/v1/photos/{photo['id']}/display", json={}).status_code == 404


@pytest.mark.parametrize("photo_id", ["../config", "nope", "20260101-000000-zzzzzzzz"])
def test_photo_ids_are_validated(ctx, photo_id):
    _, client, _ = ctx
    assert client.get(f"/api/v1/photos/{photo_id}/thumb").status_code == 404
    assert client.delete(f"/api/v1/photos/{photo_id}").status_code == 404


def test_photos_uploaded_before_the_index_are_adopted(ctx):
    _, client, tmp_path = ctx
    folder = tmp_path / "static" / "images" / "pwa"
    folder.mkdir(parents=True)
    Image.new("RGB", (100, 60), "red").save(folder / "20261128-201446-38fe3a6e.jpg")
    photos = client.get("/api/v1/photos").get_json()["photos"]
    assert [p["id"] for p in photos] == ["20261128-201446-38fe3a6e"]
    assert client.get(photos[0]["thumb_url"]).status_code == 200   # thumbnail made on demand


# --- pin ---------------------------------------------------------------------

def test_pin_choices(ctx):
    _, client, tmp_path = ctx
    upload(client, pin="forever")
    wait_job(client)
    status = client.get("/api/v1/status").get_json()
    assert status["pin"] == {"until": None}
    assert status["next_change"] is None   # pinned: the playlist will not replace it

    state = json.loads((tmp_path / "config" / "pwa.json").read_text())
    assert state["pin"]["photo_id"] == state["photos"][0]["id"]   # persisted for restarts

    upload(client, pin="1h")
    wait_job(client)
    until = datetime.fromisoformat(client.get("/api/v1/status").get_json()["pin"]["until"])
    assert timedelta(minutes=59) < until - datetime.now(timezone.utc) <= timedelta(hours=1)

    upload(client, pin="tomorrow")
    wait_job(client)
    until = datetime.fromisoformat(client.get("/api/v1/status").get_json()["pin"]["until"])
    assert (until.hour, until.minute) == (7, 0)
    assert timedelta(0) < until - datetime.now(timezone.utc) <= timedelta(hours=24)

    upload(client)   # default: no pin -> releases the previous one
    wait_job(client)
    assert client.get("/api/v1/status").get_json()["pin"] is None


def test_pin_release_and_expiry(ctx):
    _, client, _ = ctx
    upload(client, pin="forever")
    wait_job(client)
    released = client.delete("/api/v1/pin").get_json()
    assert released["success"] and released["status"]["pin"] is None

    pwa_store.store.set_pin(datetime.now(timezone.utc) - timedelta(seconds=1))
    assert client.get("/api/v1/status").get_json()["pin"] is None   # expired pins vanish


def test_pin_guard_skips_playlist_cycle(ctx):
    app, client, _ = ctx
    assert getattr(RefreshTask._determine_next_plugin, "_pwa_pin_guard", False), \
        "RefreshTask._determine_next_plugin is no longer wrapped: did upstream rename it?"

    task = RefreshTask.__new__(RefreshTask)   # no thread, just the method under test
    task.device_config = app.config["DEVICE_CONFIG"]
    manager = task.device_config.get_playlist_manager()
    old_refresh = RefreshInfo("Playlist", "clock", (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(), "x")
    now = datetime.now(timezone.utc)

    playlist, instance = task._determine_next_plugin(manager, old_refresh, now)
    assert instance is not None   # not pinned: the playlist moves on

    pwa_store.store.set_pin(None)
    assert task._determine_next_plugin(manager, old_refresh, now) == (None, None)


# --- playlists ---------------------------------------------------------------

def test_playlists_listing(ctx):
    app, client, tmp_path = ctx
    Image.new("RGB", (800, 480)).save(os.path.join(app.config["DEVICE_CONFIG"].plugin_image_dir, "clock_Horloge.png"))
    data = client.get("/api/v1/playlists").get_json()
    default = data["playlists"][0]
    assert default["active"] is True and data["playlists"][1]["active"] is False
    clock, weather = default["plugins"]
    assert (clock["plugin_name"], clock["name"]) == ("Clock", "Horloge")
    assert clock["image_url"] and weather["image_url"] is None   # never generated yet
    assert clock["icon_url"].endswith("/clock/icon.png")
    assert data["cycle_interval_seconds"] == 1800 and data["manage_url"] == "/playlist"


def test_playlist_display_and_next(ctx):
    app, client, _ = ctx
    upload(client, pin="forever")
    wait_job(client)

    response = client.post("/api/v1/playlists/display",
                           json={"playlist": "Default", "plugin_id": "weather", "instance": "Météo Berne"})
    assert response.status_code == 202
    assert response.get_json()["job"]["label"] == "Weather · Météo Berne"
    wait_job(client)
    action = app.config["REFRESH_TASK"].actions[-1]
    assert isinstance(action, PlaylistRefresh) and action.force and action.plugin_instance.name == "Météo Berne"
    assert client.get("/api/v1/status").get_json()["pin"] is None   # showing playlist content unpins

    assert client.post("/api/v1/playlists/next").status_code == 202
    wait_job(client)
    assert app.config["REFRESH_TASK"].actions[-1].plugin_instance.name == "Horloge"   # first item

    assert client.post("/api/v1/playlists/display",
                       json={"playlist": "Default", "plugin_id": "clock", "instance": "nope"}).status_code == 404


def test_next_without_content(ctx):
    app, client, _ = ctx
    app.config["DEVICE_CONFIG"].playlist_manager = PlaylistManager.from_dict({"playlists": [
        {"name": "Default", "start_time": "00:00", "end_time": "24:00", "plugins": []}]})
    response = client.post("/api/v1/playlists/next")
    assert response.status_code == 409 and "Aucune playlist" in response.get_json()["error"]
    assert client.get("/api/v1/status").get_json()["next_change"] is None


# --- app shell ---------------------------------------------------------------

def test_app_shell(ctx):
    _, client, _ = ctx
    assert client.get("/app").status_code in (301, 302, 308)
    page = client.get("/app/")
    assert page.status_code == 200 and b'rel="manifest"' in page.data

    manifest = client.get("/app/manifest.webmanifest")
    assert manifest.mimetype == "application/manifest+json"
    assert manifest.get_json()["scope"] == "/app/"


def test_service_worker_gets_version(ctx, monkeypatch):
    monkeypatch.setenv("SRC_DIR", os.path.join(os.path.dirname(__file__), "..", "src"))
    _, client, _ = ctx
    response = client.get("/app/sw.js")
    assert response.mimetype == "application/javascript"
    assert b"__PWA_VERSION__" not in response.data


# --- deployed version / auto-update ------------------------------------------

def test_deploy_info_reads_git_and_autoupdate_state(ctx):
    _, client, tmp_path = ctx
    # SRC_DIR is tmp_path: fake a checkout one level up, as on the Pi
    src = tmp_path
    git_dir = src.parent / ".git"
    (git_dir / "refs" / "heads").mkdir(parents=True, exist_ok=True)
    (git_dir / "HEAD").write_text("ref: refs/heads/main\n")
    (git_dir / "refs" / "heads" / "main").write_text("613b9d8aaaabbbbccccddddeeeeffff000011112\n")
    try:
        deploy = client.get("/api/v1/status").get_json()["deploy"]
        assert deploy == {"commit": "613b9d8", "autoupdate": None}

        (src / "config").mkdir(exist_ok=True)
        (src / "config" / "autoupdate.json").write_text(json.dumps({
            "result": "rolled_back", "message": "La version abc1234 ne démarrait pas.", "commit": "613b9d8",
            "bad_commit": "abc1234", "time": "2026-11-28T21:30:00+01:00"}))
        deploy = client.get("/api/v1/status").get_json()["deploy"]
        assert deploy["autoupdate"]["result"] == "rolled_back"
        assert "bad_commit" not in deploy["autoupdate"]

        # packed refs (after `git gc`)
        (git_dir / "refs" / "heads" / "main").unlink()
        (git_dir / "packed-refs").write_text("# pack-refs\n9999999aaaabbbbccccddddeeeeffff00001111 refs/heads/main\n")
        assert client.get("/api/v1/status").get_json()["deploy"]["commit"] == "9999999"
    finally:
        import shutil
        shutil.rmtree(git_dir)
