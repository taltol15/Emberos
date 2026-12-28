"""A small MQTT 3.1.1 client on asyncio, for the Home Assistant bridge (ADR-0012).

Only what the bridge needs: connect with a user name and password and a last-will
message, publish at QoS 0 (optionally retained), subscribe at QoS 0, keep-alive pings.
Packets from the broker are size-limited and parsed defensively; anything unexpected
closes the connection, and the caller reconnects.
"""

from __future__ import annotations

import asyncio
import contextlib
import struct
from collections.abc import Callable
from dataclasses import dataclass

MAX_PACKET = 256 * 1024  # largest packet accepted from the broker

CONNECT, CONNACK, PUBLISH, PUBACK, PUBREC, PUBREL, PUBCOMP = 1, 2, 3, 4, 5, 6, 7
SUBSCRIBE, SUBACK, PINGREQ, PINGRESP, DISCONNECT = 8, 9, 12, 13, 14

CONNACK_ERRORS = {
    1: "the broker does not support MQTT 3.1.1",
    2: "the broker refused the client id",
    3: "the MQTT service is unavailable",
    4: "wrong user name or password",
    5: "not authorized",
}


class MqttError(Exception):
    pass


@dataclass(frozen=True)
class Will:
    topic: str
    payload: bytes
    retain: bool = True


def encode_length(n: int) -> bytes:
    if not 0 <= n <= 268_435_455:
        raise MqttError("packet too large")
    out = bytearray()
    while True:
        byte, n = n % 128, n // 128
        out.append(byte | (0x80 if n else 0))
        if not n:
            return bytes(out)


def encode_str(s: str | bytes) -> bytes:
    b = s.encode() if isinstance(s, str) else s
    if len(b) > 65535:
        raise MqttError("string too long")
    return struct.pack("!H", len(b)) + b


def packet(kind: int, flags: int, body: bytes) -> bytes:
    return bytes([(kind << 4) | flags]) + encode_length(len(body)) + body


def connect_packet(
    client_id: str, username: str | None, password: str | None, will: Will | None, keepalive: int
) -> bytes:
    flags = 0x02  # clean session
    payload = encode_str(client_id)
    if will is not None:
        flags |= 0x04 | (0x20 if will.retain else 0)  # will flag, QoS 0, retain
        payload += encode_str(will.topic) + encode_str(will.payload)
    if username:
        flags |= 0x80
        payload += encode_str(username)
        if password:
            flags |= 0x40
            payload += encode_str(password)
    header = encode_str("MQTT") + bytes([4, flags]) + struct.pack("!H", keepalive)
    return packet(CONNECT, 0, header + payload)


def publish_packet(topic: str, payload: bytes, retain: bool) -> bytes:
    return packet(PUBLISH, 0x01 if retain else 0, encode_str(topic) + payload)


def subscribe_packet(packet_id: int, topics: list[str]) -> bytes:
    body = struct.pack("!H", packet_id) + b"".join(encode_str(t) + b"\x00" for t in topics)
    return packet(SUBSCRIBE, 0x02, body)


async def read_packet(reader: asyncio.StreamReader) -> tuple[int, int, bytes]:
    first = await reader.readexactly(1)
    length, shift = 0, 0
    for _ in range(4):
        b = (await reader.readexactly(1))[0]
        length |= (b & 0x7F) << shift
        if not b & 0x80:
            break
        shift += 7
    else:
        raise MqttError("malformed packet length")
    if length > MAX_PACKET:
        raise MqttError("packet from the broker is too large")
    body = await reader.readexactly(length) if length else b""
    return first[0] >> 4, first[0] & 0x0F, body


def parse_publish(flags: int, body: bytes) -> tuple[str, bytes, int, int | None]:
    """Return topic, payload, QoS and packet id (QoS 1 and 2 only)."""
    if len(body) < 2:
        raise MqttError("malformed PUBLISH")
    (n,) = struct.unpack("!H", body[:2])
    if len(body) < 2 + n:
        raise MqttError("malformed PUBLISH")
    try:
        topic = body[2 : 2 + n].decode()
    except UnicodeDecodeError:
        raise MqttError("malformed topic") from None
    qos = (flags >> 1) & 0x03
    rest = body[2 + n :]
    if qos == 3:
        raise MqttError("malformed PUBLISH")
    packet_id = None
    if qos:
        if len(rest) < 2:
            raise MqttError("malformed PUBLISH")
        (packet_id,) = struct.unpack("!H", rest[:2])
        rest = rest[2:]
    return topic, rest, qos, packet_id


