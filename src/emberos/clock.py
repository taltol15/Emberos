"""On-screen clock: settings, text and drawing (pure functions, no I/O).

The clock is drawn by the player as an mpv OSD overlay above the scene, so it costs no
video decoding or re-encoding. Settings are stored with the player's user state.

Modes:
- ``off``: not shown.
- ``always``: shown all the time, redrawn every minute. To avoid burn-in on OLED and
  plasma screens it moves by a few pixels every minute.
- ``interval``: shown for ``duration_seconds`` every ``interval_minutes``, aligned to
  the wall clock (every 15 minutes means at :00, :15, :30 and :45).

Month and day names come from fixed tables, not from the system locale, so the text is
the same on every device and never contains ASS override characters.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from datetime import datetime
from typing import Any

MODES = ("off", "always", "interval")
POSITIONS = ("top-left", "top-right", "bottom-left", "bottom-right")
SIZES = {"small": 36, "medium": 52, "large": 76}  # time line font size at a 720-line OSD
LANGUAGES = ("en", "he")
INTERVAL_MIN, INTERVAL_MAX = 1, 720
DURATION_MIN, DURATION_MAX = 3, 600
OPACITY_MIN, OPACITY_MAX = 20, 100
OSD_HEIGHT = 720
MARGIN = 40
# Burn-in protection: the clock walks along these offsets (pixels at 720 lines), one per minute.
SHIFTS = ((0, 0), (4, 2), (8, 4), (12, 6), (8, 8), (4, 10), (0, 12), (4, 8), (8, 6), (4, 4))

_EN_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_EN_MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)  # fmt: skip
_HE_DAYS = ("יום שני", "יום שלישי", "יום רביעי", "יום חמישי", "יום שישי", "שבת", "יום ראשון")
_HE_MONTHS = (
    "ינואר", "פברואר", "מרץ", "אפריל", "מאי", "יוני",
    "יולי", "אוגוסט", "ספטמבר", "אוקטובר", "נובמבר", "דצמבר",
)  # fmt: skip


class ClockError(ValueError):
    pass


@dataclass(frozen=True)
class ClockSettings:
    mode: str = "off"
    interval_minutes: int = 15
    duration_seconds: int = 15
    show_date: bool = True
    hour24: bool = True
    language: str = "en"
    position: str = "top-right"
    size: str = "medium"
    opacity: int = 85

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


_FIELDS = set(ClockSettings.__dataclass_fields__)


def _int(raw: dict[str, Any], key: str, lo: int, hi: int) -> int:
    v = raw[key]
    if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
        raise ClockError(f"{key} must be a whole number from {lo} to {hi}")
    return v


def parse_clock(raw: Any, base: ClockSettings | None = None) -> ClockSettings:
    """Validate a full or partial settings object and merge it onto ``base``."""
    if not isinstance(raw, dict):
        raise ClockError("clock settings must be an object")
    extra = sorted(set(raw) - _FIELDS)
    if extra:
        raise ClockError(f"unknown clock settings: {', '.join(extra)[:120]}")
    changes: dict[str, Any] = {}
    for key, allowed in (("mode", MODES), ("position", POSITIONS), ("size", tuple(SIZES)), ("language", LANGUAGES)):
        if key in raw:
            if raw[key] not in allowed:
                raise ClockError(f"{key} must be one of {', '.join(allowed)}")
            changes[key] = raw[key]
    for key in ("show_date", "hour24"):
        if key in raw:
            if not isinstance(raw[key], bool):
                raise ClockError(f"{key} must be true or false")
            changes[key] = raw[key]
    if "interval_minutes" in raw:
        changes["interval_minutes"] = _int(raw, "interval_minutes", INTERVAL_MIN, INTERVAL_MAX)
    if "duration_seconds" in raw:
        changes["duration_seconds"] = _int(raw, "duration_seconds", DURATION_MIN, DURATION_MAX)
    if "opacity" in raw:
        changes["opacity"] = _int(raw, "opacity", OPACITY_MIN, OPACITY_MAX)
    out = replace(base or ClockSettings(), **changes)
    if out.duration_seconds >= out.interval_minutes * 60:
        raise ClockError("the clock must be hidden for part of each interval (duration shorter than interval)")
    return out


def _seconds_of_day(now: datetime) -> float:
    return now.hour * 3600 + now.minute * 60 + now.second + now.microsecond / 1e6


def visible(s: ClockSettings, now: datetime) -> bool:
    if s.mode == "always":
        return True
    if s.mode == "interval":
        return _seconds_of_day(now) % (s.interval_minutes * 60) < s.duration_seconds
    return False


def seconds_until_change(s: ClockSettings, now: datetime) -> float:
    """Time until the drawn clock may need to change (a new minute, or shown/hidden).

    Never more than 60 seconds, so a time zone or system clock change shows up quickly.
    """
    to_minute = 60 - now.second - now.microsecond / 1e6
    if s.mode == "off":
        return 60.0
    if s.mode == "always":
        return max(0.05, to_minute)
    period = s.interval_minutes * 60
    into = _seconds_of_day(now) % period
    wait = min(s.duration_seconds - into, to_minute) if into < s.duration_seconds else period - into
    return max(0.05, min(wait, 60.0))


def clock_lines(s: ClockSettings, now: datetime) -> list[str]:
    if s.hour24:
        time_text = f"{now.hour:02d}:{now.minute:02d}"
    else:
        h12 = now.hour % 12 or 12
        am = now.hour < 12
        suffix = ("לפנה״צ" if am else "אחה״צ") if s.language == "he" else ("AM" if am else "PM")
        time_text = f"{h12}:{now.minute:02d} {suffix}"
    lines = [time_text]
    if s.show_date:
        if s.language == "he":
            lines.append(f"{_HE_DAYS[now.weekday()]}, {now.day} ב{_HE_MONTHS[now.month - 1]}")
        else:
            lines.append(f"{_EN_DAYS[now.weekday()]}, {now.day} {_EN_MONTHS[now.month - 1]}")
    return lines


def effective_position(s: ClockSettings, caption_shown: bool) -> str:
    """The setup caption sits bottom right; the clock steps aside to the top while it is shown."""
    if caption_shown and s.position == "bottom-right":
        return "top-right"
    return s.position


def clock_ass(s: ClockSettings, now: datetime, res_x: int, *, caption_shown: bool = False) -> str:
    """ASS event text for mpv's ``osd-overlay`` (res_y = OSD_HEIGHT, res_x as given)."""
    position = effective_position(s, caption_shown)
    minute_index = int(now.timestamp() // 60)
    dx, dy = SHIFTS[minute_index % len(SHIFTS)] if s.mode == "always" else (0, 0)
    left = position.endswith("left")
    top = position.startswith("top")
    x = MARGIN + dx if left else res_x - MARGIN - dx
    y = MARGIN + dy if top else OSD_HEIGHT - MARGIN - dy
    align = {"top-left": 7, "top-right": 9, "bottom-left": 1, "bottom-right": 3}[position]
    alpha = round(255 * (1 - s.opacity / 100))
    fs = SIZES[s.size]
    lines = [line.replace("\\", "/").replace("{", "(").replace("}", ")") for line in clock_lines(s, now)]
    text = lines[0]
    if len(lines) > 1:
        text += "\\N{\\fs" + str(round(fs * 0.5)) + "}" + lines[1]
    return (
        f"{{\\an{align}\\pos({x},{y})\\fs{fs}\\bord2\\shad1\\1c&HFFFFFF&\\3c&H000000&\\4c&H000000&"
        f"\\1a&H{alpha:02X}&\\3a&H{min(255, alpha + 40):02X}&\\4a&H{min(255, alpha + 80):02X}&}}{text}"
    )
