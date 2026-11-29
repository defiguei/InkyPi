"""Tests for the e-ink colour reduction and the PWA settings / system endpoints."""
import io
import json
import threading

import pytest
from PIL import Image

import blueprints.pwa as pwa
from display.eink_palette import PANELS, panel_for, reduce_colors
from tests.test_pwa import FakeConfig, ctx, wait_job  # noqa: F401  (ctx is a fixture)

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

class FakeDisplayManager:
    def __init__(self):
        self.displayed = []
        self.previews = []

    def display_image(self, image, image_settings=[]):
        self.displayed.append(image.size)

    def preview_image(self, image, enhancement, color_strength=None):
        self.previews.append((enhancement, color_strength))
        return image


def _setup(ctx):
    app, client, tmp_path = ctx
    config = app.config["DEVICE_CONFIG"]
    config.values["display_type"] = "epd7in3e"
    config.written = 0

    def update_value(key, value, write=False):
        config.values[key] = value

    def write_config():
        config.written += 1

    config.update_value = update_value
    config.write_config = write_config
    app.config["DISPLAY_MANAGER"] = FakeDisplayManager()
    app.config["REFRESH_TASK"].condition = threading.Lock()
    return app, client, tmp_path, config


def post_json(client, url, body):
    return client.post(url, data=json.dumps(body), content_type="application/json")


def test_settings_defaults_and_panel(ctx):
    _, client, _, _ = _setup(ctx)
    data = client.get("/api/v1/settings").get_json()
    assert data["image"] == {"brightness": 1.0, "contrast": 1.0, "saturation": 1.0, "sharpness": 1.0}
    assert data["color_strength"] == 0.8
    assert data["clear_before_display"] is False
    assert data["panel"]["display_type"] == "epd7in3e"
    assert [c["name"] for c in data["panel"]["colors"]] == SPECTRA["names"]


def test_settings_save_keeps_unmanaged_keys(ctx):
    _, client, _, config = _setup(ctx)
    config.values["image_settings"] = {"contrast": 1.0, "inky_saturation": 0.7}
    r = post_json(client, "/api/v1/settings",
                  {"image": {"contrast": 1.3, "saturation": 1.2}, "color_strength": 0.8, "clear_before_display": True})
    assert r.status_code == 200
    assert config.values["image_settings"] == {"contrast": 1.3, "saturation": 1.2, "inky_saturation": 0.7}
    assert config.values["eink_color_strength"] == 0.8
    assert config.values["clear_before_display"] is True
    assert config.written == 1
    assert r.get_json()["settings"]["image"]["contrast"] == 1.3


@pytest.mark.parametrize("body", [
    {"image": {"contrast": 5}},
    {"image": {"contrast": "abc"}},
    {"color_strength": -0.1},
    {"clear_before_display": "yes"},
])
def test_settings_rejects_bad_values(ctx, body):
    _, client, _, config = _setup(ctx)
    assert post_json(client, "/api/v1/settings", body).status_code == 400
    assert config.written == 0


def test_settings_redisplay_runs_a_job(ctx):
    app, client, tmp_path, config = _setup(ctx)
    r = post_json(client, "/api/v1/settings", {"redisplay": True})
    assert r.status_code == 400   # nothing displayed yet

    Image.new("RGB", (800, 480), "red").save(config.current_image_file)
    r = post_json(client, "/api/v1/settings", {"image": {"contrast": 1.2}, "redisplay": True})
    assert r.status_code == 202
    assert wait_job(client)["state"] == "done"
    assert app.config["DISPLAY_MANAGER"].displayed == [(800, 480)]


def test_settings_redisplay_refused_while_busy(ctx):
    app, client, _, config = _setup(ctx)
    Image.new("RGB", (800, 480), "red").save(config.current_image_file)
    gate = threading.Event()
    pwa.display_jobs.start(app, lambda: gate.wait(5), label="busy")
    try:
        r = post_json(client, "/api/v1/settings", {"image": {"contrast": 1.4}, "redisplay": True})
        assert r.status_code == 409
        assert config.written == 0
    finally:
        gate.set()
        wait_job(client)


def test_preview_returns_png_with_requested_settings(ctx):
    app, client, _, config = _setup(ctx)
    assert post_json(client, "/api/v1/settings/preview", {}).status_code == 404

    Image.new("RGB", (800, 480), "blue").save(config.current_image_file)
    r = post_json(client, "/api/v1/settings/preview", {"image": {"contrast": 1.5}, "color_strength": 0.2})
    assert r.status_code == 200 and r.mimetype == "image/png"
    assert Image.open(io.BytesIO(r.data)).size == (800, 480)
    enhancement, strength = app.config["DISPLAY_MANAGER"].previews[-1]
    assert enhancement["contrast"] == 1.5 and enhancement["brightness"] == 1.0
    assert strength == 0.2


# --- system API --------------------------------------------------------------

def test_system_reports_storage(ctx):
    _, client, tmp_path, _ = _setup(ctx)
    data = client.get("/api/v1/system").get_json()
    storage = data["storage"]
    assert storage["total"] > 0 and 0 <= storage["free"] <= storage["total"]
    assert storage["photos_count"] == 0
    assert "memory" in data and "model" in data


# --- display manager preview -------------------------------------------------

def test_display_manager_preview_simulates_panel(tmp_path):
    from display.display_manager import DisplayManager

    config = FakeConfig(tmp_path)
    config.values.update(display_type="mock", orientation="vertical", resolution=[800, 480])
    manager = DisplayManager(config)
    preview = manager.preview_image(gradient().resize((480, 800)), {}, 0.5, panel_type="epd7in3e")
    assert preview.size == (480, 800)   # shown the way the frame hangs, not the panel's native way
    assert {c for _, c in preview.getcolors(1 << 16)} <= set(SPECTRA["real"])
