"""Display jobs: one e-ink refresh at a time, run in the background.

A colour e-ink refresh takes 30 s to over a minute, so requests that change
the screen answer right away and the app follows the job through the status.
"""

import logging
import threading
import time
import uuid

logger = logging.getLogger(__name__)


class DisplayJobs:
    def __init__(self):
        self._lock = threading.Lock()
        self._job = None
        self._last_duration = None   # seconds taken by the last successful job, used as an estimate

    def busy(self):
        with self._lock:
            return self._job is not None and self._job["state"] == "processing"

    def start(self, action, label=None, preview_url=None, on_success=None, source="app", wrap=None):
        """Run `action()` in a thread; returns the job view, or None if a job is already running.

        `wrap(fn)` runs fn inside a context (e.g. the Flask app context).
        """
        with self._lock:
            if self._job is not None and self._job["state"] == "processing":
                return None
            job = {"id": uuid.uuid4().hex[:12], "state": "processing", "label": label, "preview_url": preview_url,
                   "source": source, "started": time.monotonic(), "finished": None, "error": None,
                   "estimate": self._last_duration}
            self._job = job

        def run():
            try:
                action()
                if on_success:
                    on_success()
                error = None
            except Exception as e:
                logger.exception(f"Display job '{label}' failed")
                error = getattr(e, "user_message", None) or f"Échec de l'affichage : {e}"
            self._finish(job, error)

        target = (lambda: wrap(run)) if wrap else run
        threading.Thread(target=target, name=f"display-{job['id']}", daemon=True).start()
        return self.view()

    def _finish(self, job, error):
        with self._lock:
            job["finished"] = time.monotonic()
            duration = job["finished"] - job["started"]
            if error:
                job["state"], job["error"] = "error", error
            else:
                job["state"] = "done"
                self._last_duration = duration
        logger.info(f"Display job {job['id']} ({job['label']}) {job['state']} in {duration:.1f}s")

    def view(self):
        with self._lock:
            job = self._job
            if job is None:
                return None
            end = job["finished"] or time.monotonic()
            return {
                "id": job["id"], "state": job["state"], "label": job["label"], "preview_url": job["preview_url"],
                "source": job["source"], "elapsed_seconds": round(end - job["started"], 1),
                "estimate_seconds": round(job["estimate"]) if job["estimate"] is not None else None,
                "error": job["error"],
            }
