"""On-screen info (clock, date, weather, personal message): settings, text and drawing.

Pure functions, no I/O.

The clock is drawn by the player as an mpv OSD overlay above the scene, so it costs no
video decoding or re-encoding. Settings are stored with the player's user state.

Modes:
- ``off``: not shown.
- ``always``: shown all the time, redrawn every minute. To avoid burn-in on OLED and
  plasma screens it moves by a few pixels every minute.
- ``interval``: shown for ``duration_seconds`` every ``interval_minutes``, aligned to
  the wall clock (every 15 minutes means at :00, :15, :30 and :45).

What is shown: the time, the date, the weather (sent by Home Assistant, see
``parse_weather``) and a short personal message, each optional.

Effects: ``none``; ``fade`` (fades in and out when it appears and hides); ``move`` (fades
and moves to the next corner each time it appears, or every ``move_minutes`` in
``always`` mode; also good against burn-in).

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
EFFECTS = ("none", "fade", "move")
MOVE_MIN, MOVE_MAX = 1, 720
MESSAGE_MAX = 80
WEATHER_MAX_AGE = 3 * 3600.0  # older weather is not shown
# clockwise order of corners for the "move" effect
_CYCLE = ("top-left", "top-right", "bottom-right", "bottom-left")
# Home Assistant weather conditions: symbol (in DejaVu Sans), English, Hebrew
CONDITIONS = {
    "sunny": ("☀", "Sunny", "שמשי"),
    "clear-night": ("☾", "Clear", "בהיר"),
    "partlycloudy": ("☁", "Partly cloudy", "מעונן חלקית"),
    "cloudy": ("☁", "Cloudy", "מעונן"),
    "fog": ("≋", "Fog", "ערפל"),
    "rainy": ("☂", "Rain", "גשם"),
    "pouring": ("☔", "Heavy rain", "גשם חזק"),
    "lightning": ("⚡", "Thunderstorm", "סופת ברקים"),
    "lightning-rainy": ("⚡", "Thunderstorm", "סופת ברקים"),
    "snowy": ("❄", "Snow", "שלג"),
    "snowy-rainy": ("❄", "Sleet", "שלג וגשם"),
    "hail": ("❄", "Hail", "ברד"),
    "windy": ("≋", "Windy", "רוח"),
    "windy-variant": ("≋", "Windy", "רוח"),
    "exceptional": ("!", "Extreme weather", "מזג אוויר קיצוני"),
}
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
    show_time: bool = True
    show_weather: bool = False
    message: str = ""
    effect: str = "none"
    move_minutes: int = 10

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
    choices = (("mode", MODES), ("position", POSITIONS), ("size", tuple(SIZES)), ("language", LANGUAGES),
               ("effect", EFFECTS))  # fmt: skip
    for key, allowed in choices:
        if key in raw:
            if raw[key] not in allowed:
                raise ClockError(f"{key} must be one of {', '.join(allowed)}")
            changes[key] = raw[key]
    for key in ("show_date", "hour24", "show_time", "show_weather"):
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
    if "move_minutes" in raw:
        changes["move_minutes"] = _int(raw, "move_minutes", MOVE_MIN, MOVE_MAX)
    if "message" in raw:
        changes["message"] = clean_message(raw["message"])
    out = replace(base or ClockSettings(), **changes)
    if out.duration_seconds >= out.interval_minutes * 60:
        raise ClockError("the clock must be hidden for part of each interval (duration shorter than interval)")
    return out


def clean_message(raw: Any) -> str:
    if not isinstance(raw, str):
        raise ClockError("message must be text")
    text = " ".join(raw.split())  # one line, no tabs or line breaks
    if len(text) > MESSAGE_MAX or any(ord(c) < 32 or 0x7F <= ord(c) < 0xA0 for c in text):
        raise ClockError(f"message: up to {MESSAGE_MAX} characters")
    return text


@dataclass(frozen=True)
class Weather:
    condition: str
    temperature: float | None
    unit: str  # "°C" or "°F"
    received: float  # time.time() when it arrived

    def to_state(self) -> dict[str, Any]:
        return {"condition": self.condition, "temperature": self.temperature, "unit": self.unit,
                "received": self.received}  # fmt: skip

    def to_json(self, now: float) -> dict[str, Any]:
        return {
            "condition": self.condition,
            "temperature": self.temperature,
            "unit": self.unit,
            "age_seconds": round(max(0.0, now - self.received)),
        }


def weather_from_state(raw: Any) -> Weather:
    """Weather as saved in the player's state file (``to_state``)."""
    if not isinstance(raw, dict):
        raise ClockError("weather must be an object")
    received = raw.get("received")
    if isinstance(received, bool) or not isinstance(received, int | float):
        raise ClockError("weather needs the time it was received")
    return parse_weather({k: v for k, v in raw.items() if k != "received"}, float(received))