class MqttClient:
    def __init__(
        self,
        host: str,
        port: int,
        client_id: str,
        *,
        username: str | None = None,
        password: str | None = None,
        will: Will | None = None,
        keepalive: int = 60,
        on_message: Callable[[str, bytes], None] | None = None,
        timeout: float = 10.0,
    ) -> None:
        self.host, self.port, self.client_id = host, port, client_id
        self.username, self.password, self.will = username, password, will
        self.keepalive, self.timeout = keepalive, timeout
        self.on_message = on_message or (lambda _t, _p: None)
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._write_lock = asyncio.Lock()
        self._next_id = 0
        self._acks: dict[int, asyncio.Future[bytes]] = {}
        self._loop_task: asyncio.Task[None] | None = None
        self._closed = asyncio.Event()
        self.error: str | None = None

    async def connect(self) -> None:
        try:
            reader, self._writer = await asyncio.wait_for(asyncio.open_connection(self.host, self.port), self.timeout)
        except (OSError, TimeoutError) as exc:
            raise MqttError(f"cannot reach {self.host}:{self.port} ({exc.__class__.__name__})") from exc
        self._reader = reader
        await self._send(connect_packet(self.client_id, self.username, self.password, self.will, self.keepalive))
        try:
            kind, _flags, body = await asyncio.wait_for(read_packet(reader), self.timeout)
        except (OSError, TimeoutError, asyncio.IncompleteReadError) as exc:
            await self.close()
            raise MqttError("no answer from the MQTT broker (is it an MQTT port?)") from exc
        if kind != CONNACK or len(body) != 2:
            await self.close()
            raise MqttError("unexpected answer from the MQTT broker")
        if body[1] != 0:
            await self.close()
            raise MqttError(CONNACK_ERRORS.get(body[1], f"connection refused (code {body[1]})"))
        self._closed.clear()
        self._loop_task = asyncio.create_task(self._loop(), name="mqtt-read")

    async def _send(self, data: bytes) -> None:
        if self._writer is None:
            raise MqttError("not connected")
        async with self._write_lock:
            try:
                self._writer.write(data)
                await asyncio.wait_for(self._writer.drain(), self.timeout)
            except (OSError, TimeoutError) as exc:
                raise MqttError("connection lost") from exc

    async def publish(self, topic: str, payload: bytes | str, retain: bool = False) -> None:
        data = payload.encode() if isinstance(payload, str) else payload
        await self._send(publish_packet(topic, data, retain))

    async def subscribe(self, topics: list[str]) -> None:
        self._next_id = self._next_id % 65535 + 1
        pid = self._next_id
        fut: asyncio.Future[bytes] = asyncio.get_running_loop().create_future()
        self._acks[pid] = fut
        try:
            await self._send(subscribe_packet(pid, topics))
            codes = await asyncio.wait_for(fut, self.timeout)
        except TimeoutError:
            raise MqttError("the broker did not confirm the subscription") from None
        finally:
            self._acks.pop(pid, None)
        if any(c == 0x80 for c in codes):
            raise MqttError("the broker refused a subscription (check its access rules)")

    async def wait_closed(self) -> None:
        """Wait until the connection ends; raises MqttError with the reason."""
        await self._closed.wait()
        raise MqttError(self.error or "connection closed")

    async def _loop(self) -> None:
        assert self._reader is not None
        last_rx = asyncio.get_running_loop().time()
        ping = asyncio.create_task(self._pinger(lambda: last_rx))
        try:
            while True:
                kind, flags, body = await read_packet(self._reader)
                last_rx = asyncio.get_running_loop().time()
                if kind == PUBLISH:
                    topic, payload, qos, pid = parse_publish(flags, body)
                    if qos == 1 and pid is not None:
                        await self._send(packet(PUBACK, 0, struct.pack("!H", pid)))
                    elif qos == 2 and pid is not None:
                        await self._send(packet(PUBREC, 0, struct.pack("!H", pid)))
                    self.on_message(topic, payload)
                elif kind == PUBREL and len(body) == 2:
                    await self._send(packet(PUBCOMP, 0, body))
                elif kind == SUBACK and len(body) >= 3:
                    (pid,) = struct.unpack("!H", body[:2])
                    fut = self._acks.get(pid)
                    if fut is not None and not fut.done():
                        fut.set_result(body[2:])
                elif kind in (PINGRESP, PUBACK, PUBCOMP):
                    pass
                else:
                    raise MqttError(f"unexpected packet type {kind} from the broker")
        except asyncio.CancelledError:
            raise
        except (OSError, asyncio.IncompleteReadError):
            self.error = "the MQTT broker closed the connection"
        except MqttError as exc:
            self.error = str(exc)
        except Exception as exc:  # a bug in a message handler must not leave a dead connection
            self.error = f"internal error: {exc.__class__.__name__}"
        finally:
            ping.cancel()
            self._closed.set()
            if self._writer is not None:
                self._writer.close()

    async def _pinger(self, last_rx: Callable[[], float]) -> None:
        loop = asyncio.get_running_loop()
        while True:
            await asyncio.sleep(self.keepalive / 2)
            if loop.time() - last_rx() > self.keepalive * 1.5:
                self.error = "the MQTT broker stopped answering"
                if self._writer is not None:
                    self._writer.close()
                return
            with contextlib.suppress(MqttError):
                await self._send(packet(PINGREQ, 0, b""))

    async def close(self, clean: bool = False) -> None:
        """Close the connection; with ``clean`` the broker does not send the last will."""
        if clean and self._writer is not None and not self._writer.is_closing():
            with contextlib.suppress(MqttError):
                await self._send(packet(DISCONNECT, 0, b""))
        if self._loop_task is not None:
            self._loop_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._loop_task
            self._loop_task = None
        if self._writer is not None:
            self._writer.close()
            with contextlib.suppress(Exception):
                await self._writer.wait_closed()
            self._writer = None
        self._closed.set()
