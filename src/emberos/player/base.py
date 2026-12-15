"""Player backend abstraction.

The supervisor only talks to this interface, so alternative players (VLC,
a native FFmpeg/KMS player) can be added without touching the rest of the
system. A backend owns exactly one player process.
"""

from __future__ import annotations

import abc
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
    async def probe(self) -> PlaybackProbe:
        """Sample playback state. Raises PlayerError if the player does not answer."""
