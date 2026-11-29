"""Small JSON files kept in src/config (untracked), written atomically."""

import copy
import json
import logging
import os
import threading

from utils.app_utils import resolve_path

logger = logging.getLogger(__name__)


class JsonFile:
    """A dict persisted to config/<name>; callers hold `lock` while reading or changing `data`."""

    def __init__(self, relative_path, default):
        self.relative_path = relative_path
        self.default = default
        self.lock = threading.RLock()
        self._data = None

    @property
    def path(self):
        return resolve_path(self.relative_path)

    @property
    def data(self):
        with self.lock:
            if self._data is None:
                self._data = copy.deepcopy(self.default)
                try:
                    with open(self.path, encoding="utf-8") as f:
                        loaded = json.load(f)
                    if isinstance(loaded, dict):
                        self._data.update(loaded)
                except FileNotFoundError:
                    pass
                except Exception as e:
                    logger.warning(f"Could not read {self.relative_path}, starting fresh: {e}")
                    try:
                        os.replace(self.path, self.path + ".broken")
                    except OSError:
                        pass
                self.on_load(self._data)
            return self._data

    def on_load(self, data):
        """Hook for migrations."""

    def save(self):
        with self.lock:
            path = self.path
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = f"{path}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._data, f, ensure_ascii=False, indent=1)
            os.replace(tmp, path)

    def reset(self):
        with self.lock:
            self._data = None
