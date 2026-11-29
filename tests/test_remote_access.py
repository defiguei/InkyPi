"""Tests for the welcome screen, Tailscale helpers and the access / screen endpoints."""
import json
import os
import subprocess
import threading
from types import SimpleNamespace

import pytest
from PIL import Image

import blueprints.pwa as pwa
from utils import remote_access, welcome
from utils.setup_screen import _remote_card, welcome_image
from utils.setup_screen import test_pattern as make_test_pattern   # not a test
from tests.test_pwa import ctx, wait_job  # noqa: F401  (ctx is a fixture)

SRC_DIR = os.path.join(os.path.dirname(__file__), "..", "src")
LOCAL = {"hostname": "inkypi", "ip": "192.168.1.20", "wifi": "Maison",
         "url": "http://inkypi.local/app/", "ip_url": "http://192.168.1.20/app/"}

RUNNING = {
    "BackendState": "Running", "AuthURL": "",
    "Self": {"DNSName": "inkypi.tail1234.ts.net."},
    "CurrentTailnet": {"Name": "someone.github"},
}
SERVE_ON = {"Web": {"inkypi.tail1234.ts.net:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:80"}}}}}


def fake_cli(monkeypatch, status, serve=None, serve_output=""):
    """Replace the tailscale CLI: `status` and `serve status` answers, and what `serve --bg` prints."""
    calls = []

    def run(args, timeout=10):
        calls.append(args)
        if args[:2] == ["tailscale", "status"]:
            return SimpleNamespace(stdout=json.dumps(status), stderr="")
        if args[:3] == ["tailscale", "serve", "status"]:
            return SimpleNamespace(stdout=json.dumps(serve or {}), stderr="")
        if args[:3] == ["tailscale", "serve", "--bg"]:
            raise subprocess.TimeoutExpired(args, timeout, output=serve_output.encode(), stderr=b"")
        raise AssertionError(args)

    monkeypatch.setattr(remote_access, "_run", run)
    monkeypatch.setattr(remote_access.shutil, "which", lambda name: f"/usr/bin/{name}")
    return calls


# --- tailscale helpers -------------------------------------------------------

def test_tailscale_absent(monkeypatch):
    monkeypatch.setattr(remote_access.shutil, "which", lambda name: None)
    assert remote_access.tailscale_info() == {"state": "absent"}


def test_tailscale_running_with_https(monkeypatch):
    fake_cli(monkeypatch, RUNNING, SERVE_ON)
    info = remote_access.tailscale_info()
    assert info["state"] == "running"
    assert info["url"] == "https://inkypi.tail1234.ts.net/app/"
    assert info["https"] is True
    assert info["tailnet"] == "someone.github"


def test_tailscale_needs_login(monkeypatch):
    fake_cli(monkeypatch, {"BackendState": "NeedsLogin", "AuthURL": "https://login.tailscale.com/a/abc"})
    info = remote_access.tailscale_info()
    assert info["state"] == "needs_login"
    assert info["auth_url"] == "https://login.tailscale.com/a/abc"


def test_ensure_https_returns_enable_page_when_tailnet_has_no_https(monkeypatch):
    fake_cli(monkeypatch, RUNNING, serve={},
             serve_output="Serve is not enabled on your tailnet.\nTo enable, visit:\n\n"
                          "         https://login.tailscale.com/f/serve?node=n123\n")
    assert remote_access.ensure_https() == (False, "https://login.tailscale.com/f/serve?node=n123")


def test_start_login_launches_tailscale_up_and_waits_for_url(monkeypatch):
    states = iter([{"BackendState": "NeedsLogin"},
                   {"BackendState": "NeedsLogin", "AuthURL": "https://login.tailscale.com/a/xyz"}])
    current = {"BackendState": "NeedsLogin"}

    def run(args, timeout=10):
        return SimpleNamespace(stdout=json.dumps(current), stderr="")

    launched = []
    monkeypatch.setattr(remote_access, "_run", run)
    monkeypatch.setattr(remote_access.shutil, "which", lambda name: "/usr/bin/tailscale")
    monkeypatch.setattr(remote_access.subprocess, "Popen", lambda args, **kw: launched.append(args))

    def fake_sleep(_):
        current.update(next(states))

    monkeypatch.setattr(remote_access.time, "sleep", fake_sleep)
    info = remote_access.start_login()
    assert launched and launched[0][:2] == ["tailscale", "up"]
    assert info["auth_url"] == "https://login.tailscale.com/a/xyz"


# --- welcome screen ----------------------------------------------------------

@pytest.mark.parametrize("remote, title", [
    (None, None),
    ({"state": "absent"}, None),
    ({"state": "needs_login", "auth_url": "https://login.tailscale.com/a/1"}, "Accès à distance"),
    ({"state": "running", "https": True, "url": "https://x.ts.net/app/"}, "Partout, en HTTPS"),
    ({"state": "running", "https": False, "url": "https://x.ts.net/app/",
      "enable_url": "https://login.tailscale.com/f/serve"}, "Activer le HTTPS"),
])
def test_remote_card(remote, title):
    card = _remote_card(remote)
    assert (card[0] if card else None) == title


