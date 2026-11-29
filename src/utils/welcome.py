"""Show the welcome screen on the frame (InkyPi fork).

Used at first boot (device.json "startup": true, set by the installer) and
from the app. When Tailscale still needs a login, the screen carries the login
QR code; once the user has logged in, HTTPS is enabled and the screen is
redrawn with the frame's HTTPS address.
"""

import logging
import threading

from utils import remote_access
from utils.setup_screen import frame_size, welcome_image

logger = logging.getLogger(__name__)


def remote_enabled(device_config):
    return device_config.get_config("remote_access", default="tailscale") != "off"


def remote_state(device_config, start_login=False):
    """Tailscale info for the welcome screen and the app, or None when remote access is off."""
    if not remote_enabled(device_config) or not remote_access.tailscale_installed():
        return None
    info = remote_access.start_login() if start_login else remote_access.tailscale_info()
    if info["state"] == "running" and not info.get("https"):
        ok, enable_url = remote_access.ensure_https()
        info["https"] = ok
        info["enable_url"] = enable_url
    return info


def build(device_config, version=None, start_login=False, wait_network=False):
    """Returns (image, remote info)."""
    if wait_network:
        remote_access.wait_for_ip()
    remote = remote_state(device_config, start_login)
    image = welcome_image(frame_size(device_config), device_config.get_config("name", default=None),
                          remote_access.local_info(), remote, version)
    return image, remote


def show(device_config, display_manager, lock, version=None, start_login=True, wait_network=False):
    """Draw the welcome screen; if Tailscale awaits a login, redraw it once connected."""
    image, remote = build(device_config, version, start_login, wait_network)
    with lock:
        display_manager.display_image(image)
    if remote and remote["state"] == "needs_login":
        remote_access.watch_login(lambda: show(device_config, display_manager, lock, version, start_login=False))
    return remote


def show_in_background(device_config, display_manager, lock, version=None):
    """At boot: don't hold up the web server while waiting for Wi-Fi, Tailscale and the panel."""
    def run():
        try:
            show(device_config, display_manager, lock, version, start_login=True, wait_network=True)
        except Exception:
            logger.exception("Welcome screen failed")

    threading.Thread(target=run, name="welcome-screen", daemon=True).start()
