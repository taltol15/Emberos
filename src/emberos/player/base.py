"""Player backend abstraction.

The supervisor only talks to this interface, so alternative players (VLC,
a native FFmpeg/KMS player) can be added without touching the rest of the
system. A backend owns exactly one player process.
"""

from __future__ import annotations

import abc
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path


class PlayerError(RuntimeError):
    """Raised when the player cannot execute a request or is unhealthy."""


@dataclass(frozen=True)
class MediaSpec:
    video: Path
    audio: Path | None = None
    video_audio: bool = True
    loop: bool = True


@dataclass(frozen=True)
class PlaybackProbe:
    """One health/status sample of the running player."""

    time_pos: float | None
    duration: float | None
    paused: bool
    idle: bool
    path: str | None = None
    hwdec: str | None = None
    video_codec: str | None = None
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    dropped_frames: int | None = None
    decoder_dropped_frames: int | None = None
    volume: float | None = None
    muted: bool | None = None

    @property
    def hardware_decoding(self) -> bool | None:
        if self.hwdec is None:
            return None
        return self.hwdec not in ("", "no")


class PlayerBackend(abc.ABC):
    name: str = "abstract"

    @abc.abstractmethod
    async def start(self) -> None:
        """Start the player process (idle, no media loaded)."""

    @abc.abstractmethod
    async def terminate(self) -> None:
        """Stop the player process. Must be safe to call at any time."""

    @abc.abstractmethod
    def is_running(self) -> bool: ...

    @abc.abstractmethod
    async def load(self, media: MediaSpec) -> None: ...

    @abc.abstractmethod
    async def stop_playback(self) -> None:
        """Unload media but keep the process (and display) alive."""

    @abc.abstractmethod
    async def set_paused(self, paused: bool) -> None: ...

    @abc.abstractmethod
    async def set_volume(self, volume: int) -> None: ...

    @abc.abstractmethod
    async def set_muted(self, muted: bool) -> None: ...

    @abc.abstractmethod
    async def set_fit(self, fit: str) -> None: ...

    @abc.abstractmethod
    async def set_overlay(self, text: str | None) -> None:
        """Show a small text caption over the video (None removes it)."""

    @abc.abstractmethod
    async def set_clock(self, render: Callable[[int], str] | None) -> None:
        """Draw the on-screen clock (None removes it).

        ``render(res_x)`` returns ASS event text for an OSD that is 720 lines high and
        ``res_x`` units wide (the width follows the screen's aspect ratio).
        """

    @abc.abstractmethod
    async def set_alert(self, render: Callable[[int], str] | None) -> None:
        """Draw a Home Front Command alert above everything (None removes it).

        Same ``render(res_x)`` contract as ``set_clock``. Shown even while playback is stopped.
        """

    @abc.abstractmethod
    async def probe(self) -> PlaybackProbe:
        """Sample playback state. Raises PlayerError if the player does not answer."""


class DropCounter:
    """Accumulates an mpv drop counter across resets.

    mpv resets ``frame-drop-count`` / ``decoder-frame-drop-count`` when the
    file loops (observed on Raspberry Pi 4, mpv 0.40), so the raw value is
    only "drops since the last loop start". This keeps a running total.
    """

    def __init__(self) -> None:
        self.total = 0
        self._last: int | None = None

    def reset(self) -> None:
        self.total = 0
        self._last = None

    def feed(self, raw: int | None) -> int:
        if raw is None:
            return self.total
        if self._last is None:
            self.total += raw
        elif raw >= self._last:
            self.total += raw - self._last
        else:  # counter was reset (loop/seek): everything since then is new
            self.total += raw
        self._last = raw
        return self.total
