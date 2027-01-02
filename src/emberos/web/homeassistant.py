"""Home Assistant bridge over MQTT (off by default; the owner turns it on and names the broker).

Home Assistant finds the device by itself through MQTT discovery and shows it as one
device with these controls: fire on/off, scene, volume, mute, on-screen clock, TV screen
(when HDMI-CEC works) and a status sensor. Remote control from outside the home is
whatever the owner's Home Assistant already offers; EmberOS opens nothing to the internet.

Topics (``<node>`` is a random id kept in the settings, e.g. ``emberos_1a2b3c4d``)::

    emberos/<node>/availability         online / offline (retained, last will)
    emberos/<node>/state                JSON with every value (retained)
    emberos/<node>/<control>/set        commands from Home Assistant
    emberos/<node>/weather/set          weather for the screen: {"condition", "temperature", "unit"}
    emberos/<node>/alert/set            Home Front Command alert level: ok, pre_alert, alert, end
    <prefix>/<component>/<node>/<control>/config   discovery (retained)

Security: the broker must be on the local network (checked here, and the web service's
systemd unit only allows private addresses). Commands map to a fixed set of player
actions with validated values, never to anything else, and are rate limited. The broker
password is stored in the web service's database and is never sent back to the page.
"""

from __future__ import annotations

import ast
import asyncio
import contextlib
import ipaddress
import json
import logging
import re
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, replace
from typing import Any

from .. import __version__
from ..clock import MESSAGE_MAX
from ..clock import MODES as CLOCK_MODES
from .mqtt import MqttClient, MqttError, Will

log = logging.getLogger(__name__)

SETTING_KEY = "homeassistant"
POLL = 5.0  # seconds between player status checks while connected
SCENES_EVERY = 30.0
MAX_PAYLOAD = 256
_HOST_RE = re.compile(
    r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,62}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,62}[A-Za-z0-9])?)*\.?$"
)
_PREFIX_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}(/[A-Za-z0-9_-]{1,32}){0,2}$")
_NODE_RE = re.compile(r"^emberos_[0-9a-f]{8}$")


class SettingsError(ValueError):
    pass


def parse_object(text: str) -> dict[str, Any] | None:
    """A JSON object, or the Python-style form Home Assistant can send.

    A template such as ``{{ {...} | to_json }}`` in an automation is turned back into a
    dictionary by Home Assistant and published as ``{'condition': 'sunny', ...}`` (single
    quotes), which is not JSON. Only plain literals are accepted (``ast.literal_eval``).
    """
    try:
        value = json.loads(text)
    except ValueError:
        try:
            value = ast.literal_eval(text)
        except (ValueError, SyntaxError, MemoryError, RecursionError):
            return None
    return value if isinstance(value, dict) else None


