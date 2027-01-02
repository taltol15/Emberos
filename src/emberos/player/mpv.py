"""mpv backend: one supervised mpv process controlled over its JSON IPC socket.

mpv runs with ``--idle=yes`` so it keeps the DRM output open between scene
switches; media is loaded over IPC. No user-controlled value is ever passed
through a shell: arguments are built as a list and validated beforehand.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import signal
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from ..config import PlayerConfig
from .base import MediaSpec, PlaybackProbe, PlayerBackend, PlayerError

log = logging.getLogger(__name__)

MAX_IPC_LINE = 1024 * 1024

_PROBE_PROPS = (
    "time-pos",
    "duration",
    "pause",
    "idle-active",
    "path",
    "hwdec-current",
    "video-format",
    "video-params/w",
    "video-params/h",
    "container-fps",
    "frame-drop-count",
    "decoder-frame-drop-count",
    "volume",
    "mute",
)


OVERLAY_ID = 1
CLOCK_ID = 2
ALERT_ID = 3  # drawn last, above the caption and the clock


def overlay_ass(text: str) -> str:
    """Small bottom-right caption; text is escaped so it cannot inject ASS tags."""
    safe = text.replace("\\", "/").replace("{", "(").replace("}", ")").replace("\n", "\\N")
    return "{\\an3\\fs26\\bord1.5\\shad0\\1c&HFFFFFF&\\3c&H000000&\\1a&H20&}" + safe


def osd_res_x(dims: Any) -> int:
    """OSD width in units of a 720-line OSD, from mpv's ``osd-dimensions`` (16:9 if unknown)."""
    if isinstance(dims, dict):
        w, h = dims.get("w"), dims.get("h")
        if isinstance(w, (int, float)) and isinstance(h, (int, float)) and w > 0 and h > 0:
            return max(320, min(4000, round(720 * w / h)))
    return 1280


def build_mpv_args(
    cfg: PlayerConfig,
    ipc_socket: Path,
    *,
    volume: int,
    muted: bool,
    drm_device: str | None,
    drm_connector: str | None,
    audio_device: str | None,
    max_volume: int = 100,
) -> list[str]:
    args = [
        cfg.mpv_binary,
        "--no-config",
        "--idle=yes",
        "--no-terminal",
        "--msg-level=all=warn",
        f"--input-ipc-server={ipc_socket}",
        "--input-default-bindings=no",
        "--input-vo-keyboard=no",
        "--load-scripts=no",
        "--ytdl=no",
        "--osc=no",
        "--osd-level=0",
        "--osd-bar=no",
        "--cursor-autohide=always",
        "--fullscreen",
        "--keep-open=no",
        "--loop-file=inf",
        "--cache=yes",
        f"--demuxer-max-bytes={cfg.demuxer_max_mib}MiB",
        "--demuxer-max-back-bytes=8MiB",
        "--save-position-on-quit=no",
        "--stop-screensaver=no",
        f"--vo={cfg.vo}",
        f"--hwdec={cfg.hwdec}",
        f"--volume={max(0, min(volume, max_volume))}",
        f"--volume-max={max_volume}",
        f"--mute={'yes' if muted else 'no'}",
    ]
    if cfg.vo in ("gpu", "gpu-next"):
        args.append(f"--gpu-context={cfg.gpu_context}")
        if cfg.render_profile != "none":
            args.append(f"--profile={cfg.render_profile}")
    if cfg.vo in ("gpu", "gpu-next", "drm") and cfg.gpu_context == "drm":
        if drm_device:
            args.append(f"--drm-device={drm_device}")
        if drm_connector:
            args.append(f"--drm-connector={drm_connector}")
        if cfg.drm_mode != "preferred":
            args.append(f"--drm-mode={cfg.drm_mode}")
    if audio_device == "null":
        args.append("--ao=null")
    elif audio_device:
        args.append(f"--audio-device={audio_device}")
    args.extend(fit_options(cfg.video_fit))
    args.extend(cfg.extra_args)
    return args


def fit_options(fit: str) -> list[str]:
    if fit == "fill":
        return ["--keepaspect=yes", "--panscan=1.0"]
    if fit == "stretch":
        return ["--keepaspect=no", "--panscan=0.0"]
    return ["--keepaspect=yes", "--panscan=0.0"]


