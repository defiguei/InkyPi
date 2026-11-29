"""Wi-Fi networks through NetworkManager (`nmcli`), used by Raspberry Pi OS since Bookworm.

The app runs as root, so it can add, switch and forget networks. Switching
network is risky from a phone (the phone may be on the old network): the
switch runs in the background and falls back to the previous network if the
new one doesn't connect.
"""

import logging
import os
import shutil
import subprocess
import threading
import time

logger = logging.getLogger(__name__)

CONNECT_TIMEOUT = 45
_switch_lock = threading.Lock()
_last_switch = {"state": None, "ssid": None, "message": None, "time": None}


class WifiError(RuntimeError):
    pass


def available():
    return shutil.which("nmcli") is not None


def _nmcli(*args, timeout=20, check=True):
    try:
        result = subprocess.run(["nmcli", *args], capture_output=True, text=True, timeout=timeout,
                                stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as e:
        raise WifiError(f"nmcli : {e}") from e
    if check and result.returncode != 0:
        message = (result.stderr or result.stdout).strip().splitlines()
        raise WifiError(message[-1] if message else f"nmcli a échoué ({result.returncode})")
    return result.stdout


def _split(line):
    """Split an `nmcli -t` line (':' separated, '\\:' escaped)."""
    fields, current, escape = [], "", False
    for char in line:
        if escape:
            current += char
            escape = False
        elif char == "\\":
            escape = True
        elif char == ":":
            fields.append(current)
            current = ""
        else:
            current += char
    fields.append(current)
    return fields


def _interface():
    return "wlan0" if os.path.exists("/sys/class/net/wlan0") else None


def saved():
    """Saved Wi-Fi profiles: [{"name", "ssid", "active", "priority"}]."""
    profiles = []
    for line in _nmcli("-t", "-f", "NAME,TYPE,AUTOCONNECT-PRIORITY,ACTIVE", "connection", "show").splitlines():
        fields = _split(line)
        if len(fields) < 4 or fields[1] not in ("802-11-wireless", "wifi"):
            continue
        name = fields[0]
        try:
            ssid = _nmcli("-g", "802-11-wireless.ssid", "connection", "show", name, timeout=10).strip() or name
        except WifiError:
            ssid = name
        try:
            priority = int(fields[2])
        except ValueError:
            priority = 0
        profiles.append({"name": name, "ssid": ssid, "active": fields[3] == "yes", "priority": priority})
    return profiles


def scan(rescan=True):
    """Networks in range, strongest first: [{"ssid", "signal", "secure", "active"}]."""
    args = ["-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "device", "wifi", "list"]
    if rescan:
        args += ["--rescan", "yes"]
    networks = {}
    for line in _nmcli(*args, timeout=30).splitlines():
        fields = _split(line)
        if len(fields) < 4 or not fields[1]:
            continue
        ssid = fields[1]
        try:
            signal = int(fields[2])
        except ValueError:
            signal = 0
        entry = {"ssid": ssid, "signal": signal, "secure": fields[3] not in ("", "--"), "active": fields[0] == "*"}
        if ssid not in networks or signal > networks[ssid]["signal"] or entry["active"]:
            networks[ssid] = {**entry, "active": entry["active"] or networks.get(ssid, {}).get("active", False)}
    return sorted(networks.values(), key=lambda n: (not n["active"], -n["signal"]))


def status():
    info = {"available": available(), "ssid": None, "signal": None, "last_switch": dict(_last_switch)}
    if not info["available"]:
        return info
    try:
        for network in scan(rescan=False):
            if network["active"]:
                info["ssid"], info["signal"] = network["ssid"], network["signal"]
                break
    except WifiError as e:
        logger.warning(f"Wi-Fi status failed: {e}")
    return info


def _validate(ssid, password):
    ssid = (ssid or "").strip()
    if not ssid or len(ssid.encode()) > 32:
        raise WifiError("Nom de réseau invalide.")
    password = password or ""
    if password and not 8 <= len(password) <= 63:
        raise WifiError("Le mot de passe Wi-Fi doit faire entre 8 et 63 caractères.")
    return ssid, password


def add(ssid, password="", hidden=False):
    """Save a network (connected automatically when in range); returns the profile name.

    An existing profile for the same SSID gets the new password.
    """
    ssid, password = _validate(ssid, password)
    existing = next((p for p in saved() if p["ssid"] == ssid), None)
    if existing:
        name = existing["name"]
        args = ["connection", "modify", name, "802-11-wireless.hidden", "yes" if hidden else "no"]
    else:
        name = ssid
        args = ["connection", "add", "type", "wifi", "con-name", name, "ssid", ssid,
                "connection.autoconnect", "yes", "802-11-wireless.hidden", "yes" if hidden else "no"]
        interface = _interface()
        if interface:
            args[4:4] = ["ifname", interface]
    if password:
        args += ["wifi-sec.key-mgmt", "wpa-psk", "wifi-sec.psk", password]
    elif not existing:
        pass   # open network
    _nmcli(*args)
    logger.info(f"Wi-Fi network saved: {ssid}")
    return name


def forget(name):
    profile = next((p for p in saved() if p["name"] == name), None)
    if profile is None:
        raise WifiError("Réseau inconnu.")
    if profile["active"]:
        raise WifiError("C'est le réseau utilisé en ce moment : connecte d'abord le cadre à un autre réseau.")
    _nmcli("connection", "delete", name)
    logger.info(f"Wi-Fi network forgotten: {name}")


def switch(name):
    """Connect to a saved network in the background, back to the previous one on failure."""
    profiles = saved()
    target = next((p for p in profiles if p["name"] == name), None)
    if target is None:
        raise WifiError("Réseau inconnu.")
    previous = next((p for p in profiles if p["active"]), None)
    if not _switch_lock.acquire(blocking=False):
        raise WifiError("Un changement de réseau est déjà en cours.")

    def run():
        try:
            _last_switch.update(state="switching", ssid=target["ssid"], message=None, time=time.time())
            try:
                _nmcli("--wait", str(CONNECT_TIMEOUT), "connection", "up", name, timeout=CONNECT_TIMEOUT + 15)
                _last_switch.update(state="ok", message=f"Connecté à « {target['ssid']} ».", time=time.time())
                logger.info(f"Wi-Fi switched to {target['ssid']}")
            except WifiError as e:
                logger.warning(f"Wi-Fi switch to {target['ssid']} failed: {e}")
                message = f"Connexion à « {target['ssid']} » impossible ({e})."
                if previous and previous["name"] != name:
                    try:
                        _nmcli("--wait", str(CONNECT_TIMEOUT), "connection", "up", previous["name"],
                               timeout=CONNECT_TIMEOUT + 15)
                        message += f" Retour sur « {previous['ssid']} »."
                    except WifiError as e2:
                        logger.error(f"Wi-Fi fallback to {previous['ssid']} failed: {e2}")
                _last_switch.update(state="failed", message=message, time=time.time())
        finally:
            _switch_lock.release()

    threading.Thread(target=run, name="wifi-switch", daemon=True).start()
    return {"from": previous["ssid"] if previous else None, "to": target["ssid"]}
