"""Local control socket (JSON lines over a Unix domain socket).

Protocol: one JSON object per line, ``{"cmd": "<name>", "args": {...}}``.
Reply: ``{"ok": true, "result": ...}`` or
``{"ok": false, "error": {"code": "...", "message": "..."}}``.

Access control is filesystem based: the socket lives in ``/run/emberos``
(mode 0750) and is created with mode 0660, owner ``emberos``. Only root and
members of the ``emberos`` group can connect. The Phase 2 web API runs as a
separate service and uses this same socket, so the web stack can fail
without affecting playback.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import socket
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from .supervisor import CommandError, Supervisor

log = logging.getLogger(__name__)

MAX_REQUEST_BYTES = 16 * 1024
MAX_CLIENTS = 16
CLIENT_IDLE_TIMEOUT = 30.0


class ControlServer:
    def __init__(self, supervisor: Supervisor, path: Path) -> None:
        self.sup = supervisor
        self.path = path
        self._server: asyncio.AbstractServer | None = None
        self._clients = 0
        handlers: dict[str, Callable[[dict[str, Any]], Awaitable[Any]]] = {
            "status": self._status,
            "scenes": self._scenes,
            "play": self._noargs(self.sup.cmd_play),
            "pause": self._noargs(self.sup.cmd_pause),
            "stop": self._noargs(self.sup.cmd_stop),
            "restart-player": self._noargs(self.sup.cmd_restart),
            "volume": lambda a: self.sup.cmd_volume(a.get("volume")),
            "mute": lambda a: self.sup.cmd_mute(a.get("muted")),
            "fit": lambda a: self.sup.cmd_fit(a.get("fit")),
            "scene": lambda a: self.sup.cmd_scene(a.get("id")),
            "overlay": lambda a: self.sup.cmd_overlay(a.get("text")),
            "clock": lambda a: self.sup.cmd_clock(a.get("clock")),
            "weather": lambda a: self.sup.cmd_weather(a.get("weather")),
            "alert": lambda a: self.sup.cmd_alert(a.get("alert"), test=a.get("test") is True),
            "alerts": lambda a: self.sup.cmd_alerts(a.get("alerts")),
            "display": lambda a: self.sup.cmd_display(a.get("power")),
            "system": lambda a: self.sup.cmd_system(),
        }
        self.handlers = handlers

    @staticmethod
    def _noargs(fn: Callable[[], Awaitable[None]]) -> Callable[[dict[str, Any]], Awaitable[None]]:
        async def call(_args: dict[str, Any]) -> None:
            await fn()

        return call

    async def _status(self, _args: dict[str, Any]) -> Any:
        return self.sup.status()

    async def _scenes(self, _args: dict[str, Any]) -> Any:
        return self.sup.cmd_scenes()

    async def start(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(FileNotFoundError):
            self.path.unlink()
        old_umask = os.umask(0o117)
        try:
            self._server = await asyncio.start_unix_server(self._handle, path=str(self.path), limit=MAX_REQUEST_BYTES)
        finally:
            os.umask(old_umask)
        os.chmod(self.path, 0o660)
        log.info("control socket listening on %s", self.path)

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
        with contextlib.suppress(FileNotFoundError):
            self.path.unlink()

    async def dispatch(self, line: bytes) -> dict[str, Any]:
        try:
            req = json.loads(line)
        except (UnicodeDecodeError, json.JSONDecodeError):
            return _error("bad_request", "request is not valid JSON")
        if not isinstance(req, dict):
            return _error("bad_request", "request must be an object")
        cmd = req.get("cmd")
        args = req.get("args", {})
        if not isinstance(cmd, str) or cmd not in self.handlers:
            return _error("unknown_command", "unknown command")
        if not isinstance(args, dict):
            return _error("bad_request", "args must be an object")
        try:
            result = await self.handlers[cmd](args)
        except CommandError as exc:
            return _error(exc.code, str(exc))
        except Exception:
            log.exception("control command %s failed", cmd)
            return _error("internal_error", "command failed")
        return {"ok": True, "result": result}

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if self._clients >= MAX_CLIENTS:
            writer.close()
            return
        self._clients += 1
        try:
            while True:
                try:
                    line = await asyncio.wait_for(reader.readline(), timeout=CLIENT_IDLE_TIMEOUT)
                except (ValueError, asyncio.LimitOverrunError):
                    writer.write(_line(_error("too_large", "request too large")))
                    await writer.drain()
                    break
                except TimeoutError:
                    break
                if not line:
                    break
                writer.write(_line(await self.dispatch(line)))
                await writer.drain()
        except (ConnectionError, OSError):
            pass
        finally:
            self._clients -= 1
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()


def _error(code: str, message: str) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "message": message}}


def _line(obj: dict[str, Any]) -> bytes:
    return (json.dumps(obj) + "\n").encode()


def request(path: Path, cmd: str, args: dict[str, Any] | None = None, timeout: float = 10.0) -> dict[str, Any]:
    """Blocking client used by emberctl and diagnostics."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        sock.connect(str(path))
        sock.sendall(_line({"cmd": cmd, "args": args or {}}))
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = sock.recv(65536)
            if not chunk:
                break
            buf += chunk
    reply = json.loads(buf)
    if not isinstance(reply, dict):
        raise ValueError("invalid reply")
    return reply