class MpvBackend(PlayerBackend):
    name = "mpv"

    def __init__(
        self,
        args: Sequence[str],
        ipc_socket: Path,
        *,
        ipc_timeout: float = 5.0,
        start_timeout: float = 15.0,
    ) -> None:
        self._args = list(args)
        self._sock_path = ipc_socket
        self._ipc_timeout = ipc_timeout
        self._start_timeout = start_timeout
        self._proc: asyncio.subprocess.Process | None = None
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._read_task: asyncio.Task[None] | None = None
        self._pending: dict[int, asyncio.Future[Any]] = {}
        self._event_waiters: dict[str, list[asyncio.Future[dict[str, Any]]]] = {}
        self._next_id = 1
        self._layers: set[int] = set()
        self.last_end_file_error: str | None = None

    # -- process lifecycle -------------------------------------------------

    def is_running(self) -> bool:
        return self._proc is not None and self._proc.returncode is None and self._writer is not None

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc else None

    async def start(self) -> None:
        await self.terminate()
        with contextlib.suppress(FileNotFoundError):
            self._sock_path.unlink()
        log.info("starting mpv: %s", " ".join(self._args))
        try:
            self._proc = await asyncio.create_subprocess_exec(
                *self._args,
                stdin=asyncio.subprocess.DEVNULL,
                start_new_session=True,
                umask=0o077,
            )
        except OSError as exc:
            raise PlayerError(f"cannot execute mpv: {exc}") from exc

        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._start_timeout
        while True:
            if self._proc.returncode is not None:
                raise PlayerError(f"mpv exited during startup (code {self._proc.returncode})")
            try:
                self._reader, self._writer = await asyncio.open_unix_connection(
                    str(self._sock_path), limit=MAX_IPC_LINE
                )
                break
            except (FileNotFoundError, ConnectionRefusedError):
                if loop.time() > deadline:
                    await self.terminate()
                    raise PlayerError("mpv IPC socket did not appear") from None
                await asyncio.sleep(0.1)
        self._read_task = asyncio.create_task(self._read_loop(), name="mpv-ipc-reader")

    async def terminate(self) -> None:
        if self._read_task is not None:
            self._read_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._read_task
            self._read_task = None
        if self._writer is not None:
            self._writer.close()
            with contextlib.suppress(Exception):
                await self._writer.wait_closed()
            self._writer = None
            self._reader = None
        self._fail_pending(PlayerError("mpv connection closed"))
        proc, self._proc = self._proc, None
        if proc is not None and proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGTERM)
            try:
                await asyncio.wait_for(proc.wait(), timeout=3)
            except TimeoutError:
                log.warning("mpv did not exit on SIGTERM, killing")
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
                await proc.wait()
        elif proc is not None:
            await proc.wait()

    # -- IPC ---------------------------------------------------------------

    def _fail_pending(self, exc: Exception) -> None:
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(exc)
        self._pending.clear()
        for waiters in self._event_waiters.values():
            for fut in waiters:
                if not fut.done():
                    fut.set_exception(exc)
        self._event_waiters.clear()

    async def _read_loop(self) -> None:
        assert self._reader is not None
        try:
            while True:
                line = await self._reader.readline()
                if not line:
                    break
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict):
                    continue
                rid = msg.get("request_id")
                if isinstance(rid, int) and rid in self._pending:
                    fut = self._pending.pop(rid)
                    if not fut.done():
                        fut.set_result(msg)
                elif "event" in msg:
                    self._on_event(msg)
        except (ConnectionError, ValueError, asyncio.LimitOverrunError) as exc:
            log.warning("mpv IPC read error: %s", exc)
        finally:
            if self._writer is not None:
                self._writer.close()
            self._writer = None
            self._fail_pending(PlayerError("mpv IPC connection lost"))

    def _on_event(self, msg: dict[str, Any]) -> None:
        name = msg.get("event")
        if name == "end-file" and msg.get("reason") == "error":
            self.last_end_file_error = str(msg.get("file_error", "unknown"))
            log.error("mpv could not play file: %s", self.last_end_file_error)
        if isinstance(name, str):
            for fut in self._event_waiters.pop(name, []):
                if not fut.done():
                    fut.set_result(msg)

    async def command(self, *args: Any) -> Any:
        if not self.is_running() or self._writer is None:
            raise PlayerError("mpv is not running")
        rid = self._next_id
        self._next_id += 1
        fut: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        # a single dict argument is an mpv command with named arguments
        command: Any = args[0] if len(args) == 1 and isinstance(args[0], dict) else list(args)
        name = command.get("name") if isinstance(command, dict) else args[0]
        payload = json.dumps({"command": command, "request_id": rid}) + "\n"
        try:
            self._writer.write(payload.encode())
            await self._writer.drain()
            reply = await asyncio.wait_for(fut, timeout=self._ipc_timeout)
        except TimeoutError:
            raise PlayerError(f"mpv did not answer {name!r} within {self._ipc_timeout}s") from None
        except (ConnectionError, OSError) as exc:
            raise PlayerError(f"mpv IPC failure: {exc}") from exc
        finally:
            self._pending.pop(rid, None)
        if reply.get("error") != "success":
            raise PlayerError(f"mpv {name}: {reply.get('error')}")
        return reply.get("data")

    async def get(self, prop: str) -> Any:
        try:
            return await self.command("get_property", prop)
        except PlayerError as exc:
            if "property unavailable" in str(exc):
                return None
            raise

    async def set(self, prop: str, value: Any) -> None:
        await self.command("set_property", prop, value)

    def _wait_event(self, name: str) -> asyncio.Future[dict[str, Any]]:
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._event_waiters.setdefault(name, []).append(fut)
        return fut

    # -- PlayerBackend -----------------------------------------------------

    async def load(self, media: MediaSpec) -> None:
        self.last_end_file_error = None
        await self.set("loop-file", "inf" if media.loop else "no")
        await self.set("audio-files", [str(media.audio)] if media.audio else [])
        await self.set("aid", "auto")
        loaded = self._wait_event("file-loaded")
        await self.command("loadfile", str(media.video), "replace")
        try:
            await asyncio.wait_for(loaded, timeout=self._start_timeout)
        except TimeoutError:
            raise PlayerError(f"mpv did not load {media.video.name}: {self.last_end_file_error or 'timeout'}") from None
        if media.audio is not None:
            tracks = await self.get("track-list") or []
            ext = [t for t in tracks if t.get("type") == "audio" and t.get("external")]
            if ext:
                await self.set("aid", ext[0]["id"])
            else:
                log.warning("external audio track was not loaded: %s", media.audio)
        elif not media.video_audio:
            await self.set("aid", "no")

    async def stop_playback(self) -> None:
        await self.command("stop")

    async def set_paused(self, paused: bool) -> None:
        await self.set("pause", paused)

    async def set_volume(self, volume: int) -> None:
        await self.set("volume", volume)

    async def set_muted(self, muted: bool) -> None:
        await self.set("mute", muted)

    async def set_fit(self, fit: str) -> None:
        for opt in fit_options(fit):
            name, value = opt[2:].split("=", 1)
            await self.set(name, value)

    async def _osd_level(self) -> None:
        # overlays are only drawn when the OSD is enabled; osd-level 1 shows no other OSD by itself
        await self.set("osd-level", 1 if self._layers else 0)

    async def set_overlay(self, text: str | None) -> None:
        if not text:
            self._layers.discard(OVERLAY_ID)
            await self.command({"name": "osd-overlay", "id": OVERLAY_ID, "format": "none", "data": ""})
            await self._osd_level()
            return
        self._layers.add(OVERLAY_ID)
        await self._osd_level()
        await self.command(
            {"name": "osd-overlay", "id": OVERLAY_ID, "format": "ass-events", "res_y": 720, "data": overlay_ass(text)}
        )

    async def set_clock(self, render: Callable[[int], str] | None) -> None:
        if render is None:
            self._layers.discard(CLOCK_ID)
            await self.command({"name": "osd-overlay", "id": CLOCK_ID, "format": "none", "data": ""})
            await self._osd_level()
            return
        res_x = osd_res_x(await self.get("osd-dimensions"))
        self._layers.add(CLOCK_ID)
        await self._osd_level()
        await self.command(
            {
                "name": "osd-overlay",
                "id": CLOCK_ID,
                "format": "ass-events",
                "res_x": res_x,
                "res_y": 720,
                "data": render(res_x),
            }
        )

    async def set_alert(self, render: Callable[[int], str] | None) -> None:
        if render is None:
            self._layers.discard(ALERT_ID)
            await self.command({"name": "osd-overlay", "id": ALERT_ID, "format": "none", "data": ""})
            await self._osd_level()
            with contextlib.suppress(PlayerError):
                await self.set("force-window", False)
            return
        # with no video loaded (playback stopped) mpv draws nothing; a window makes the OSD visible
        with contextlib.suppress(PlayerError):
            await self.set("force-window", True)
        res_x = osd_res_x(await self.get("osd-dimensions"))
        self._layers.add(ALERT_ID)
        await self._osd_level()
        await self.command(
            {
                "name": "osd-overlay",
                "id": ALERT_ID,
                "format": "ass-events",
                "res_x": res_x,
                "res_y": 720,
                "z": 10,
                "data": render(res_x),
            }
        )

    async def probe(self) -> PlaybackProbe:
        values = await asyncio.gather(*(self.get(p) for p in _PROBE_PROPS))
        v = dict(zip(_PROBE_PROPS, values, strict=True))

        def num(key: str) -> float | None:
            x = v.get(key)
            return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None

        def integer(key: str) -> int | None:
            x = num(key)
            return int(x) if x is not None else None

        return PlaybackProbe(
            time_pos=num("time-pos"),
            duration=num("duration"),
            paused=bool(v.get("pause")),
            idle=bool(v.get("idle-active")),
            path=v.get("path") if isinstance(v.get("path"), str) else None,
            hwdec=v.get("hwdec-current") if isinstance(v.get("hwdec-current"), str) else None,
            video_codec=v.get("video-format") if isinstance(v.get("video-format"), str) else None,
            width=integer("video-params/w"),
            height=integer("video-params/h"),
            fps=num("container-fps"),
            dropped_frames=integer("frame-drop-count"),
            decoder_dropped_frames=integer("decoder-frame-drop-count"),
            volume=num("volume"),
            muted=bool(v.get("mute")) if v.get("mute") is not None else None,
        )
