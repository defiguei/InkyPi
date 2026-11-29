#!/usr/bin/env python3
"""InkyPi photo frame: web app + scheduler driving the e-ink panel."""

import argparse
import logging
import logging.config
import os
import random
import warnings

logging.config.fileConfig(os.path.join(os.path.dirname(__file__), "config", "logging.conf"))
# suppress warning from inky library https://github.com/pimoroni/inky/issues/205
warnings.filterwarnings("ignore", message=".*Busy Wait: Held high.*")

from flask import Flask                                  # noqa: E402
from pi_heif import register_heif_opener                  # noqa: E402
from waitress import serve                                # noqa: E402

from blueprints.common import git_commit                  # noqa: E402
from blueprints.library_api import library_bp             # noqa: E402
from blueprints.playlists_api import playlists_bp         # noqa: E402
from blueprints.pwa import pwa_bp                         # noqa: E402
from blueprints.settings_api import settings_bp           # noqa: E402
from blueprints.widgets_api import widgets_bp             # noqa: E402
from config import Config                                 # noqa: E402
from display.display_manager import DisplayManager        # noqa: E402
from frame.core import Frame                              # noqa: E402
from utils import welcome                                 # noqa: E402

logger = logging.getLogger(__name__)

parser = argparse.ArgumentParser(description="InkyPi Display Server")
parser.add_argument("--dev", action="store_true", help="Run in development mode")
args = parser.parse_args()

if args.dev:
    Config.config_file = os.path.join(Config.BASE_DIR, "config", "device_dev.json")
    PORT = 8080
    logger.info("Starting InkyPi in DEVELOPMENT mode on port 8080")
else:
    PORT = 80
    logger.info("Starting InkyPi in PRODUCTION mode on port 80")
logging.getLogger("waitress.queue").setLevel(logging.ERROR)

register_heif_opener()   # HEIC photos from iPhones

device_config = Config()
display_manager = DisplayManager(device_config)
frame = Frame(device_config, display_manager)

app = Flask(__name__)
app.config["DEVICE_CONFIG"] = device_config
app.config["DISPLAY_MANAGER"] = display_manager
app.config["FRAME"] = frame
app.config["MAX_CONTENT_LENGTH"] = 40 * 1024 * 1024   # one photo per request
for blueprint in (pwa_bp, library_bp, playlists_bp, widgets_bp, settings_bp):
    app.register_blueprint(blueprint)


if __name__ == "__main__":
    frame.start()

    # first boot (set by the installer): welcome screen with the QR codes for the app and Tailscale
    if device_config.get_config("startup") is True:
        logger.info("Startup flag is set, displaying the welcome screen")
        device_config.update_value("startup", False, write=True)
        welcome.show_in_background(
            device_config,
            lambda image: frame.show_image(image, {"kind": "screen", "id": "welcome", "label": "Écran d'accueil"}),
            git_commit())

    try:
        app.secret_key = str(random.randint(100000, 999999))
        # several threads: a photo upload must not block the status polls
        serve(app, host="0.0.0.0", port=PORT, threads=4)
    finally:
        frame.stop()
