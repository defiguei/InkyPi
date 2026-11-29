"""Wi-Fi through a fake nmcli."""
import subprocess
import time

import pytest

from frame import wifi


class FakeNmcli:
    def __init__(self):
        self.profiles = {"preconfigured": {"ssid": "Maison", "active": True}}
        self.calls = []
        self.fail_up = set()

    def __call__(self, args, **kwargs):
        args = args[1:]
        self.calls.append(args)
        out, code = "", 0
        if args[:3] == ["-t", "-f", "NAME,TYPE,AUTOCONNECT-PRIORITY,ACTIVE"]:
            out = "\n".join(f"{n.replace(':', chr(92) + ':')}:802-11-wireless:0:{'yes' if p['active'] else 'no'}"
                            for n, p in self.profiles.items()) + "\nlo:loopback:0:yes\n"
        elif args[:2] == ["-g", "802-11-wireless.ssid"]:
            out = self.profiles[args[-1]]["ssid"] + "\n"
        elif args[:3] == ["-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY"]:
            out = "*:Maison:70:WPA2\n:Voisin\\:5G:40:WPA2\n:Voisin\\:5G:55:WPA2\n::20:\n:Café:30:\n"
        elif args[:3] == ["connection", "add", "type"]:
            name = args[args.index("con-name") + 1]
            self.profiles[name] = {"ssid": args[args.index("ssid") + 1], "active": False}
        elif args[:2] == ["connection", "delete"]:
            del self.profiles[args[2]]
        elif "up" in args:
            name = args[-1]
            if name in self.fail_up:
                out, code = "Error: Connection activation failed: Secrets were required", 4
            else:
                for n, p in self.profiles.items():
                    p["active"] = n == name
        return subprocess.CompletedProcess(args, code, stdout=out if code == 0 else "", stderr=out if code else "")


@pytest.fixture
def nmcli(monkeypatch):
    fake = FakeNmcli()
    monkeypatch.setattr(wifi.shutil, "which", lambda name: "/usr/bin/nmcli")
    monkeypatch.setattr(wifi.subprocess, "run", fake)
    return fake


def test_scan_merges_and_unescapes(nmcli):
    networks = wifi.scan()
    assert [(n["ssid"], n["signal"], n["active"]) for n in networks] == [
        ("Maison", 70, True), ("Voisin:5G", 55, False), ("Café", 30, False)]
    assert networks[2]["secure"] is False
    assert wifi.status()["ssid"] == "Maison"


def test_add_validates_and_saves(nmcli):
    with pytest.raises(wifi.WifiError, match="8 et 63"):
        wifi.add("Chalet", "court")
    assert wifi.add("Chalet", "motdepasse123") == "Chalet"
    add = next(c for c in nmcli.calls if c[:2] == ["connection", "add"])
    assert add[add.index("wifi-sec.psk") + 1] == "motdepasse123"
    assert [p["ssid"] for p in wifi.saved()] == ["Maison", "Chalet"]


def test_forget_refuses_current_network(nmcli):
    with pytest.raises(wifi.WifiError, match="utilisé en ce moment"):
        wifi.forget("preconfigured")
    wifi.add("Chalet", "")
    wifi.forget("Chalet")
    assert "Chalet" not in nmcli.profiles


def wait_switch():
    deadline = time.monotonic() + 5
    while wifi._last_switch["state"] == "switching" and time.monotonic() < deadline:
        time.sleep(0.02)


def test_switch_falls_back_to_previous_network(nmcli):
    wifi.add("Chalet", "motdepasse123")
    nmcli.fail_up.add("Chalet")
    assert wifi.switch("Chalet") == {"from": "Maison", "to": "Chalet"}
    wait_switch()
    time.sleep(0.05)
    assert wifi._last_switch["state"] == "failed"
    assert "Retour sur « Maison »" in wifi._last_switch["message"]
    assert nmcli.profiles["preconfigured"]["active"]


def test_wifi_api(env, nmcli):
    data = env.client.get("/api/v1/wifi?scan=1").get_json()
    assert data["current"] == "Maison" and len(data["networks"]) == 3
    r = env.post("/api/v1/wifi", {"ssid": "Chalet", "password": "motdepasse123"})
    assert r.status_code == 200 and [p["ssid"] for p in r.get_json()["saved"]] == ["Maison", "Chalet"]
    assert env.post("/api/v1/wifi", {"ssid": "", "password": ""}).status_code == 400
    assert env.client.delete("/api/v1/wifi/preconfigured").status_code == 400
    assert env.client.delete("/api/v1/wifi/Chalet").status_code == 200
