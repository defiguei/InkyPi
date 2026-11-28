"""Tests for the PWA blueprint (run with: PYTHONPATH=src pytest tests/test_pwa.py)."""
import io
import os

import pytest
from flask import Flask
from PIL import Image

from blueprints.main import main_bp
from blueprints.pwa import KEEP_UPLOADS, pwa_bp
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

    def manual_update(self, action):
        self.actions.append(action)


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setenv("SRC_DIR", str(tmp_path))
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
    assert response.status_code == 200, response.get_json()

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
    paths = [a.plugin_settings["imageFiles[]"][0] for a in app.config["REFRESH_TASK"].actions]
    assert paths[0] != paths[1]


def test_old_uploads_are_pruned(ctx):
    _, client, tmp_path = ctx
    for _ in range(KEEP_UPLOADS + 3):
        client.post("/api/v1/display", data={"image": (jpeg_bytes((50, 50)), "a.jpg")},
                    content_type="multipart/form-data")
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
