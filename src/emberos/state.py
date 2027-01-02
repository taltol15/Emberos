"""Persistent user state (volume, mute, active scene, paused).

Written atomically (temp file + fsync + rename + directory fsync) and only
when a value changes, debounced by the caller, to keep SD card writes low.
A corrupted state file is moved aside and defaults are used.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .alerts import AlertError, parse_alert_settings
from .clock import ClockError, parse_clock, weather_from_state
from .config import SCENE_ID_RE

log = logging.getLogger(__name__)

STATE_VERSION = 1


@dataclass
class UserState:
    volume: int = 60
    muted: bool = False
    paused: bool = False
    stopped: bool = False
    active_scene: str | None = None
    video_fit: str | None = None
    clock: dict[str, Any] | None = None  # on-screen clock settings, see clock.py
    alerts: dict[str, Any] | None = None  # Home Front Command alert settings, see alerts.py
    weather: dict[str, Any] | None = None  # last weather from Home Assistant, kept across restarts


def atomic_write_bytes(path: Path, data: bytes, mode: int = 0o640) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise
    dir_fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


def _coerce(raw: Any, default_volume: int) -> UserState:
    st = UserState(volume=default_volume)
    if not isinstance(raw, dict):
        raise ValueError("state is not an object")
    vol = raw.get("volume")
    if isinstance(vol, int) and not isinstance(vol, bool) and 0 <= vol <= 100:
        st.volume = vol
    for key in ("muted", "paused", "stopped"):
        if isinstance(raw.get(key), bool):
            setattr(st, key, raw[key])
    scene = raw.get("active_scene")
    if isinstance(scene, str) and SCENE_ID_RE.match(scene):
        st.active_scene = scene
    fit = raw.get("video_fit")
    if fit in ("fit", "fill", "stretch"):
        st.video_fit = fit
    clock = raw.get("clock")
    if clock is not None:
        try:
            st.clock = parse_clock(clock).to_json()
        except ClockError as exc:
            log.warning("ignoring invalid clock settings in state: %s", exc)
    alerts = raw.get("alerts")
    if alerts is not None:
        try:
            st.alerts = parse_alert_settings(alerts).to_json()
        except AlertError as exc:
            log.warning("ignoring invalid alert settings in state: %s", exc)
    weather = raw.get("weather")
    if weather is not None:
        try:
            st.weather = weather_from_state(weather).to_state()
        except ClockError:
            pass
    return st


class StateStore:
    def __init__(self, path: Path, default_volume: int = 60) -> None:
        self.path = path
        self.default_volume = default_volume
        self._last_written: dict[str, Any] | None = None

    def load(self) -> UserState:
        try:
            raw = json.loads(self.path.read_text("utf-8"))
            st = _coerce(raw.get("state") if isinstance(raw, dict) else None, self.default_volume)
        except FileNotFoundError:
            return UserState(volume=self.default_volume)
        except (OSError, ValueError) as exc:
            log.error("state file %s is invalid (%s); using defaults", self.path, exc)
            try:
                self.path.replace(self.path.with_suffix(f".corrupt-{int(time.time())}"))
            except OSError:
                pass
            return UserState(volume=self.default_volume)
        self._last_written = asdict(st)
        return st

    def save(self, st: UserState) -> bool:
        """Persist state if it changed. Returns True when a write happened."""
        data = asdict(st)
        if data == self._last_written:
            return False
        payload = {"version": STATE_VERSION, "state": data}
        atomic_write_bytes(self.path, (json.dumps(payload, indent=2) + "\n").encode())
        self._last_written = data
        return True
