"""Control socket: permissions, malformed input, size limits, argument validation."""

from __future__ import annotations

import asyncio
import json
import stat
from pathlib import Path

from emberos.control import MAX_REQUEST_BYTES, ControlServer
from tests.unit.test_supervisor import Harness


async def _roundtrip(path: Path, payload: bytes) -> dict:
    reader, writer = await asyncio.open_unix_connection(str(path))
    writer.write(payload)
    await writer.drain()
    line = await asyncio.wait_for(reader.readline(), 5)
    writer.close()
    return json.loads(line)


async def test_socket_permissions_and_commands(tmp_path: Path) -> None:
    h = Harness(tmp_path)
    await h.boot()
    sock = tmp_path / "run" / "control.sock"
    server = ControlServer(h.sup, sock)
    await server.start()
    try:
        assert stat.S_IMODE(sock.stat().st_mode) == 0o660
        r = await _roundtrip(sock, b'{"cmd":"status"}\n')
        assert r["ok"] and r["result"]["state"] == "playing"
        r = await _roundtrip(sock, b'{"cmd":"volume","args":{"volume":20}}\n')
        assert r == {"ok": True, "result": 20}
        r = await _roundtrip(sock, b'{"cmd":"scenes"}\n')
        assert {s["id"] for s in r["result"]["scenes"]} == {"emberos-fallback", "synthetic-fireplace", "rain"}
    finally:
        await server.close()
    assert not sock.exists()


async def test_rejects_malformed_and_unknown(tmp_path: Path) -> None:
    h = Harness(tmp_path)
    await h.boot()
    server = ControlServer(h.sup, tmp_path / "c.sock")
    cases = {
        b"not json": "bad_request",
        b"[1,2]": "bad_request",
        b'{"cmd":"reboot"}': "unknown_command",
        b'{"cmd":"__init__"}': "unknown_command",
        b'{"cmd":"status","args":[]}': "bad_request",
        b'{"cmd":"scene","args":{"id":"../../etc/passwd"}}': "not_found",
        b'{"cmd":"scene","args":{"id":"x; rm -rf /"}}': "not_found",
        b'{"cmd":"volume","args":{"volume":"$(reboot)"}}': "invalid_argument",
        b'{"cmd":"fit","args":{"fit":"--script=/tmp/x"}}': "invalid_argument",
        b"\xff\xfe": "bad_request",
    }
    for payload, code in cases.items():
        r = await server.dispatch(payload)
        assert r["ok"] is False and r["error"]["code"] == code, payload


async def test_oversized_request_rejected(tmp_path: Path) -> None:
    h = Harness(tmp_path)
    await h.boot()
    sock = tmp_path / "c.sock"
    server = ControlServer(h.sup, sock)
    await server.start()
    try:
        big = b'{"cmd":"status","pad":"' + b"a" * (MAX_REQUEST_BYTES * 2) + b'"}\n'
        r = await _roundtrip(sock, big)
        assert r["error"]["code"] == "too_large"
    finally:
        await server.close()
