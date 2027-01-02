"""Home Front Command (Pikud HaOref) alerts on the screen: an assistance feature only.

EmberOS does not fetch alerts. Home Assistant sends the alert state (from a community
integration such as ``oref_alert``) over MQTT, with the blueprint in
``homeassistant/blueprints/automation/emberos_oref_alert.yaml``. The chain (integration,
Home Assistant, home network, this device) can fail or be late, so the screen always says
that this is an assistance feature and that the official alerts must be followed. The
project has no connection to the Home Front Command.

Levels:
- ``pre_alert``: an orange band at the top (alerts expected soon).
- ``alert``: the whole screen red, "go to the protected space"; optionally mutes the scene
  and turns the TV on over HDMI-CEC.
- ``end``: a green band for a few minutes ("the event has ended").
- ``ok``: nothing.

Each level expires if Home Assistant stops sending it (the blueprint repeats the current
state every few minutes), so a lost connection cannot leave an alert on the screen forever.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from typing import Any

LEVELS = ("ok", "pre_alert", "alert", "end")
LANGUAGES = ("he", "en")
# seconds a level stays on the screen without being sent again
MAX_AGE = {"pre_alert": 30 * 60.0, "alert": 30 * 60.0, "end": 10 * 60.0}
TEST_SECONDS = 15.0
OSD_HEIGHT = 720

TEXT = {
    "he": {
        "pre_alert": "התרעה מקדימה: בדקות הקרובות צפויות התרעות באזורך",
        "alert": "התרעה! היכנסו למרחב המוגן",
        "end": "האירוע הסתיים",
        "note": "מערכת עזר בלבד. יש לפעול לפי הנחיות פיקוד העורף.",
        "test": "בדיקה",
    },
    "en": {
        "pre_alert": "Early warning: alerts are expected in your area soon",
        "alert": "Alert! Go to the protected space",
        "end": "The event has ended",
        "note": "Assistance only. Follow the Home Front Command instructions.",
        "test": "Test",
    },
}
# ASS colours are &HBBGGRR&
COLOURS = {"pre_alert": "&H0080FF&", "alert": "&H0000C8&", "end": "&H2E8B2E&"}


class AlertError(ValueError):
    pass


@dataclass(frozen=True)
class AlertSettings:
    enabled: bool = False
    mute: bool = True  # mute the scene during an alert
    tv_on: bool = True  # turn the TV on over HDMI-CEC when an alert starts
    language: str = "he"

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


def parse_alert_settings(raw: Any, base: AlertSettings | None = None) -> AlertSettings:
    if not isinstance(raw, dict):
        raise AlertError("alert settings must be an object")
    extra = set(raw) - set(AlertSettings.__dataclass_fields__)
    if extra:
        raise AlertError(f"unknown alert settings: {', '.join(sorted(extra))[:100]}")
    changes: dict[str, Any] = {}
    for key in ("enabled", "mute", "tv_on"):
        if key in raw:
            if not isinstance(raw[key], bool):
                raise AlertError(f"{key} must be true or false")
            changes[key] = raw[key]
    if "language" in raw:
        if raw["language"] not in LANGUAGES:
            raise AlertError("language must be he or en")
        changes["language"] = raw["language"]
    return replace(base or AlertSettings(), **changes)


def parse_alert(raw: Any) -> str:
    """The level from Home Assistant: a plain word or ``{"level": ...}``."""
    if isinstance(raw, dict):
        if set(raw) - {"level"}:
            raise AlertError("alert must be an object with a level")
        raw = raw.get("level")
    if raw not in LEVELS:
        raise AlertError(f"alert level must be one of {', '.join(LEVELS)}")
    return str(raw)


def alert_ass(level: str, language: str, res_x: int, *, test: bool = False) -> str:
    """ASS events for mpv's ``osd-overlay`` (res_y = 720, res_x as given)."""
    t = TEXT[language if language in TEXT else "he"]
    title = t[level]
    if test:
        title = f"{t['test']}: {title}"
    colour = COLOURS[level]
    w = res_x
    if level == "alert":
        box_h, title_fs, note_y = OSD_HEIGHT, 80, OSD_HEIGHT - 60
        title_y = OSD_HEIGHT // 2
        alpha = "18"
    else:
        box_h, title_fs, note_y = 150, 44, 118
        title_y = 62
        alpha = "20"
    box = f"{{\\an7\\pos(0,0)\\bord0\\shad0\\1c{colour}\\1a&H{alpha}&\\p1}}m 0 0 l {w} 0 {w} {box_h} 0 {box_h}{{\\p0}}"
    style = "\\bord2\\shad0\\1c&HFFFFFF&\\3c&H000000&\\3a&H60&"
    title_ev = f"{{\\an5\\pos({w // 2},{title_y})\\fs{title_fs}\\b1{style}}}{title}"
    note_ev = f"{{\\an5\\pos({w // 2},{note_y})\\fs{28 if level == 'alert' else 22}{style}}}{t['note']}"
    return "\n".join((box, title_ev, note_ev))
