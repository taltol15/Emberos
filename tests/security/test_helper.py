"""Privileged helper: allowlist, argument validation, peer check, no secrets in argv."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import stat
from pathlib import Path
from typing import Any

import pytest

from emberos import helper as H
from emberos.paths import Paths


class FakeRun:
    def __init__(self, outputs: dict[str, tuple[int, str]] | None = None) -> None:
        self.calls: list[list[str]] = []
        self.outputs = outputs or {}

    def __call__(self, argv: list[str], timeout: float) -> tuple[int, str]:
        self.calls.append(argv)
        for key, out in self.outputs.items():
            if key in " ".join(argv):
                return out
        return 0, ""


def make(tmp_path: Path, run: FakeRun) -> H.Helper:
    root = tmp_path / "root"
    (root / "usr/share/zoneinfo/Asia").mkdir(parents=True)
    (root / "usr/share/zoneinfo/Asia/Jerusalem").write_bytes(b"TZif")
    (root / "etc").mkdir(parents=True)
    (root / "etc/hosts").write_text("127.0.0.1\tlocalhost\n127.0.1.1\traspberrypi\n")
    clock = [1000.0]
    h = H.Helper(paths=Paths(root), run=run, clock=lambda: clock[0])
    h._clock_box = clock  # type: ignore[attr-defined]
    return h


def test_validation() -> None:
    for bad in ["", "-x", "x-", "UPPER", "a" * 64, "a.b", "a b", "localhost", None, 5, "x;reboot"]:
        with pytest.raises(H.HelperError):
            H.valid_hostname(bad)
    assert H.valid_hostname("living-room") == "living-room"
    for bad in ["", "a" * 33, "x\ny", None]:
        with pytest.raises(H.HelperError):
            H.valid_ssid(bad)
    assert H.valid_ssid("Home WiFi ✓") == "Home WiFi ✓"
    for bad in ["short", "x" * 64, "pässword", "a\nbcdefghi", 12345678]:
        with pytest.raises(H.HelperError):
            H.valid_psk(bad)
    assert H.valid_psk("") is None and H.valid_psk("hunter22") == "hunter22"
    assert H.valid_psk("a" * 64) == "a" * 64  # raw hex PSK


def test_timezone_validation(tmp_path: Path) -> None:
    h = make(tmp_path, FakeRun())
    assert h.set_timezone({"timezone": "Asia/Jerusalem"}) == {"timezone": "Asia/Jerusalem"}
    assert h.run.calls[-1] == ["timedatectl", "set-timezone", "Asia/Jerusalem"]  # type: ignore[attr-defined]
    for bad in ["../../etc/passwd", "Asia/Nowhere", "Asia", "/etc/passwd", "Asia/Jerusalem; reboot", None]:
        with pytest.raises(H.HelperError):
            h.set_timezone({"timezone": bad})


def test_hostname_updates_hosts(tmp_path: Path) -> None:
    run = FakeRun()
    h = make(tmp_path, run)
    r = h.set_hostname({"hostname": "fireplace"})
    assert r["hostname"] == "fireplace"
    assert ["hostnamectl", "set-hostname", "fireplace"] in run.calls
    hosts = (h.paths.root / "etc/hosts").read_text()
    assert "127.0.1.1\tfireplace" in hosts and "raspberrypi" not in hosts and "127.0.0.1\tlocalhost" in hosts


def test_power_is_delayed_and_rate_limited(tmp_path: Path) -> None:
    run = FakeRun()
    h = make(tmp_path, run)
    assert h.power("reboot")["scheduled"] == "reboot"
    assert run.calls[-1] == ["systemd-run", "--no-block", "--on-active=3", "systemctl", "reboot"]
    with pytest.raises(H.HelperError) as e:
        h.power("poweroff")
    assert e.value.code == "busy"
    h._clock_box[0] += 61  # type: ignore[attr-defined]
    assert h.power("poweroff")["scheduled"] == "poweroff"


def test_wifi_connect_keeps_password_out_of_argv(tmp_path: Path) -> None:
    run = FakeRun()
    h = make(tmp_path, run)
    r = h.wifi_connect({"ssid": " My\\Net", "password": "secret-pass-1"})
    assert r == {"connected": True}
    assert all("secret-pass-1" not in " ".join(c) for c in run.calls)
    files = list(h.nm_dir.glob("*.nmconnection"))
    assert len(files) == 1 and oct(files[0].stat().st_mode & 0o777) == "0o600"
    text = files[0].read_text()
    assert "psk=secret-pass-1" in text and "ssid=\\sMy\\\\Net" in text and "key-mgmt=wpa-psk" in text
    open_net = h.wifi_connect({"ssid": "Cafe", "password": ""})
    assert open_net["connected"]
    assert "[wifi-security]" not in (h.nm_dir / f"{H.con_id_for('Cafe')}.nmconnection").read_text()
    h.wifi_forget({"ssid": "Cafe"})
    assert not (h.nm_dir / f"{H.con_id_for('Cafe')}.nmconnection").exists()


def test_wifi_connect_failure_reported(tmp_path: Path) -> None:
    h = make(tmp_path, FakeRun({"connection up": (4, "Error: Connection activation failed: Secrets were required")}))
    r = h.wifi_connect({"ssid": "Home", "password": "wrong-password"})
    assert r["connected"] is False and "Secrets" in r["message"] and r["wrong_password"] is True
    # a profile that does not work is not kept (NetworkManager would keep trying it)
    assert list(h.nm_dir.glob("*.nmconnection")) == []


def test_wifi_connect_failure_restores_the_previous_profile(tmp_path: Path) -> None:
    run = FakeRun()
    h = make(tmp_path, run)
    assert h.wifi_connect({"ssid": "Home", "password": "right-password"})["connected"]
    path = h.nm_dir / f"{H.con_id_for('Home')}.nmconnection"
    good = path.read_text()
    run.outputs["connection up"] = (4, "Error: Connection activation failed: Secrets were required")
    assert h.wifi_connect({"ssid": "Home", "password": "typo-password"})["connected"] is False
    assert path.read_text() == good and stat.S_IMODE(path.stat().st_mode) == 0o600


def test_scan_parsing() -> None:
    out = "\n".join(
        [
            "*:Home\\:5G:80:WPA2",
            " :Home\\:5G:60:WPA2",
            " :Cafe:40:",
            " ::90:WPA2",  # hidden network
            " :Neighbour:30:WPA1 WPA2",
        ]
    )
    nets = H.parse_scan(out)
    assert [n["ssid"] for n in nets] == ["Home:5G", "Cafe", "Neighbour"]
    assert nets[0]["in_use"] and nets[0]["signal"] == 80 and nets[0]["secure"]
    assert nets[1]["secure"] is False


def test_hotspot(tmp_path: Path) -> None:
    run = FakeRun({"device status": (0, "wlan0:wifi:disconnected:\neth0:ethernet:unavailable:")})
    h = make(tmp_path, run)
    r = h.hotspot_start()
    assert r["ssid"].startswith("EmberOS-Setup-") and len(r["password"]) == 10
    calls = [" ".join(c) for c in run.calls]
    assert not any(r["password"] in c for c in calls)  # never on a command line
    assert any("connection up id emberos-setup" in c for c in calls)
    key = h.nm_dir / "emberos-setup.nmconnection"
    assert stat.S_IMODE(key.stat().st_mode) == 0o600
    text = key.read_text()
    assert "mode=ap" in text and "autoconnect=false" in text and f"psk={r['password']}" in text
    assert "interface-name=wlan0" in text and "method=shared" in text
    h.hotspot_stop()
    assert not key.exists()
    # reopening after a failed switch keeps the same name and password
    again = h.hotspot_start({"ssid": r["ssid"], "password": r["password"]})
    assert (again["ssid"], again["password"]) == (r["ssid"], r["password"])
    for bad in (
        {"ssid": "Home", "password": r["password"]},
        {"ssid": r["ssid"], "password": "x\nmode=infra"},
        {"ssid": r["ssid"], "password": "abcdefghil"},
    ):
        other = h.hotspot_start(bad)  # anything else: a fresh network
        assert other["ssid"] != bad["ssid"] or other["password"] != bad["password"]
    run2 = FakeRun({"device status": (0, "eth0:ethernet:connected:Wired")})
    with pytest.raises(H.HelperError):
        make(tmp_path / "b", run2).hotspot_start()


def test_request_handling_and_peer_check(tmp_path: Path) -> None:
    h = make(tmp_path, FakeRun())
    ok = H.handle_request(h, b'{"cmd":"info"}', 0, {0})
    assert ok["ok"] and "hostname" in ok["result"]
    assert H.handle_request(h, b'{"cmd":"info"}', 1234, {0})["error"]["code"] == "forbidden"
    for raw, code in [
        (b"nope", "bad_request"),
        (b'{"cmd":"rm","args":{}}', "unknown_command"),
        (b'{"cmd":"__init__"}', "unknown_command"),
        (b'{"cmd":"info","args":[1]}', "bad_request"),
        (b'{"cmd":"set_hostname","args":{"hostname":"$(id)"}}', "invalid_argument"),
    ]:
        assert H.handle_request(h, raw, 0, {0})["error"]["code"] == code, raw


async def test_socket_roundtrip(tmp_path: Path) -> None:
    h = make(tmp_path, FakeRun())
    path = tmp_path / "helper.sock"
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(path))
    srv.listen(4)
    task = asyncio.create_task(H.serve(h, srv, idle_exit=0.5))
    reader, writer = await asyncio.open_unix_connection(str(path))
    writer.write(b'{"cmd":"info"}\n')
    await writer.drain()
    reply: dict[str, Any] = json.loads(await reader.readline())
    writer.close()
    assert reply["ok"] is (os.geteuid() == 0 or os.geteuid() in H.allowed_uids())
    await asyncio.wait_for(task, 10)  # exits when idle


def test_wifi_saved_lists_ssids_not_passwords(tmp_path: Path) -> None:
    run = FakeRun(
        {
            "NAME,TYPE": (0, "netplan-wlan0-Home:802-11-wireless\nemberos-setup:802-11-wireless\nWired:802-3-ethernet"),
            "id netplan-wlan0-Home": (0, "Home\\:5G\n"),
        }
    )
    h = make(tmp_path, run)
    assert h.wifi_saved() == ["Home:5G"]  # the setup network itself is not a saved network
    assert H.handle_request(h, b'{"cmd":"wifi_saved"}', 0, {0})["result"] == ["Home:5G"]
