"""In-memory player used by tests and for development without a display.

Fault injection: ``crash()``, ``freeze()``, ``fail_start``, ``fail_paths``.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from .base import MediaSpec, PlaybackProbe, PlayerBackend, PlayerError


class FakeBackend(PlayerBackend):
    name = "fake"

    def __init__(self, duration: float = 20.0, clock: Callable[[], float] = time.monotonic) -> None:
        self.duration = duration
        self._clock = clock
        self._running = False
        self._media: MediaSpec | None = None
        self._paused = False
        self._frozen = False
        self._pos = 0.0
        self._last = self._clock()
        self.volume = 0
        self.muted = False
        self.fit = "fit"
        self.overlay: str | None = None
        self.clock: str | None = None
        self.clock_history: list[str | None] = []
        self.alert: str | None = None
        self.fail_start = 0  # number of upcoming start() calls that fail
        self.fail_paths: set[Path] = set()
        self.hang_probe = False
        self.drops_per_s = 0.0  # simulated vo drops; reset on each loop like mpv
        self.starts = 0
        self.loads: list[MediaSpec] = []

    # fault injection
    def crash(self) -> None:
        self._running = False

    def freeze(self) -> None:
        self._frozen = True

    def _advance(self) -> None:
        now = self._clock()
        if self._media and not self._paused and not self._frozen:
            self._pos = (self._pos + now - self._last) % self.duration
        self._last = now

    def is_running(self) -> bool:
        return self._running

    async def start(self) -> None:
        self.starts += 1
        if self.fail_start > 0:
            self.fail_start -= 1
            raise PlayerError("simulated start failure")
        self._running = True
        self._media = None
        self._frozen = False
        self._pos = 0.0

    async def terminate(self) -> None:
        self._running = False
        self._media = None

    def _require(self) -> None:
        if not self._running:
            raise PlayerError("fake player is not running")

    async def load(self, media: MediaSpec) -> None:
        self._require()
        if media.video in self.fail_paths:
            raise PlayerError(f"simulated load failure: {media.video}")
        self.loads.append(media)
        self._media = media
        self._pos = 0.0
        self._last = self._clock()

    async def stop_playback(self) -> None:
        self._require()
        self._media = None

    async def set_paused(self, paused: bool) -> None:
        self._require()
        self._advance()
        self._paused = paused

    async def set_volume(self, volume: int) -> None:
        self._require()
        self.volume = volume

    async def set_muted(self, muted: bool) -> None:
        self._require()
        self.muted = muted

    async def set_fit(self, fit: str) -> None:
        self._require()
        self.fit = fit

    async def set_overlay(self, text: str | None) -> None:
        self._require()
        self.overlay = text

    async def set_clock(self, render: Callable[[int], str] | None) -> None:
        self._require()
        self.clock = render(1280) if render else None
        self.clock_history.append(self.clock)

    async def set_alert(self, render: Callable[[int], str] | None) -> None:
        self._require()
        self.alert = render(1280) if render else None

    async def probe(self) -> PlaybackProbe:
        self._require()
        if self.hang_probe:
            raise PlayerError("simulated IPC timeout")
        self._advance()
        return PlaybackProbe(
            time_pos=self._pos if self._media else None,
            duration=self.duration if self._media else None,
            paused=self._paused,
            idle=self._media is None,
            path=str(self._media.video) if self._media else None,
            hwdec="fake",
            video_codec="h264" if self._media else None,
            dropped_frames=int(self._pos * self.drops_per_s),
            decoder_dropped_frames=0,
            volume=float(self.volume),
            muted=self.muted,
        )