@dataclass(frozen=True)
class HaSettings:
    enabled: bool = False
    host: str = ""
    port: int = 1883
    username: str = ""
    password: str = ""
    discovery_prefix: str = "homeassistant"
    node_id: str = ""

    def public(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("password")
        d["password_set"] = bool(self.password)
        return d


def _text(raw: dict[str, Any], key: str, current: str, max_len: int) -> str:
    v = raw.get(key, current)
    if not isinstance(v, str) or len(v) > max_len or any(ord(c) < 32 or ord(c) == 127 for c in v):
        raise SettingsError(f"{key}: up to {max_len} characters, no control characters")
    return v


def load_settings(raw: Any) -> HaSettings:
    """Stored settings; anything invalid falls back to the defaults (off)."""
    try:
        s = parse_settings(raw, HaSettings()) if isinstance(raw, dict) else HaSettings()
    except SettingsError:
        s = HaSettings()
    node = raw.get("node_id") if isinstance(raw, dict) else None
    if isinstance(node, str) and _NODE_RE.match(node):
        s = replace(s, node_id=node)
    return s


def parse_settings(raw: Any, current: HaSettings) -> HaSettings:
    """Validate a change from the page; a missing password keeps the stored one."""
    if not isinstance(raw, dict):
        raise SettingsError("settings must be an object")
    unknown = set(raw) - {"enabled", "host", "port", "username", "password", "discovery_prefix", "node_id"}
    if unknown:
        raise SettingsError(f"unknown setting: {sorted(unknown)[0]}")
    enabled = raw.get("enabled", current.enabled)
    if not isinstance(enabled, bool):
        raise SettingsError("enabled must be true or false")
    host = _text(raw, "host", current.host, 253).strip()
    if host and not _HOST_RE.match(host):
        try:
            ipaddress.ip_address(host)
        except ValueError:
            raise SettingsError("host: a name or an IP address, without http:// or a port") from None
    port = raw.get("port", current.port)
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise SettingsError("port must be 1-65535")
    username = _text(raw, "username", current.username, 128)
    password = _text(raw, "password", current.password, 256)
    prefix = _text(raw, "discovery_prefix", current.discovery_prefix, 100) or "homeassistant"
    if not _PREFIX_RE.match(prefix):
        raise SettingsError("discovery prefix: letters, digits, - and _ (default: homeassistant)")
    if enabled and not host:
        raise SettingsError("host is required")
    node = current.node_id or f"emberos_{secrets.token_hex(4)}"
    return HaSettings(enabled, host, port, username, password, prefix, node)


def stored(settings: HaSettings) -> dict[str, Any]:
    return asdict(settings)


async def resolve_local(host: str, port: int) -> str:
    """Resolve ``host`` and return an address on the local network, or raise MqttError."""
    loop = asyncio.get_running_loop()
    try:
        infos = await asyncio.wait_for(loop.getaddrinfo(host, port, type=1), 10)  # SOCK_STREAM
    except (OSError, TimeoutError) as exc:
        raise MqttError(f"cannot find {host} on the network") from exc
    for info in infos:
        addr = ipaddress.ip_address(info[4][0])
        if not addr.is_global and not addr.is_multicast and not addr.is_unspecified:
            return str(addr)
    raise MqttError(f"{host} is not on the local network; EmberOS only connects to a local broker")


# ---------------------------------------------------------------------------- bridge


def on_off(v: bool) -> str:
    return "ON" if v else "OFF"


class Bridge:
    def __init__(
        self,
        load: Callable[[], HaSettings],
        player: Callable[[str, dict[str, Any] | None], Awaitable[Any]],
        device_name: Callable[[], str],
        config_url: Callable[[], str],
        max_volume: int = 100,
        client_factory: Callable[..., MqttClient] = MqttClient,
        resolve: Callable[[str, int], Awaitable[str]] = resolve_local,
    ) -> None:
        self.load, self.player = load, player
        self.device_name, self.config_url = device_name, config_url
        self.max_volume = max_volume
        self.client_factory, self.resolve = client_factory, resolve
        self.connected = False
        self.error: str | None = None
        self.since: float | None = None
        self._wake = asyncio.Event()
        self._commands: asyncio.Queue[tuple[str, str]] = asyncio.Queue(maxsize=32)
        self._client: MqttClient | None = None
        self._published: list[str] = []  # discovery topics sent, to remove them when turned off
        self._last_state: str | None = None
        self._scenes: list[dict[str, Any]] = []
        self._scenes_at = 0.0
        self._screen = False
        self._tokens, self._tokens_at = 10.0, time.monotonic()
        self._rediscover = False

    def status(self) -> dict[str, Any]:
        return {"connected": self.connected, "error": self.error, "since": self.since}

    def reconfigure(self) -> None:
        self._wake.set()

    # -- topics ---------------------------------------------------------------

    @staticmethod
    def where(s: HaSettings) -> tuple[str, int, str]:
        return s.host, s.port, s.discovery_prefix

    @staticmethod
    def base(s: HaSettings) -> str:
        return f"emberos/{s.node_id}"

    def scene_options(self) -> tuple[list[str], dict[str, str]]:
        """Option labels for the scene list (names; the id is added where names repeat)."""
        names = [str(sc.get("name") or sc["id"]) for sc in self._scenes]
        labels, to_id = [], {}
        for sc, name in zip(self._scenes, names, strict=True):
            label = name if names.count(name) == 1 else f"{name} ({sc['id']})"
            labels.append(label[:255])
            to_id[label[:255]] = str(sc["id"])
        return labels, to_id

    def discovery(self, s: HaSettings) -> dict[str, dict[str, Any]]:
        base = self.base(s)
        device = {
            "identifiers": [s.node_id],
            "name": self.device_name(),
            "model": "EmberOS",
            "sw_version": __version__,
            "configuration_url": self.config_url(),
        }
        common = {
            "availability_topic": f"{base}/availability",
            "state_topic": f"{base}/state",
            "device": device,
        }

        def entity(component: str, key: str, name: str, **extra: Any) -> tuple[str, dict[str, Any]]:
            cfg = {"name": name, "unique_id": f"{s.node_id}_{key}", "object_id": f"{s.node_id}_{key}"}
            cfg |= common | extra
            return f"{s.discovery_prefix}/{component}/{s.node_id}/{key}/config", cfg

        def control(key: str) -> dict[str, str]:
            return {"command_topic": f"{base}/{key}/set", "value_template": f"{{{{ value_json.{key} }}}}"}

        labels, _ = self.scene_options()
        items = [
            entity("switch", "fire", "Fire", icon="mdi:fireplace", **control("fire")),
            entity("select", "scene", "Scene", icon="mdi:filmstrip", options=labels or ["-"], **control("scene")),
            entity(
                "number",
                "volume",
                "Volume",
                icon="mdi:volume-high",
                min=0,
                max=self.max_volume,
                step=1,
                mode="slider",
                **control("volume"),
            ),
            entity("switch", "mute", "Mute", icon="mdi:volume-off", **control("mute")),
            entity("select", "clock", "Clock", icon="mdi:clock-outline", options=list(CLOCK_MODES), **control("clock")),
            entity(
                "text",
                "message",
                "Message",
                icon="mdi:message-text-outline",
                max=MESSAGE_MAX,
                mode="text",
                **control("message"),
            ),
            entity(
                "sensor", "status", "Status", icon="mdi:information-outline", value_template="{{ value_json.status }}"
            ),
        ]
        if self._screen:
            items.append(entity("switch", "screen", "TV screen", icon="mdi:television", **control("screen")))
        return dict(items)

    def state_from(self, st: dict[str, Any]) -> dict[str, Any]:
        user = st.get("user") or {}
        clock = st.get("clock") or {}
        labels, to_id = self.scene_options()
        scene_id = (st.get("scene") or {}).get("id") or st.get("desired_scene") or user.get("active_scene")
        scene = next((label for label, sid in to_id.items() if sid == scene_id), None)
        power = ((st.get("display") or {}).get("last_power_request") or {}).get("power")
        return {
            "status": st.get("state"),
            "fire": on_off(not user.get("stopped", False)),
            "scene": scene or (labels[0] if labels else "-"),
            "volume": user.get("volume"),
            "mute": on_off(bool(user.get("muted"))),
            "clock": clock.get("mode", "off"),
            "message": clock.get("message", ""),
            "screen": on_off(power != "standby"),
        }

    # -- commands -------------------------------------------------------------

    def _on_message(self, topic: str, payload: bytes) -> None:
        if len(payload) > MAX_PAYLOAD:
            return
        try:
            text = payload.decode().strip()
        except UnicodeDecodeError:
            return
        with contextlib.suppress(asyncio.QueueFull):  # a flood is dropped, not queued
            self._commands.put_nowait((topic, text))

    def _allow(self) -> bool:
        now = time.monotonic()
        self._tokens = min(10.0, self._tokens + (now - self._tokens_at) * 2.0)  # 2 per second, bursts of 10
        self._tokens_at = now
        if self._tokens < 1:
            return False
        self._tokens -= 1
        return True

    async def handle(self, s: HaSettings, topic: str, text: str) -> bool:
        """Apply one message; returns True when the state should be sent again."""
        if topic == f"{s.discovery_prefix}/status":
            if text == "online":  # Home Assistant restarted: it needs the discovery again
                self._rediscover = True
            return text == "online"
        base = self.base(s)
        if not topic.startswith(base + "/") or not topic.endswith("/set"):
            return False
        key = topic[len(base) + 1 : -4]
        if key != "alert" and not self._allow():  # an alert is never dropped by the rate limit
            log.warning("too many commands from Home Assistant; ignoring %s", key)
            return False
        if key == "fire" and text in ("ON", "OFF"):
            await self.player("play" if text == "ON" else "stop", None)
        elif key == "mute" and text in ("ON", "OFF"):
            await self.player("mute", {"muted": text == "ON"})
        elif key == "volume":
            try:
                level = round(float(text))
            except (ValueError, OverflowError):
                return False
            await self.player("volume", {"volume": max(0, min(level, self.max_volume))})
        elif key == "scene":
            _, to_id = self.scene_options()
            if text not in to_id:
                return False
            await self.player("scene", {"id": to_id[text]})
        elif key == "clock" and text in CLOCK_MODES:
            await self.player("clock", {"clock": {"mode": text}})
        elif key == "message":
            await self.player("clock", {"clock": {"message": text[:MESSAGE_MAX]}})
        elif key == "alert":
            alert: Any = text
            if text.startswith("{"):
                alert = parse_object(text)
                if alert is None:
                    log.warning("alert from Home Assistant is not valid JSON: %.80r", text)
                    return False
            log.info("alert from Home Assistant: %.80s", text)
            await self.player("alert", {"alert": alert})
        elif key == "weather":
            weather = None
            if text not in ("", "null", "none"):
                weather = parse_object(text)
                if weather is None:
                    log.warning("weather from Home Assistant is not valid JSON: %.120r", text)
                    return False
            log.info("weather from Home Assistant: %.120s", text)
            await self.player("weather", {"weather": weather})
        elif key == "screen" and text in ("ON", "OFF") and self._screen:
            await self.player("display", {"power": "on" if text == "ON" else "standby"})
        else:
            return False
        return True

    # -- connection -----------------------------------------------------------

    async def _send_discovery(self, client: MqttClient, s: HaSettings) -> None:
        topics = self.discovery(s)
        for topic, cfg in topics.items():
            await client.publish(topic, json.dumps(cfg, ensure_ascii=False), retain=True)
        for gone in set(self._published) - set(topics):  # e.g. the TV screen control went away
            await client.publish(gone, b"", retain=True)
        self._published = list(topics)

    async def _refresh(self, client: MqttClient, s: HaSettings, force: bool = False) -> None:
        now = time.monotonic()
        rediscover = self._rediscover
        if force or now - self._scenes_at > SCENES_EVERY:
            result = await self.player("scenes", None)
            scenes = result.get("scenes", []) if isinstance(result, dict) else []
            scenes = sorted((sc for sc in scenes if isinstance(sc, dict) and sc.get("id")), key=lambda x: str(x["id"]))
            if scenes != self._scenes:
                self._scenes, rediscover = scenes, True
            self._scenes_at = now
        st = await self.player("status", None)
        if not isinstance(st, dict):
            return
        screen = bool(((st.get("display") or {}).get("power_control") or {}).get("available"))
        if screen != self._screen:
            self._screen, rediscover = screen, True
        if rediscover or force:
            self._rediscover = False
            await self._send_discovery(client, s)
            await client.publish(f"{self.base(s)}/availability", "online", retain=True)
        state = json.dumps(self.state_from(st), ensure_ascii=False, sort_keys=True)
        if state != self._last_state or rediscover or force:
            await client.publish(f"{self.base(s)}/state", state, retain=True)
            self._last_state = state

    async def _safe_refresh(self, client: MqttClient, s: HaSettings, force: bool = False) -> None:
        try:
            await self._refresh(client, s, force)
        except MqttError:
            raise
        except Exception as exc:  # the player is restarting: keep the connection, try again soon
            log.debug("player status unavailable: %s", exc)

    async def _session(self, s: HaSettings) -> None:
        address = await self.resolve(s.host, s.port)
        base = self.base(s)
        client = self.client_factory(
            address,
            s.port,
            s.node_id,
            username=s.username or None,
            password=s.password or None,
            will=Will(f"{base}/availability", b"offline"),
            on_message=self._on_message,
        )
        await client.connect()
        self._client = client
        try:
            await client.subscribe([f"{base}/+/set", f"{s.discovery_prefix}/status"])
            self.connected, self.error, self.since = True, None, time.time()
            log.info("connected to the MQTT broker at %s:%s", s.host, s.port)
            self._last_state = None
            await self._safe_refresh(client, s, force=True)
            closed = asyncio.ensure_future(client.wait_closed())
            try:
                while True:
                    get = asyncio.ensure_future(self._commands.get())
                    wake = asyncio.ensure_future(self._wake.wait())
                    done, _ = await asyncio.wait({get, closed, wake}, timeout=POLL, return_when=asyncio.FIRST_COMPLETED)
                    for f in (get, wake):
                        if f not in done:
                            f.cancel()
                    if closed in done:
                        closed.result()  # raises MqttError with the reason
                    if wake in done:
                        self._wake.clear()
                        if self.load() != s:
                            return  # settings changed: reconnect (or stop) with the new ones
                    if get in done:
                        topic, text = get.result()
                        try:
                            await self.handle(s, topic, text)
                        except Exception as exc:  # a refused command must not drop the connection
                            log.warning("command from Home Assistant failed: %s", exc)
                    await self._safe_refresh(client, s)
            finally:
                closed.cancel()
        finally:
            self.connected = False
            self._client = None
            await client.close(clean=False)

    async def _remove(self, s: HaSettings) -> None:
        """Turned off: take the device out of Home Assistant (best effort)."""
        if not self._published or not s.host:
            return
        try:
            address = await self.resolve(s.host, s.port)
            client = self.client_factory(
                address, s.port, s.node_id, username=s.username or None, password=s.password or None
            )
            await client.connect()
            for topic in self._published:
                await client.publish(topic, b"", retain=True)
            await client.publish(f"{self.base(s)}/availability", "offline", retain=True)
            await client.close(clean=True)
            self._published = []
        except MqttError as exc:
            log.info("could not remove the device from Home Assistant: %s", exc)

    async def run(self) -> None:
        backoff = 5.0
        previous: HaSettings | None = None
        while True:
            s = self.load()
            moved = previous is not None and (
                not s.enabled
                or (s.host, s.port, s.discovery_prefix) != (previous.host, previous.port, previous.discovery_prefix)
            )
            if previous is not None and previous.enabled and moved:
                await self._remove(previous)
            previous = s
            if not s.enabled:
                self.connected, self.error, self.since = False, None, None
                await self._wake.wait()
                self._wake.clear()
                continue
            try:
                await self._session(s)
                backoff = 5.0
                continue  # settings changed
            except asyncio.CancelledError:
                raise
            except MqttError as exc:
                self.error = str(exc)
            except Exception as exc:  # e.g. the player is restarting
                self.error = f"{exc.__class__.__name__}: {exc}"[:200]
            log.warning("Home Assistant connection: %s (retrying in %.0f s)", self.error, backoff)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), backoff)
            self._wake.clear()
            backoff = min(backoff * 2, 300.0)
