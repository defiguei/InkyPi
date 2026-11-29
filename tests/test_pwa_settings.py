"""Tests for the e-ink colour reduction and the PWA settings / system endpoints."""
import io
import json
import threading

import pytest
from PIL import Image

from display.eink_palette import PANELS, panel_for, reduce_colors

SPECTRA = PANELS["spectra6"]


# --- colour reduction --------------------------------------------------------

def test_panel_lookup():
    assert panel_for("epd7in3e") is SPECTRA
    assert panel_for("epd7in3f") is PANELS["acep7"]
    assert panel_for("epd2in13") is None
    assert panel_for(None) is None


def gradient():
    img = Image.new("RGB", (64, 16))
    img.putdata([(x * 4, 255 - x * 4, (x * 8) % 256) for _ in range(16) for x in range(64)])
    return img


@pytest.mark.parametrize("strength", [0, 0.5, 1])
def test_reduced_image_only_uses_driver_colours(strength):
    out = reduce_colors(gradient(), SPECTRA, strength)
    assert out.mode == "RGB" and out.size == (64, 16)
    assert {c for _, c in out.getcolors()} <= set(SPECTRA["device"])


def test_preview_uses_measured_colours():
    out = reduce_colors(gradient(), SPECTRA, 0.5, preview=True)
    assert {c for _, c in out.getcolors()} <= set(SPECTRA["real"])


def test_pure_panel_colours_stay_exact():
    # what the driver expects must map to itself whatever the strength, so getbuffer() is unaffected
    img = Image.new("RGB", (len(SPECTRA["device"]), 1))
    img.putdata(SPECTRA["device"])
    out = reduce_colors(img, SPECTRA, 0)
    assert [out.getpixel((x, 0)) for x in range(out.width)] == SPECTRA["device"]


def test_measured_palette_keeps_light_greys_lighter_than_pure_palette():
    # a light grey photo: with the ideal palette nearly every pixel goes to white;
    # with the measured palette more of the image is kept as dots (less washed out)
    grey = Image.new("RGB", (40, 40), (200, 200, 200))
    pure = reduce_colors(grey, SPECTRA, 0)
    real = reduce_colors(grey, SPECTRA, 1)
    white = (255, 255, 255)
    count = lambda img: sum(n for n, c in img.getcolors() if c == white)
    assert count(real) > count(pure)


# --- settings API ------------------------------------------------------------

def test_settings_defaults_and_panel(env):
    data = env.client.get("/api/v1/settings").get_json()
    assert data["image"] == {"brightness": 1.0, "contrast": 1.0, "saturation": 1.0, "sharpness": 1.0}
    assert data["color_strength"] == 0.8
    assert data["clear_before_display"] is False
    assert data["panel"]["display_type"] == "epd7in3e"
    assert [c["name"] for c in data["panel"]["colors"]] == SPECTRA["names"]
    assert data["frame"] == {"name": "Test Frame", "orientation": "horizontal", "inverted": False, "timezone": "Europe/Zurich"}
    assert "Europe/Zurich" in data["timezones"]


def saved(env):
    with open(env.config.config_file, encoding="utf-8") as f:
        return json.load(f)


def test_settings_save_keeps_unmanaged_keys(env):
    env.config.update_value("image_settings", {"contrast": 1.0, "inky_saturation": 0.7}, write=True)
    r = env.post("/api/v1/settings", {"image": {"contrast": 1.3, "saturation": 1.2}, "color_strength": 0.8,
                                      "clear_before_display": True})
    assert r.status_code == 200
    stored = saved(env)
    assert stored["image_settings"] == {"contrast": 1.3, "saturation": 1.2, "inky_saturation": 0.7}
    assert stored["eink_color_strength"] == 0.8 and stored["clear_before_display"] is True
    assert r.get_json()["settings"]["image"]["contrast"] == 1.3