def parse_weather(raw: Any, received: float) -> Weather:
    """Weather from Home Assistant: ``{condition, temperature, unit}``."""
    if not isinstance(raw, dict) or set(raw) - {"condition", "temperature", "unit"}:
        raise ClockError("weather must be an object with condition, temperature and unit")
    condition = raw.get("condition")
    if condition not in CONDITIONS:
        raise ClockError("unknown weather condition")
    temp = raw.get("temperature")
    if temp is not None:
        if isinstance(temp, str):  # Home Assistant templates may send numbers as text
            try:
                temp = float(temp)
            except ValueError:
                raise ClockError("temperature must be a number") from None
        if isinstance(temp, bool) or not isinstance(temp, int | float) or not -90 <= temp <= 140:
            raise ClockError("temperature must be a number from -90 to 140")
        temp = float(temp)
    unit = raw.get("unit", "°C")
    if unit in ("C", "°C", "celsius"):
        unit = "°C"
    elif unit in ("F", "°F", "fahrenheit"):
        unit = "°F"
    else:
        raise ClockError("unit must be °C or °F")
    return Weather(str(condition), temp, unit, received)


def weather_line(w: Weather | None, language: str, now: float) -> str | None:
    if w is None or now - w.received > WEATHER_MAX_AGE:
        return None
    symbol, en, he = CONDITIONS[w.condition]
    words = he if language == "he" else en
    # the unit letter keeps "°" next to the number inside Hebrew (right-to-left) text
    temp = f"{round(w.temperature)}{w.unit}" if w.temperature is not None else ""
    return " ".join(p for p in (symbol, temp, words) if p)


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
    """Time and date lines (the time may be turned off; then only the date, if on)."""
    lines = [time_text(s, now)] if s.show_time else []
    if s.show_date:
        lines.append(date_text(s, now))
    return lines


def time_text(s: ClockSettings, now: datetime) -> str:
    if s.hour24:
        return f"{now.hour:02d}:{now.minute:02d}"
    h12 = now.hour % 12 or 12
    am = now.hour < 12
    suffix = ("לפנה״צ" if am else "אחה״צ") if s.language == "he" else ("AM" if am else "PM")
    return f"{h12}:{now.minute:02d} {suffix}"


def date_text(s: ClockSettings, now: datetime) -> str:
    if s.language == "he":
        return f"{_HE_DAYS[now.weekday()]}, {now.day} ב{_HE_MONTHS[now.month - 1]}"
    return f"{_EN_DAYS[now.weekday()]}, {now.day} {_EN_MONTHS[now.month - 1]}"


def info_lines(s: ClockSettings, now: datetime, weather: str | None = None) -> list[tuple[str, float]]:
    """Lines to draw with their size relative to the time line; empty: nothing to show."""
    lines: list[tuple[str, float]] = []
    if s.show_time:
        lines.append((time_text(s, now), 1.0))
    if s.show_date:
        lines.append((date_text(s, now), 0.5))
    if s.show_weather and weather:
        lines.append((weather, 0.5))
    if s.message:
        lines.append((s.message, 0.6))
    return lines


def effective_position(s: ClockSettings, caption_shown: bool, now: datetime | None = None) -> str:
    """Where to draw: the set corner, or the next corner in turn with the "move" effect.

    The setup caption sits bottom right; the info steps aside to the top while it is shown.
    """
    position = s.position
    if s.effect == "move" and now is not None and s.mode != "off":
        period = (s.interval_minutes if s.mode == "interval" else s.move_minutes) * 60
        turn = int(_seconds_of_day(now) // period)
        position = _CYCLE[(_CYCLE.index(s.position) + turn) % len(_CYCLE)]
    if caption_shown and position == "bottom-right":
        return "top-right"
    return position


def _escape(text: str) -> str:
    return text.replace("\\", "/").replace("{", "(").replace("}", ")")


def clock_ass(
    s: ClockSettings,
    now: datetime,
    res_x: int,
    *,
    caption_shown: bool = False,
    weather: str | None = None,
    fade: float = 1.0,
) -> str:
    """ASS event text for mpv's ``osd-overlay`` (res_y = OSD_HEIGHT, res_x as given).

    ``fade`` (0-1) scales the opacity, for the fade effects. Returns "" when there is
    nothing to show.
    """
    lines = info_lines(s, now, weather)
    if not lines:
        return ""
    position = effective_position(s, caption_shown, now)
    minute_index = int(now.timestamp() // 60)
    dx, dy = SHIFTS[minute_index % len(SHIFTS)] if s.mode == "always" else (0, 0)
    left = position.endswith("left")
    top = position.startswith("top")
    x = MARGIN + dx if left else res_x - MARGIN - dx
    y = MARGIN + dy if top else OSD_HEIGHT - MARGIN - dy
    align = {"top-left": 7, "top-right": 9, "bottom-left": 1, "bottom-right": 3}[position]
    alpha = round(255 * (1 - s.opacity / 100 * max(0.0, min(fade, 1.0))))
    fs = SIZES[s.size]
    text = ""
    for i, (line, scale) in enumerate(lines):
        size = "" if scale == 1.0 and i == 0 else "{\\fs" + str(round(fs * scale)) + "}"
        text += ("\\N" if i else "") + size + _escape(line)
    return (
        f"{{\\an{align}\\pos({x},{y})\\fs{fs}\\bord2\\shad1\\1c&HFFFFFF&\\3c&H000000&\\4c&H000000&"
        f"\\1a&H{alpha:02X}&\\3a&H{min(255, alpha + 40):02X}&\\4a&H{min(255, alpha + 80):02X}&}}{text}"
    )