@pytest.mark.parametrize("size", [(800, 480), (480, 800)])
def test_welcome_image_uses_only_pure_colours(size):
    remote = {"state": "running", "https": True, "url": "https://inkypi.tail1234.ts.net/app/"}
    image = welcome_image(size, "Cadre salon", LOCAL, remote, version="abc1234")
    assert image.size == size
    # no anti-aliasing: every pixel is a pigment, so dithering adds no noise around the QR codes
    assert {c for _, c in image.getcolors(1 << 20)} <= {(0, 0, 0), (255, 255, 255), (0, 0, 255)}


def test_test_pattern_shows_each_panel_colour():
    image = make_test_pattern((800, 480), "epd7in3e")
    assert image.size == (800, 480)
    for x in (66, 200, 333, 466, 600, 733):   # middle of the six bars
        assert image.getpixel((x, 100)) in {(0, 0, 0), (255, 255, 255), (255, 255, 0),
                                            (255, 0, 0), (0, 0, 255), (0, 255, 0)}
    assert image.getpixel((600, 100)) == (0, 0, 255)


def test_welcome_show_redraws_once_logged_in(monkeypatch):
    shown = []
    manager = SimpleNamespace(display_image=lambda image: shown.append(image.size))
    config = SimpleNamespace(get_config=lambda key, default=None: {"resolution": None}.get(key, default),
                             get_resolution=lambda: (800, 480))
    infos = iter([{"state": "needs_login", "auth_url": "https://login.tailscale.com/a/1"},
                  {"state": "running", "https": True, "url": "https://x.ts.net/app/"}])
    monkeypatch.setattr(welcome, "remote_state", lambda cfg, start_login=False: next(infos))
    monkeypatch.setattr(welcome.remote_access, "local_info", lambda port=80: LOCAL)
    watchers = []
    monkeypatch.setattr(welcome.remote_access, "watch_login", lambda callback: watchers.append(callback))

    welcome.show(config, manager, threading.Lock())
    assert shown == [(800, 480)] and len(watchers) == 1
    watchers[0]()   # the login finished
    assert shown == [(800, 480), (800, 480)]
    assert len(watchers) == 1   # connected: no new watcher


# --- endpoints ---------------------------------------------------------------

def test_access_endpoint(ctx, monkeypatch):
    _, client, _ = ctx
    fake_cli(monkeypatch, RUNNING, SERVE_ON)
    monkeypatch.setattr(pwa.remote_access, "local_info", lambda port=80: LOCAL)
    data = client.get("/api/v1/access").get_json()
    assert data["local"] == LOCAL
    assert data["remote"]["state"] == "running" and data["remote"]["url"].endswith("/app/")
    assert data["https"] is False
    assert client.get("/api/v1/access", headers={"X-Forwarded-Proto": "https"}).get_json()["https"] is True


def test_access_endpoint_remote_off(ctx, monkeypatch):
    app, client, _ = ctx
    app.config["DEVICE_CONFIG"].values["remote_access"] = "off"
    monkeypatch.setattr(pwa.remote_access, "local_info", lambda port=80: LOCAL)
    assert client.get("/api/v1/access").get_json()["remote"] == {"state": "off"}
    assert client.post("/api/v1/access/connect").status_code == 400


def test_connect_returns_login_url_and_watches(ctx, monkeypatch):
    _, client, _ = ctx
    monkeypatch.setattr(pwa.remote_access, "local_info", lambda port=80: LOCAL)
    monkeypatch.setattr(pwa.remote_access, "tailscale_installed", lambda: True)
    monkeypatch.setattr(pwa.welcome, "remote_state", lambda cfg, start_login=False:
                        {"state": "needs_login", "auth_url": "https://login.tailscale.com/a/9"})
    watched = []
    monkeypatch.setattr(pwa.remote_access, "watch_login", lambda cb: watched.append(cb))
    r = client.post("/api/v1/access/connect")
    assert r.status_code == 200
    assert r.get_json()["remote"]["auth_url"] == "https://login.tailscale.com/a/9"
    assert len(watched) == 1


def test_screen_test_and_welcome_jobs(ctx, monkeypatch):
    app, client, _ = ctx
    monkeypatch.setenv("SRC_DIR", SRC_DIR)   # fonts
    shown = []
    app.config["DISPLAY_MANAGER"] = SimpleNamespace(display_image=lambda image: shown.append(image))
    app.config["REFRESH_TASK"].condition = threading.Lock()
    app.config["DEVICE_CONFIG"].values["display_type"] = "epd7in3e"

    assert client.post("/api/v1/screen/test").status_code == 202
    assert wait_job(client)["state"] == "done"

    monkeypatch.setattr(pwa.welcome, "remote_state", lambda cfg, start_login=False: None)
    monkeypatch.setattr(pwa.welcome.remote_access, "local_info", lambda port=80: LOCAL)
    assert client.post("/api/v1/screen/welcome").status_code == 202
    job = wait_job(client)
    assert job["state"] == "done", job
    assert [img.size for img in shown] == [(800, 480), (800, 480)]
    assert all(isinstance(img, Image.Image) for img in shown)