def test_frame_settings(env, monkeypatch):
    import blueprints.settings_api as settings_api
    monkeypatch.setattr(settings_api, "_set_system_timezone", lambda name: None)
    r = env.post("/api/v1/settings", {"name": "  Salon  ", "orientation": "vertical", "timezone": "Europe/Paris"})
    assert r.get_json()["settings"]["frame"]["name"] == "Salon"
    assert saved(env)["orientation"] == "vertical" and env.frame.size() == (480, 800)


@pytest.mark.parametrize("body", [
    {"image": {"contrast": 5}},
    {"image": {"contrast": "abc"}},
    {"color_strength": -0.1},
    {"clear_before_display": "yes"},
    {"name": "   "},
    {"orientation": "diagonal"},
    {"timezone": "Mars/Olympus"},
])
def test_settings_rejects_bad_values(env, body):
    before = saved(env)
    assert env.post("/api/v1/settings", body).status_code == 400
    assert saved(env) == before


def test_settings_redisplay_redraws_the_current_photo(env):
    assert env.post("/api/v1/settings", {"redisplay": True}).status_code == 400   # nothing displayed yet
    photo = env.import_photo()
    env.post(f"/api/v1/library/photos/{photo['id']}/display")
    env.wait_job()
    r = env.post("/api/v1/settings", {"orientation": "vertical", "redisplay": True})
    assert r.status_code == 202
    assert env.wait_job()["state"] == "done"
    assert env.dm.shown[-1].size == (480, 800)    # drawn again for the new orientation


def test_settings_redisplay_refused_while_busy(env):
    Image.new("RGB", (800, 480), "red").save(env.config.current_image_file)
    gate = threading.Event()
    env.frame.jobs.start(lambda: gate.wait(5), label="busy")
    try:
        before = saved(env)
        assert env.post("/api/v1/settings", {"image": {"contrast": 1.4}, "redisplay": True}).status_code == 409
        assert saved(env) == before
    finally:
        gate.set()
        env.wait_job()


def test_preview_returns_png_with_requested_settings(env):
    assert env.post("/api/v1/settings/preview", {}).status_code == 404
    Image.new("RGB", (800, 480), "blue").save(env.config.current_image_file)
    r = env.post("/api/v1/settings/preview", {"image": {"contrast": 1.5}, "color_strength": 0.2})
    assert r.status_code == 200 and r.mimetype == "image/png"
    assert Image.open(io.BytesIO(r.data)).size == (800, 480)
    enhancement, strength = env.dm.previews[-1]
    assert enhancement["contrast"] == 1.5 and enhancement["brightness"] == 1.0
    assert strength == 0.2


# --- system API --------------------------------------------------------------

def test_system_reports_storage(env):
    env.import_photo()
    data = env.client.get("/api/v1/system").get_json()
    storage = data["storage"]
    assert storage["total"] > 0 and 0 <= storage["free"] <= storage["total"]
    assert storage["photos_count"] == 1 and storage["photos_bytes"] > 0
    assert "memory" in data and "model" in data
    assert env.post("/api/v1/system/power", {"action": "explode"}).status_code == 400


# --- display manager preview -------------------------------------------------

def test_display_manager_preview_simulates_panel(tmp_path):
    from display.display_manager import DisplayManager

    values = {"display_type": "mock", "orientation": "vertical", "resolution": [800, 480],
              "output_dir": str(tmp_path / "mock")}

    class Config:
        current_image_file = str(tmp_path / "current.png")

        def get_config(self, key=None, default={}):
            return values.get(key, default)

        def get_resolution(self):
            return 800, 480

    manager = DisplayManager(Config())
    preview = manager.preview_image(gradient().resize((480, 800)), {}, 0.5, panel_type="epd7in3e")
    assert preview.size == (480, 800)   # shown the way the frame hangs, not the panel's native way
    assert {c for _, c in preview.getcolors(1 << 16)} <= set(SPECTRA["real"])


def test_display_drivers_import():
    """The drivers are imported in a try/except by the display manager: a broken import would only show on the Pi."""
    import importlib
    importlib.import_module("display.waveshare_display")
    try:
        importlib.import_module("inky")
    except ImportError:
        return   # Pimoroni library not installed on this machine
    importlib.import_module("display.inky_display")
