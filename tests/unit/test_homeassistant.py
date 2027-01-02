"""Home Assistant bridge: settings validation, the MQTT client, and the bridge against a real broker."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import socket
import struct
import subprocess
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from emberos.web import homeassistant as HA
from emberos.web import mqtt as M

MOSQUITTO = shutil.which("mosquitto") or ("/usr/sbin/mosquitto" if Path("/usr/sbin/mosquitto").exists() else None)
needs_broker = pytest.mark.skipif(MOSQUITTO is None, reason="mosquitto is not installed")


# ------------------------------------------------------------------ settings


def test_settings_validation() -> None:
    base = HA.HaSettings()
    s = HA.parse_settings({"enabled": True, "host": "homeassistant.local", "username": "ember", "password": "pw"}, base)
    assert s.enabled and s.port == 1883 and s.node_id.startswith("emberos_") and s.discovery_prefix == "homeassistant"
    pub = s.public()
    assert "password" not in pub and pub["password_set"] is True
    # a missing password keeps the stored one; the node id never changes
    s2 = HA.parse_settings({"port": 1884}, s)
    assert s2.password == "pw" and s2.node_id == s.node_id and s2.port == 1884
    assert HA.parse_settings({"password": ""}, s).password == ""
    assert HA.parse_settings({"host": "192.168.0.10"}, s).host == "192.168.0.10"
    for bad in (
        {"enabled": True, "host": ""},
        {"host": "http://ha.local"},
        {"host": "ha.local:1883"},
        {"port": 0},
        {"port": "1883"},
        {"enabled": "yes"},
        {"username": "a\nb"},
        {"discovery_prefix": "../x"},
        {"surprise": 1},
        [],
    ):
        with pytest.raises(HA.SettingsError):
            HA.parse_settings(bad, s)
    # stored settings round trip; damaged ones fall back to "off"
    assert HA.load_settings(HA.stored(s)) == s
    assert HA.load_settings({"enabled": True, "host": "bad host"}) == HA.HaSettings()
    assert HA.load_settings(None) == HA.HaSettings()


async def test_only_local_brokers() -> None:
    assert await HA.resolve_local("127.0.0.1", 1883) == "127.0.0.1"
    assert await HA.resolve_local("192.168.1.20", 1883) == "192.168.1.20"
    assert await HA.resolve_local("100.100.1.2", 1883) == "100.100.1.2"  # VPN range (Tailscale)
    with pytest.raises(M.MqttError, match="local network"):
        await HA.resolve_local("8.8.8.8", 1883)


# ------------------------------------------------------------------ MQTT client


def test_packet_encoding() -> None:
    assert M.encode_length(0) == b"\x00" and M.encode_length(127) == b"\x7f"
    assert M.encode_length(128) == b"\x80\x01" and M.encode_length(16383) == b"\xff\x7f"
    p = M.connect_packet("id", "user", "pw", M.Will("t", b"offline"), 60)
    assert p[0] == 0x10 and b"MQTT\x04" in p
    assert p[p.index(b"MQTT") + 5] == 0x02 | 0x04 | 0x20 | 0x80 | 0x40
    topic, payload, qos, pid = M.parse_publish(0x02, struct.pack("!H", 1) + b"a" + b"\x00\x07" + b"hi")
    assert (topic, payload, qos, pid) == ("a", b"hi", 1, 7)
    for bad in (b"", b"\x00\x05ab", b"\x00\x01\xff"):
        with pytest.raises(M.MqttError):
            M.parse_publish(0, bad)


@contextlib.asynccontextmanager
async def fake_broker(answer: bytes) -> AsyncIterator[int]:
    """A server that answers every connection with fixed bytes."""

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.read(1024)
        writer.write(answer)
        await writer.drain()
        await asyncio.sleep(1)
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    try:
        yield server.sockets[0].getsockname()[1]
    finally:
        server.close()


async def test_client_reports_refusals_and_garbage() -> None:
    async with fake_broker(b"\x20\x02\x00\x04") as port:
        with pytest.raises(M.MqttError, match="wrong user name or password"):
            await M.MqttClient("127.0.0.1", port, "x", timeout=2).connect()
    async with fake_broker(b"HTTP/1.1 400 Bad Request\r\n\r\n") as port:
        with pytest.raises(M.MqttError):
            await M.MqttClient("127.0.0.1", port, "x", timeout=2).connect()
    # accepted, then a packet claiming to be 200 MB: the client closes instead of reading it
    async with fake_broker(b"\x20\x02\x00\x00" + b"\x30" + M.encode_length(200_000_000)) as port:
        c = M.MqttClient("127.0.0.1", port, "x", timeout=2)
        await c.connect()
        with pytest.raises(M.MqttError, match="too large"):
            await asyncio.wait_for(c.wait_closed(), 3)
        await c.close()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        free = s.getsockname()[1]
    with pytest.raises(M.MqttError, match="cannot reach"):
        await M.MqttClient("127.0.0.1", free, "x", timeout=2).connect()


# ------------------------------------------------------------------ against mosquitto


@contextlib.asynccontextmanager
async def broker(tmp_path: Path, password: str | None = None) -> AsyncIterator[int]:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    conf = tmp_path / "mosquitto.conf"
    lines = [f"listener {port} 127.0.0.1", "persistence false"]
    if os.geteuid() == 0:
        lines.append("user root")  # otherwise it drops to a user that cannot read tmp_path
    if password:
        pwfile = tmp_path / "passwd"
        subprocess.run(["mosquitto_passwd", "-b", "-c", str(pwfile), "ember", password], check=True)
        pwfile.chmod(0o600)
        lines += ["allow_anonymous false", f"password_file {pwfile}"]
    else:
        lines.append("allow_anonymous true")
    conf.write_text("\n".join(lines) + "\n")
    assert MOSQUITTO is not None
    proc = subprocess.Popen([MOSQUITTO, "-c", str(conf)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            with contextlib.suppress(OSError):
                _r, w = await asyncio.open_connection("127.0.0.1", port)
                w.close()
                break
            await asyncio.sleep(0.05)
        yield port
    finally:
        proc.terminate()
        proc.wait(5)


class FakePlayer:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.user: dict[str, Any] = {"volume": 60, "muted": False, "stopped": False, "active_scene": "fire"}
        self.clock = "off"
        self.message = ""
        self.weather: Any = None
        self.alerts: list[Any] = []
        self.cec = True
        self.scenes = [{"id": "fire", "name": "Fireplace"}, {"id": "rain", "name": "Rain"}]

    async def __call__(self, cmd: str, args: dict[str, Any] | None) -> Any:
        self.calls.append((cmd, args))
        if cmd == "scenes":
            return {"scenes": self.scenes, "invalid": []}
        if cmd == "status":
            return {
                "state": "stopped" if self.user["stopped"] else "playing",
                "scene": {"id": self.user["active_scene"], "name": "x"},
                "user": dict(self.user),
                "clock": {"mode": self.clock, "message": self.message},
                "display": {"power_control": {"available": self.cec}, "last_power_request": None},
            }
        if cmd in ("play", "stop"):
            self.user["stopped"] = cmd == "stop"
        elif cmd == "volume":
            self.user["volume"] = args["volume"] if args else 0
        elif cmd == "mute":
            self.user["muted"] = bool(args and args["muted"])
        elif cmd == "scene":
            self.user["active_scene"] = args["id"] if args else None
        elif cmd == "clock":
            change = args["clock"] if args else {}
            self.clock = change.get("mode", self.clock)
            self.message = change.get("message", self.message)
        elif cmd == "alert":
            self.alerts.append(args["alert"] if args else None)
        elif cmd == "weather":
            self.weather = args["weather"] if args else None
        return {"ok": True}


class Watcher:
    """Plays Home Assistant: listens to everything and sends commands."""

    def __init__(self) -> None:
        self.seen: dict[str, bytes] = {}
        self.changed = asyncio.Event()

    def on(self, topic: str, payload: bytes) -> None:
        self.seen[topic] = payload
        self.changed.set()

    async def wait_for(self, check: Any, timeout: float = 5.0) -> None:
        async def loop() -> None:
            while not check():
                self.changed.clear()
                await self.changed.wait()

        await asyncio.wait_for(loop(), timeout)

    def state(self, node: str) -> dict[str, Any]:
        raw = self.seen.get(f"emberos/{node}/state")
        return json.loads(raw) if raw else {}


async def _start(port: int, settings: HA.HaSettings, player: FakePlayer) -> tuple[HA.Bridge, asyncio.Task[None]]:
    current = {"s": settings}

    async def resolve(host: str, p: int) -> str:
        return await HA.resolve_local(host, p)

    bridge = HA.Bridge(
        load=lambda: current["s"],
        player=player,
        device_name=lambda: "emberos",
        config_url=lambda: "http://emberos.local",
        max_volume=80,
        resolve=resolve,
    )
    bridge._settings_box = current  # type: ignore[attr-defined]
    return bridge, asyncio.create_task(bridge.run())


@needs_broker
async def test_bridge_end_to_end(tmp_path: Path) -> None:
    async with broker(tmp_path) as port:
        settings = HA.parse_settings({"enabled": True, "host": "127.0.0.1", "port": port}, HA.HaSettings())
        node = settings.node_id
        watcher = Watcher()
        ha = M.MqttClient("127.0.0.1", port, "ha-test", on_message=watcher.on)
        await ha.connect()
        await ha.subscribe(["homeassistant/#", "emberos/#"])
        player = FakePlayer()
        bridge, task = await _start(port, settings, player)
        try:
            await watcher.wait_for(lambda: watcher.state(node).get("fire") == "ON")
            assert bridge.status()["connected"] and bridge.status()["error"] is None
            assert watcher.seen[f"emberos/{node}/availability"] == b"online"
            fire = json.loads(watcher.seen[f"homeassistant/switch/{node}/fire/config"])
            assert fire["command_topic"] == f"emberos/{node}/fire/set" and fire["device"]["identifiers"] == [node]
            assert fire["availability_topic"] == f"emberos/{node}/availability"
            scene = json.loads(watcher.seen[f"homeassistant/select/{node}/scene/config"])
            assert scene["options"] == ["Fireplace", "Rain"]
            volume = json.loads(watcher.seen[f"homeassistant/number/{node}/volume/config"])
            assert volume["max"] == 80
            assert f"homeassistant/switch/{node}/screen/config" in watcher.seen  # CEC works
            assert watcher.state(node) == {
                "status": "playing", "fire": "ON", "scene": "Fireplace", "volume": 60,
                "mute": "OFF", "clock": "off", "screen": "ON", "message": "",
            }  # fmt: skip

            # commands from Home Assistant
            commands = [("fire", "OFF"), ("scene", "Rain"), ("volume", "95"), ("mute", "ON"), ("clock", "always")]
            for key, value in commands:
                await ha.publish(f"emberos/{node}/{key}/set", value)
            await watcher.wait_for(lambda: watcher.state(node).get("clock") == "always")
            st = watcher.state(node)
            assert st["fire"] == "OFF" and st["scene"] == "Rain" and st["volume"] == 80 and st["mute"] == "ON"
            assert ("display", {"power": "standby"}) not in player.calls
            await ha.publish(f"emberos/{node}/screen/set", "OFF")
            await asyncio.sleep(0.3)
            assert ("display", {"power": "standby"}) in player.calls

            # personal message and weather
            text = json.loads(watcher.seen[f"homeassistant/text/{node}/message/config"])
            assert text["max"] == 80 and text["command_topic"] == f"emberos/{node}/message/set"
            await ha.publish(f"emberos/{node}/message/set", "שבת שלום")
            await watcher.wait_for(lambda: watcher.state(node).get("message") == "שבת שלום")
            await ha.publish(f"emberos/{node}/weather/set", '{"condition": "rainy", "temperature": 17.5, "unit": "°C"}')
            for _ in range(50):
                if player.weather:
                    break
                await asyncio.sleep(0.05)
            assert player.weather == {"condition": "rainy", "temperature": 17.5, "unit": "°C"}
            # Home Assistant can publish a template's dictionary in Python form (single quotes)
            await ha.publish(f"emberos/{node}/weather/set", "{'condition': 'sunny', 'temperature': 25, 'unit': '°C'}")
            for _ in range(50):
                if player.weather["condition"] == "sunny":
                    break
                await asyncio.sleep(0.05)
            assert player.weather == {"condition": "sunny", "temperature": 25, "unit": "°C"}
            await ha.publish(f"emberos/{node}/weather/set", "not json")
            await asyncio.sleep(0.3)
            assert player.weather["condition"] == "sunny"

            # Home Front Command alert levels, as a word or as JSON; not held back by the rate limit
            for _ in range(15):
                await ha.publish(f"emberos/{node}/mute/set", "OFF")
            await ha.publish(f"emberos/{node}/alert/set", "alert")
            await ha.publish(f"emberos/{node}/alert/set", '{"level": "end"}')
            for _ in range(60):
                if len(player.alerts) == 2:
                    break
                await asyncio.sleep(0.05)
            assert player.alerts == ["alert", {"level": "end"}]

            # anything else is ignored: unknown control, bad values, other topics, oversized payloads
            before = list(player.calls)
            for topic, value in [
                (f"emberos/{node}/restart/set", "ON"),
                (f"emberos/{node}/fire/set", "maybe"),
                (f"emberos/{node}/scene/set", "../../etc"),
                (f"emberos/{node}/volume/set", "nan"),
                (f"emberos/{node}/clock/set", "sometimes"),
                ("emberos/emberos_00000000/fire/set", "ON"),
                (f"emberos/{node}/fire/set", "ON" + " " * 300),
            ]:
                await ha.publish(topic, value)
            await asyncio.sleep(0.5)
            acted = [c for c in player.calls[len(before) :] if c[0] not in ("status", "scenes")]
            assert acted == []

            # a flood of commands is cut down by the rate limit
            for _ in range(40):
                await ha.publish(f"emberos/{node}/mute/set", "OFF")
            await asyncio.sleep(1.0)
            assert sum(1 for c in player.calls if c[0] == "mute") < 25

            # the scene list changes: the select gets new options
            player.scenes.append({"id": "beach", "name": "Rain"})  # same name: told apart by id
            bridge._scenes_at = 0  # look again now
            bridge.reconfigure()
            scene_topic = f"homeassistant/select/{node}/scene/config"
            await watcher.wait_for(lambda: "Rain (beach)" in json.loads(watcher.seen[scene_topic])["options"])

            # Home Assistant restarts: it gets the discovery again
            del watcher.seen[f"homeassistant/switch/{node}/fire/config"]
            await ha.publish("homeassistant/status", "online")
            await watcher.wait_for(lambda: f"homeassistant/switch/{node}/fire/config" in watcher.seen)

            # turned off: the device is removed from Home Assistant
            bridge._settings_box["s"] = HA.parse_settings({"enabled": False}, settings)  # type: ignore[attr-defined]
            bridge.reconfigure()
            await watcher.wait_for(lambda: watcher.seen.get(f"homeassistant/switch/{node}/fire/config") == b"")
            await watcher.wait_for(lambda: watcher.seen.get(f"emberos/{node}/availability") == b"offline")
            assert not bridge.status()["connected"]
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            await ha.close()


@needs_broker
async def test_bridge_password_and_last_will(tmp_path: Path) -> None:
    async with broker(tmp_path, password="broker-secret") as port:
        player = FakePlayer()
        login = {"enabled": True, "host": "127.0.0.1", "port": port, "username": "ember", "password": "nope"}
        wrong = HA.parse_settings(login, HA.HaSettings())
        bridge, task = await _start(port, wrong, player)
        try:
            for _ in range(100):
                if bridge.status()["error"]:
                    break
                await asyncio.sleep(0.05)
            assert bridge.status()["error"] in ("wrong user name or password", "not authorized")
            right = HA.parse_settings({"password": "broker-secret"}, wrong)
            bridge._settings_box["s"] = right  # type: ignore[attr-defined]
            bridge.reconfigure()
            for _ in range(100):
                if bridge.status()["connected"]:
                    break
                await asyncio.sleep(0.05)
            assert bridge.status()["connected"]
            watcher = Watcher()
            ha = M.MqttClient("127.0.0.1", port, "ha-test", username="ember", password="broker-secret",
                              on_message=watcher.on)  # fmt: skip
            await ha.connect()
            await ha.subscribe([f"emberos/{right.node_id}/availability"])
            await watcher.wait_for(lambda: watcher.seen.get(f"emberos/{right.node_id}/availability") == b"online")
            # the bridge dies without saying goodbye: the broker publishes the last will
            assert bridge._client is not None
            writer = bridge._client._writer
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            assert writer is not None
            await watcher.wait_for(lambda: watcher.seen.get(f"emberos/{right.node_id}/availability") == b"offline")
            await ha.close()
        finally:
            task.cancel()


def test_parse_object() -> None:
    from emberos.web.homeassistant import parse_object

    assert parse_object('{"a": 1}') == {"a": 1}
    assert parse_object("{'a': 'b', 'n': None, 't': 1.5}") == {"a": "b", "n": None, "t": 1.5}
    for bad in ("[1]", "not json", "{'a': __import__('os')}", "{'a': (1).real}", "1"):
        assert parse_object(bad) is None
