"""On-screen clock: settings validation, timing and drawing text."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from emberos import clock as C
from emberos.clock import (
    MARGIN,
    OSD_HEIGHT,
    ClockError,
    ClockSettings,
    clock_ass,
    clock_lines,
    effective_position,
    parse_clock,
    seconds_until_change,
    visible,
)
from emberos.player.mpv import osd_res_x

TZ = timezone(timedelta(hours=2))
SUNDAY = datetime(2026, 12, 27, 19, 5, 30, tzinfo=TZ)


def test_defaults_are_off() -> None:
    s = ClockSettings()
    assert s.mode == "off"
    assert not visible(s, SUNDAY)


def test_partial_update_merges_onto_base() -> None:
    base = parse_clock({"mode": "always", "position": "bottom-left"})
    s = parse_clock({"size": "large"}, base)
    assert (s.mode, s.position, s.size) == ("always", "bottom-left", "large")


@pytest.mark.parametrize(
    "raw",
    [
        [],
        {"mode": "sometimes"},
        {"position": "middle"},
        {"size": "huge"},
        {"language": "fr"},
        {"show_date": "yes"},
        {"hour24": 1},
        {"interval_minutes": 0},
        {"interval_minutes": True},
        {"interval_minutes": 721},
        {"duration_seconds": 2},
        {"opacity": 5},
        {"opacity": 100.0},
        {"color": "red"},
        {"interval_minutes": 1, "duration_seconds": 60},  # never hidden
    ],
)
def test_invalid_settings_are_refused(raw: object) -> None:
    with pytest.raises(ClockError):
        parse_clock(raw)


def test_interval_is_aligned_to_the_wall_clock() -> None:
    s = parse_clock({"mode": "interval", "interval_minutes": 15, "duration_seconds": 10})
    at = datetime(2026, 12, 27, 19, 15, 0, tzinfo=TZ)
    assert visible(s, at)
    assert visible(s, at + timedelta(seconds=9.9))
    assert not visible(s, at + timedelta(seconds=10))
    assert not visible(s, at - timedelta(seconds=1))
    assert seconds_until_change(s, at + timedelta(seconds=4)) == pytest.approx(6)
    # hidden: wakes at the next window, but at least once a minute
    assert seconds_until_change(s, at + timedelta(minutes=14, seconds=50)) == pytest.approx(10)
    assert seconds_until_change(s, at + timedelta(minutes=2)) == pytest.approx(60)


def test_always_redraws_at_each_minute() -> None:
    s = parse_clock({"mode": "always"})
    assert visible(s, SUNDAY)
    assert seconds_until_change(s, SUNDAY) == pytest.approx(30)


def test_text_in_english_and_hebrew() -> None:
    assert clock_lines(parse_clock({"mode": "always"}), SUNDAY) == ["19:05", "Sunday, 27 December"]
    s = parse_clock({"mode": "always", "hour24": False, "show_date": False})
    assert clock_lines(s, SUNDAY) == ["7:05 PM"]
    assert clock_lines(s, SUNDAY.replace(hour=0)) == ["12:05 AM"]
    he = parse_clock({"mode": "always", "language": "he"})
    assert clock_lines(he, SUNDAY) == ["19:05", "יום ראשון, 27 בדצמבר"]
    he12 = parse_clock({"mode": "always", "language": "he", "hour24": False})
    assert clock_lines(he12, SUNDAY.replace(hour=9))[0] == "9:05 לפנה״צ"


def test_drawing_positions_and_opacity() -> None:
    s = parse_clock({"mode": "interval", "position": "bottom-left", "opacity": 100, "size": "small"})
    ass = clock_ass(s, SUNDAY, 1280)
    assert ass.startswith("{\\an1\\pos(" + f"{MARGIN},{OSD_HEIGHT - MARGIN})")
    assert "\\1a&H00&" in ass and "\\fs36" in ass
    s = parse_clock({"mode": "interval", "position": "top-right", "opacity": 20})
    ass = clock_ass(s, SUNDAY, 1706)
    assert ass.startswith("{\\an9\\pos(" + f"{1706 - MARGIN},{MARGIN})")
    assert "\\1a&HCC&" in ass
    assert ass.count("{") == 2  # the style block and the smaller date line, nothing from the text


def test_always_mode_moves_against_burn_in() -> None:
    s = parse_clock({"mode": "always", "position": "top-left"})
    spots = {clock_ass(s, SUNDAY + timedelta(minutes=m), 1280).split("}")[0] for m in range(10)}
    assert len(spots) > 5
    for spot in spots:
        x, y = spot.split("\\pos(")[1].rstrip(")").split(",")[:2]
        y = y.split(")")[0]
        assert MARGIN <= int(x) <= MARGIN + 12 and MARGIN <= int(y) <= MARGIN + 12


def test_clock_steps_aside_for_the_setup_caption() -> None:
    s = parse_clock({"position": "bottom-right"})
    assert effective_position(s, caption_shown=True) == "top-right"
    assert effective_position(s, caption_shown=False) == "bottom-right"
    assert effective_position(parse_clock({"position": "top-left"}), caption_shown=True) == "top-left"


def test_osd_width_follows_the_screen() -> None:
    assert osd_res_x({"w": 1920, "h": 1080}) == 1280
    assert osd_res_x({"w": 3440, "h": 1440}) == 1720
    assert osd_res_x({"w": 0, "h": 0}) == 1280
    assert osd_res_x(None) == 1280


def test_message_is_one_clean_line() -> None:
    s = C.parse_clock({"message": "  Happy\nbirthday\tNoa  "})
    assert s.message == "Happy birthday Noa"
    for bad in ("x" * 81, 5, "bell\x07", "c1\x9b"):
        with pytest.raises(C.ClockError):
            C.parse_clock({"message": bad})
    with pytest.raises(C.ClockError):
        C.parse_clock({"effect": "spin"})
    with pytest.raises(C.ClockError):
        C.parse_clock({"move_minutes": 0})


def test_weather_from_home_assistant() -> None:
    w = C.parse_weather({"condition": "pouring", "temperature": "21.4", "unit": "°C"}, received=1000.0)
    assert w.temperature == 21.4 and w.unit == "°C"
    assert C.weather_line(w, "en", 1000.0) == "☔ 21°C Heavy rain"
    assert C.weather_line(w, "he", 1000.0) == "☔ 21°C גשם חזק"
    assert C.weather_line(w, "en", 1000.0 + C.WEATHER_MAX_AGE + 1) is None  # too old to show
    assert C.parse_weather({"condition": "sunny", "temperature": None, "unit": "F"}, 0).unit == "°F"
    assert C.weather_line(C.parse_weather({"condition": "sunny"}, 0), "en", 0) == "☀ Sunny"
    for bad in (
        {"condition": "volcano"},
        {"condition": "sunny", "temperature": "warm"},
        {"condition": "sunny", "temperature": 500},
        {"condition": "sunny", "temperature": True},
        {"condition": "sunny", "unit": "K"},
        {"condition": "sunny", "extra": 1},
        "sunny",
    ):
        with pytest.raises(C.ClockError):
            C.parse_weather(bad, 0)


def test_info_lines_and_drawing() -> None:
    now = datetime(2026, 12, 27, 19, 5)
    s = C.parse_clock({"mode": "always", "show_weather": True, "message": "{\\b1}hi"})
    lines = C.info_lines(s, now, "☂ 18° Rain")
    assert [t for t, _ in lines] == ["19:05", "Sunday, 27 December", "☂ 18° Rain", "{\\b1}hi"]
    ass = C.clock_ass(s, now, 1280, weather="☂ 18° Rain")
    assert "(/b1)hi" in ass and "{\\b1}" not in ass  # no ASS override from the message
    assert ass.count("\\N") == 3
    assert C.clock_ass(C.parse_clock({"show_time": False, "show_date": False}), now, 1280) == ""
    # weather is only drawn when turned on
    assert "Rain" not in C.clock_ass(C.parse_clock({"mode": "always"}), now, 1280, weather="☂ 18° Rain")
    # fade scales the opacity: 0 is fully transparent
    assert "\\1a&HFF&" in C.clock_ass(s, now, 1280, fade=0.0)


def test_move_effect_turns_through_the_corners() -> None:
    s = C.parse_clock({"mode": "always", "effect": "move", "move_minutes": 10, "position": "top-left"})
    corners = [C.effective_position(s, False, datetime(2026, 12, 27, 0, m)) for m in (0, 10, 20, 30, 40)]
    assert corners == ["top-left", "top-right", "bottom-right", "bottom-left", "top-left"]
    assert C.effective_position(s, True, datetime(2026, 12, 27, 0, 20)) == "top-right"  # caption bottom right
    i = C.parse_clock({"mode": "interval", "interval_minutes": 15, "duration_seconds": 10, "effect": "move"})
    assert C.effective_position(i, False, datetime(2026, 12, 27, 0, 15, 3)) == "bottom-right"
    assert C.effective_position(C.parse_clock({"mode": "always"}), False, datetime(2026, 12, 27, 0, 10)) == "top-right"
