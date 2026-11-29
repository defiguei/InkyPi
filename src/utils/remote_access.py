"""Network and Tailscale state for the welcome screen and the app (InkyPi fork).

Tailscale gives the frame an HTTPS address reachable from anywhere
(https://<name>.<tailnet>.ts.net/app). HTTPS is what lets a phone install the
web app. Everything here degrades gracefully: no Tailscale, no Wi-Fi tool or
no network simply yields empty fields.

The app runs as root, so it can drive the `tailscale` CLI directly.
"""

import json
import logging
import re
import shutil
import socket
import subprocess
import threading
import time

logger = logging.getLogger(__name__)

APP_PATH = "/app/"
LOGIN_WAIT_SECONDS = 20        # time for tailscaled to hand out a login URL
WATCH_SECONDS = 30 * 60        # how long to wait for the user to finish logging in
WATCH_INTERVAL = 5
URL_RE = re.compile(r"https://login\.tailscale\.com/\S+")

_watch_lock = threading.Lock()
_watching = False


def _run(args, timeout=10):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)


# --- local network -----------------------------------------------------------

def local_ip():
    """Address of the interface used for outgoing traffic (no packet is sent)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            return None if ip.startswith("127.") else ip
    except OSError:
        return None


def wait_for_ip(timeout=45):
    """At boot Wi-Fi may come up after the service: wait a little for an address."""
    deadline = time.monotonic() + timeout
    while True:
        ip = local_ip()
        if ip or time.monotonic() >= deadline:
            return ip
        time.sleep(2)


def wifi_name():
    for args, parse in (
        (["iwgetid", "-r"], lambda out: out.strip()),
        (["nmcli", "-t", "-f", "active,ssid", "dev", "wifi"],
         lambda out: next((line[4:] for line in out.splitlines() if line.startswith("yes:")), "")),
    ):
        if not shutil.which(args[0]):
            continue
        try:
            name = parse(_run(args, timeout=5).stdout)
            if name:
                return name
        except (OSError, subprocess.SubprocessError):
            pass
    return None


def local_info(port=80):
    hostname = socket.gethostname()
    ip = local_ip()
    suffix = "" if port == 80 else f":{port}"
    return {
        "hostname": hostname,
        "ip": ip,
        "wifi": wifi_name(),
        "url": f"http://{hostname}.local{suffix}{APP_PATH}",
        "ip_url": f"http://{ip}{suffix}{APP_PATH}" if ip else None,
    }


# --- Tailscale ---------------------------------------------------------------

def tailscale_installed():
    return shutil.which("tailscale") is not None


def _status_json():
    result = _run(["tailscale", "status", "--json"])
    return json.loads(result.stdout or "{}")


def _serve_configured():
    try:
        data = json.loads(_run(["tailscale", "serve", "status", "--json"]).stdout or "{}")
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
    return bool(data.get("Web"))


def tailscale_info():
    """{"state": absent|running|needs_login|stopped|error, "url", "auth_url", "tailnet", ...}"""
    if not tailscale_installed():
        return {"state": "absent"}
    try:
        data = _status_json()
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        logger.warning(f"tailscale status failed: {e}")
        return {"state": "error"}

    backend = data.get("BackendState")
    info = {"state": "stopped", "url": None, "auth_url": data.get("AuthURL") or None, "tailnet": None}
    if backend == "Running":
        info["state"] = "running"
        dns_name = ((data.get("Self") or {}).get("DNSName") or "").rstrip(".")
        info["tailnet"] = (data.get("CurrentTailnet") or {}).get("Name")
        info["https"] = _serve_configured()
        if dns_name:
            info["url"] = f"https://{dns_name}{APP_PATH}"
    elif backend in ("NeedsLogin", "NoState", "NeedsMachineAuth"):
        info["state"] = "needs_login"
    return info


def start_login():
    """Ask tailscaled for a login URL (the `tailscale up` process waits for the user)."""
    info = tailscale_info()
    if info["state"] != "needs_login" or info.get("auth_url"):
        return info
    try:
        subprocess.Popen(["tailscale", "up", "--accept-dns=false"], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as e:
        logger.warning(f"tailscale up failed: {e}")
        return info
    deadline = time.monotonic() + LOGIN_WAIT_SECONDS
    while time.monotonic() < deadline:
        time.sleep(1)
        info = tailscale_info()
        if info.get("auth_url") or info["state"] == "running":
            break
    return info


def ensure_https():
    """Publish the app on the tailnet in HTTPS (`tailscale serve`).

    Returns (ok, enable_url): if HTTPS certificates are not enabled on the
    tailnet yet, tailscale prints a page to enable them and waits; that page
    is returned so it can be shown to the user.
    """
    if _serve_configured():
        return True, None
    try:
        result = _run(["tailscale", "serve", "--bg", "--yes", "80"], timeout=20)
        output = result.stdout + result.stderr
    except subprocess.TimeoutExpired as e:
        output = "".join(part.decode() if isinstance(part, bytes) else (part or "")
                         for part in (e.stdout, e.stderr))
    except (OSError, subprocess.SubprocessError) as e:
        logger.warning(f"tailscale serve failed: {e}")
        return False, None
    if _serve_configured():
        return True, None
    match = URL_RE.search(output)
    logger.warning(f"tailscale serve not enabled: {output.strip()[:300]}")
    return False, match.group(0) if match else None


def watch_login(on_connected):
    """Wait in the background for the login to finish, then enable HTTPS and call on_connected()."""
    global _watching
    with _watch_lock:
        if _watching:
            return False
        _watching = True

    def run():
        global _watching
        try:
            deadline = time.monotonic() + WATCH_SECONDS
            while time.monotonic() < deadline:
                time.sleep(WATCH_INTERVAL)
                if tailscale_info()["state"] == "running":
                    ensure_https()
                    logger.info("Tailscale connected")
                    on_connected()
                    return
        except Exception:
            logger.exception("Tailscale login watcher failed")
        finally:
            with _watch_lock:
                _watching = False

    threading.Thread(target=run, name="tailscale-login-watch", daemon=True).start()
    return True
