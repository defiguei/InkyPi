"""Tests for the PWA blueprint (run with: PYTHONPATH=src pytest tests/test_pwa.py)."""
import io
import os
import threading
import time

import pytest
from flask import Flask
from PIL import Image

from blueprints.main import main_bp
from blueprints.pwa import KEEP_UPLOADS, DisplayJobs, pwa_bp
from model import RefreshInfo


class FakeConfig:
    def __init__(self, tmp_path, orientation="horizontal"):
        self.values = {"name": "Test Frame", "orientation": orientation, "resolution": [800, 480]}
        self.current_image_file = str(tmp_path / "current_image.png")
        self.refresh_info = RefreshInfo("Manual Update", "image_upload", "2026-01-01T10:00:00+00:00", "abc")

    def get_config(self, key=None, default={}):
        return self.values.get(key, default)

    def get_resolution(self):
        return tuple(self.values["resolution"])

    def get_refresh_info(self):
        return self.refresh_info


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


def wait_job(client, timeout=5):
    """Poll /api/v1/status until the display job leaves the processing state."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = client.get("/api/v1/status").get_json()["job"]
        if job and job["state"] != "processing":
            return job
        time.sleep(0.02)
    raise AssertionError("display job did not finish")


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setenv("SRC_DIR", str(tmp_path))
    monkeypatch.setattr("blueprints.pwa.display_jobs", DisplayJobs())   # fresh job state per test
    app = Flask(__name__, template_folder=os.path.join(os.path.dirname(__file__), "..", "src", "templates"))
    app.config["DEVICE_CONFIG"] = FakeConfig(tmp_path)
    app.config["REFRESH_TASK"] = FakeRefreshTask()
    app.config["DISPLAY_MANAGER"] = None
    app.register_blueprint(main_bp)
    app.register_blueprint(pwa_bp)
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


def test_status(ctx):
    _, client, _ = ctx
    data = client.get("/api/v1/status").get_json()
    assert data["name"] == "Test Frame"
    assert (data["width"], data["height"]) == (800, 480)
    assert data["refresh"]["plugin_id"] == "image_upload"
    assert "image_hash" not in data["refresh"]


def test_status_vertical_swaps_dimensions(ctx):
    app, client, _ = ctx
    app.config["DEVICE_CONFIG"].values["orientation"] = "vertical"
    data = client.get("/api/v1/status").get_json()
    assert (data["width"], data["height"]) == (480, 800)


def test_display_saves_normalised_jpeg_and_triggers_refresh(ctx):
    app, client, tmp_path = ctx
    response = client.post("/api/v1/display", data={
        "image": (jpeg_bytes(orientation=6), "image.jpg"), "fit": "contain", "background": "black",
    }, content_type="multipart/form-data")
    assert response.status_code == 202, response.get_json()
    assert response.get_json()["job"]["state"] in ("processing", "done")
    assert wait_job(client)["state"] == "done"

    action = app.config["REFRESH_TASK"].actions[-1]
    assert action.plugin_id == "image_upload"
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
        client.post("/api/v1/display", data={"image": (jpeg_bytes((100, 100)), "image.jpg")},
                    content_type="multipart/form-data")
        wait_job(client)
    paths = [a.plugin_settings["imageFiles[]"][0] for a in app.config["REFRESH_TASK"].actions]
    assert paths[0] != paths[1]


def test_old_uploads_are_pruned(ctx):
    _, client, tmp_path = ctx
    for _ in range(KEEP_UPLOADS + 3):
        client.post("/api/v1/display", data={"image": (jpeg_bytes((50, 50)), "a.jpg")},
                    content_type="multipart/form-data")
        wait_job(client)
    assert len(list((tmp_path / "static" / "images" / "pwa").glob("*.jpg"))) == KEEP_UPLOADS


@pytest.mark.parametrize("data,expected", [
    ({}, 400),
    ({"image": (io.BytesIO(b"not an image"), "fake.jpg")}, 400),
    ({"image": (io.BytesIO(b"x"), "a.jpg"), "fit": "stretch"}, 400),
])
def test_display_rejects_bad_input(ctx, data, expected):
    app, client, _ = ctx
    response = client.post("/api/v1/display", data=data, content_type="multipart/form-data")
    assert response.status_code == expected
    assert response.get_json()["success"] is False
    assert app.config["REFRESH_TASK"].actions == []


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


def test_second_upload_is_refused_while_screen_refreshes(ctx):
    app, client, tmp_path = ctx
    task = app.config["REFRESH_TASK"]
    task.gate.clear()
    first = client.post("/api/v1/display", data={"image": (jpeg_bytes((80, 80)), "a.jpg")},
                        content_type="multipart/form-data")
    assert first.status_code == 202

    # the status endpoint keeps answering while the refresh runs
    job = client.get("/api/v1/status").get_json()["job"]
    assert job["state"] == "processing" and job["estimate_seconds"] is None

    second = client.post("/api/v1/display", data={"image": (jpeg_bytes((80, 80)), "b.jpg")},
                         content_type="multipart/form-data")
    assert second.status_code == 409
    assert second.get_json()["job"]["id"] == first.get_json()["job"]["id"]
    assert len(list((tmp_path / "static" / "images" / "pwa").glob("*.jpg"))) == 1   # nothing saved

    task.gate.set()
    assert wait_job(client)["state"] == "done"

    # the next job gets the previous duration as its estimate
    task.gate.clear()
    client.post("/api/v1/display", data={"image": (jpeg_bytes((80, 80)), "c.jpg")},
                content_type="multipart/form-data")
    assert client.get("/api/v1/status").get_json()["job"]["estimate_seconds"] is not None
    task.gate.set()
    wait_job(client)


def test_display_error_is_reported_in_job(ctx):
    app, client, _ = ctx
    app.config["REFRESH_TASK"].fail = RuntimeError("SPI timeout")
    response = client.post("/api/v1/display", data={"image": (jpeg_bytes((80, 80)), "a.jpg")},
                           content_type="multipart/form-data")
    assert response.status_code == 202
    job = wait_job(client)
    assert job["state"] == "error" and "SPI timeout" in job["error"]
