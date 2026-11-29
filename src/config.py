"""Device settings (src/config/device.json): panel, orientation, name, timezone, image settings."""

import json
import logging
import os
import threading

logger = logging.getLogger(__name__)


class Config:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    config_file = os.path.join(BASE_DIR, "config", "device.json")
    # the image currently on the panel (as drawn, before rotation)
    current_image_file = os.path.join(BASE_DIR, "static", "images", "current_image.png")

    def __init__(self):
        self._lock = threading.RLock()
        self.config = self.read_config()

    def read_config(self):
        with open(self.config_file, encoding="utf-8") as f:
            return json.load(f)

    def write_config(self):
        with self._lock:
            tmp = f"{self.config_file}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.config, f, indent=4, ensure_ascii=False)
            os.replace(tmp, self.config_file)

    def get_config(self, key=None, default={}):
        if key is not None:
            return self.config.get(key, default)
        return self.config

    def get_resolution(self):
        width, height = self.get_config("resolution")
        return int(width), int(height)

    def update_value(self, key, value, write=False):
        with self._lock:
            self.config[key] = value
            if write:
                self.write_config()
