"""Shared fixtures: the whole app on a temporary src dir, with a fake panel.

Run with: PYTHONPATH=src pytest
"""
import io
import json
import os
import shutil
import sys
import time

import pytest
from flask import Flask
from PIL import Image

REAL_SRC = os.path.join(os.path.dirname(__file__), "..", "src")
sys.path.insert(0, os.path.abspath(REAL_SRC))

from frame.places import places  # noqa: E402

# the town table is big: load it once from the real tree, whatever SRC_DIR a test uses
places._cities_file = os.path.join(REAL_SRC, "data", "cities.tsv.gz")
places._countries_file = os.path.join(REAL_SRC, "data", "countries.tsv")


class FakeDisplayManager:
    """Records what would be sent to the panel; writes the current image like the real one."""

    def __init__(self, config):
        self.config = config
        self.shown = []
        self.previews = []

    def display_image(self, image, image_settings=[]):
        image.save(self.config.current_image_file)
        self.shown.append(image)

    def preview_image(self, image, enhancement, color_strength=None, panel_type=None):
        self.previews.append((enhancement, color_strength))
        return image


class Env:
    def __init__(self, app, tmp_path):
        self.app = app
        self.client = app.test_client()
        self.tmp = tmp_path
        self.config = app.config["DEVICE_CONFIG"]
        self.dm = app.config["DISPLAY_MANAGER"]
        self.frame = app.config["FRAME"]
        self.library = self.frame.library

    def post(self, url, body=None):
        return self.client.post(url, data=json.dumps(body or {}), content_type="application/json")

    def put(self, url, body=None):
        return self.client.put(url, data=json.dumps(body or {}), content_type="application/json")

    def wait_job(self, timeout=10):
        """Wait until the display job leaves the processing state."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            job = self.frame.jobs.view()
            if job and job["state"] != "processing":
                return job
            time.sleep(0.02)
        raise AssertionError("display job did not finish")

    def import_photo(self, name="photo.jpg", **fields):
        data = {"image": (io.BytesIO(jpeg_bytes()), name), "name": name, **fields}
        r = self.client.post("/api/v1/library/import", data=data, content_type="multipart/form-data")
        assert r.status_code in (200, 201), r.get_json()
        return r.get_json()["photo"]


def jpeg_bytes(size=(1200, 900), color="#3a6ea5", exif=None):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "JPEG", exif=exif if exif is not None else Image.Exif())
    return buf.getvalue()


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("SRC_DIR", str(tmp_path))
    shutil.copytree(os.path.join(REAL_SRC, "static", "fonts"), tmp_path / "static" / "fonts")
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "device.json").write_text(json.dumps({
        "name": "Test Frame", "display_type": "epd7in3e", "resolution": [800, 480],
        "orientation": "horizontal", "timezone": "Europe/Zurich",
    }), encoding="utf-8")

    from config import Config
    from frame.core import Frame, FrameState
    from frame.library import library
    from widgets import sources

    monkeypatch.setattr(Config, "config_file", str(tmp_path / "config" / "device.json"))
    monkeypatch.setattr(Config, "current_image_file", str(tmp_path / "current_image.png"))
    library.reset()
    sources.clear_cache()
    config = Config()
    dm = FakeDisplayManager(config)
    frame = Frame(config, dm, library=library, state=FrameState())

    from blueprints.library_api import library_bp
    from blueprints.playlists_api import playlists_bp
    from blueprints.pwa import pwa_bp
    from blueprints.settings_api import settings_bp
    from blueprints.widgets_api import widgets_bp

    app = Flask(__name__, template_folder=os.path.join(REAL_SRC, "templates"),
                static_folder=os.path.join(REAL_SRC, "static"))
    app.config.update(DEVICE_CONFIG=config, DISPLAY_MANAGER=dm, FRAME=frame)
    for bp in (pwa_bp, library_bp, playlists_bp, widgets_bp, settings_bp):
        app.register_blueprint(bp)
    yield Env(app, tmp_path)
    library.reset()
