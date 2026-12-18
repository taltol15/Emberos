"""Async client for the player's control socket (JSON lines, one request per connection)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

MAX_REPLY = 1024 * 1024


class PlayerUnavailable(Exception):
    """The player service is not running or did not answer."""


class PlayerCommandError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class PlayerClient:
    def __init__(self, socket_path: Path, timeout: float = 15.0) -> None:
        self.socket_path = socket_path
        self.timeout = timeout

    async def call(self, cmd: str, args: dict[str, Any] | None = None) -> Any:
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_unix_connection(str(self.socket_path), limit=MAX_REPLY), timeout=self.timeout
            )
        except (OSError, TimeoutError) as exc:
            raise PlayerUnavailable(str(exc)) from exc
        try:
            writer.write((json.dumps({"cmd": cmd, "args": args or {}}) + "\n").encode())
            await writer.drain()
            line = await asyncio.wait_for(reader.readline(), timeout=self.timeout)
        except (OSError, TimeoutError, ValueError) as exc:
            raise PlayerUnavailable(str(exc) or "no reply") from exc
        finally:
            writer.close()
        if not line:
            raise PlayerUnavailable("connection closed")
        try:
            reply = json.loads(line)
        except ValueError as exc:
            raise PlayerUnavailable("invalid reply") from exc
        if not isinstance(reply, dict):
            raise PlayerUnavailable("invalid reply")
        if not reply.get("ok"):
            err = reply.get("error") or {}
            raise PlayerCommandError(str(err.get("code", "error")), str(err.get("message", "")))
        return reply.get("result")
