"""Settings backup: a small JSON document that can be restored on this or another device.

What is included: the weekly schedule, the player settings (volume, mute, picture fit,
selected scene, on-screen clock, alert settings) and, for information and optional
restore, the device name and time zone.

What is never included: the admin password hash, sessions, the audit log, Wi-Fi passwords
or any file path. Scenes travel separately as ``.emberscene`` packages.

Restore is strict: unknown keys are refused, every value is validated before anything is
applied, and nothing in the file is used as a path or a command.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from .. import __version__
from ..alerts import AlertError, parse_alert_settings
from ..clock import ClockError, parse_clock
from ..config import SCENE_ID_RE
from . import scheduler

FORMAT = "emberos.settings"
FORMAT_VERSION = 1
FITS = ("fit", "fill", "stretch")
_TOP_KEYS = {"format", "format_version", "created", "emberos_version", "schedule", "player", "device"}
_PLAYER_KEYS = {"volume", "muted", "fit", "scene", "clock", "alerts"}
_DEVICE_KEYS = {"hostname", "timezone"}
_HOSTNAME_RE = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")
_TZ_RE = re.compile(r"^[A-Za-z0-9_+-]+(/[A-Za-z0-9_+-]+){0,2}$")


class BackupError(ValueError):
    pass


@dataclass
class Restore:
    schedule: tuple[bool, list[scheduler.Rule]] | None = None
    player: dict[str, Any] = field(default_factory=dict)
    device: dict[str, str] = field(default_factory=dict)


def build_backup(
    schedule: dict[str, Any], user: dict[str, Any] | None, device: dict[str, Any] | None
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "created": datetime.now(UTC).replace(microsecond=0).isoformat(),
        "emberos_version": __version__,
        "schedule": schedule,
    }
    if user is not None:
        player: dict[str, Any] = {"volume": user.get("volume"), "muted": user.get("muted")}
        if user.get("video_fit") in FITS:
            player["fit"] = user["video_fit"]
        if isinstance(user.get("active_scene"), str):
            player["scene"] = user["active_scene"]
        if isinstance(user.get("clock"), dict):
            player["clock"] = user["clock"]
        if isinstance(user.get("alerts"), dict):
            player["alerts"] = user["alerts"]
        out["player"] = player
    if device:
        out["device"] = {k: device[k] for k in ("hostname", "timezone") if isinstance(device.get(k), str)}
    return out


def _only(obj: Any, allowed: set[str], what: str) -> dict[str, Any]:
    if not isinstance(obj, dict):
        raise BackupError(f"{what} must be an object")
    extra = sorted(set(obj) - allowed)
    if extra:
        raise BackupError(f"unknown {what} keys: {', '.join(extra)[:120]}")
    return obj


def parse_backup(raw: Any) -> Restore:
    data = _only(raw, _TOP_KEYS, "top-level")
    if data.get("format") != FORMAT:
        raise BackupError("this is not an EmberOS settings file")
    version = data.get("format_version")
    if not isinstance(version, int) or isinstance(version, bool) or version != FORMAT_VERSION:
        raise BackupError(f"unsupported settings file version: {version!r:.20}")
    for key in ("created", "emberos_version"):
        if key in data and not (isinstance(data[key], str) and len(data[key]) <= 64):
            raise BackupError(f"{key} must be a short string")
    out = Restore()
    if "schedule" in data:
        try:
            out.schedule = scheduler.parse_schedule(data["schedule"])
        except scheduler.ScheduleError as exc:
            raise BackupError(f"schedule: {exc}") from exc
    if "player" in data:
        p = _only(data["player"], _PLAYER_KEYS, "player")
        vol = p.get("volume")
        if vol is not None:
            if not isinstance(vol, int) or isinstance(vol, bool) or not 0 <= vol <= 100:
                raise BackupError("player.volume must be 0-100")
            out.player["volume"] = vol
        if p.get("muted") is not None:
            if not isinstance(p["muted"], bool):
                raise BackupError("player.muted must be true or false")
            out.player["muted"] = p["muted"]
        if p.get("fit") is not None:
            if p["fit"] not in FITS:
                raise BackupError("player.fit must be fit, fill or stretch")
            out.player["fit"] = p["fit"]
        if p.get("scene") is not None:
            if not isinstance(p["scene"], str) or not SCENE_ID_RE.match(p["scene"]):
                raise BackupError("player.scene is not a scene ID")
            out.player["scene"] = p["scene"]
        if p.get("clock") is not None:
            try:
                out.player["clock"] = parse_clock(p["clock"]).to_json()
            except ClockError as exc:
                raise BackupError(f"player.clock: {exc}") from exc
        if p.get("alerts") is not None:
            try:
                out.player["alerts"] = parse_alert_settings(p["alerts"]).to_json()
            except AlertError as exc:
                raise BackupError(f"player.alerts: {exc}") from exc
    if "device" in data:
        d = _only(data["device"], _DEVICE_KEYS, "device")
        host = d.get("hostname")
        if host is not None:
            if not isinstance(host, str) or not _HOSTNAME_RE.match(host):
                raise BackupError("device.hostname is not a valid name")
            out.device["hostname"] = host
        tz = d.get("timezone")
        if tz is not None:
            if not isinstance(tz, str) or len(tz) > 64 or not _TZ_RE.match(tz) or ".." in tz:
                raise BackupError("device.timezone is not a valid time zone")
            out.device["timezone"] = tz
    return out
