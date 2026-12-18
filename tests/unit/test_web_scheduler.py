from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest

from emberos.web.scheduler import (
    Rule,
    ScheduleError,
    Scheduler,
    active_rule,
    next_change,
    parse_rule,
    parse_schedule,
    rule_active,
)

ALL = (0, 1, 2, 3, 4, 5, 6)


def at(day: int, hhmm: str) -> datetime:
    """2026-12-14 is a Monday (weekday 0)."""
    h, m = map(int, hhmm.split(":"))
    return datetime(2026, 12, 14 + day, h, m, tzinfo=UTC)


def rule(**kw: Any) -> Rule:
    base: dict[str, Any] = {
        "id": "r1",
        "days": [0, 1, 2, 3, 4, 5, 6],
        "start": "23:00",
        "end": "07:00",
        "action": "stop",
    }
    base.update(kw)
    return parse_rule(base)


def test_parse_validation() -> None:
    assert rule().days == ALL
    bad = [
        {"days": []},
        {"days": [7]},
        {"days": [True]},
        {"start": "24:00"},
        {"end": "7:00"},
        {"action": "reboot"},
        {"action": "stop", "scene": "rain"},
        {"action": "play", "scene": "../etc"},
        {"action": "play", "volume": 101},
        {"action": "play", "volume": True},
        {"id": "BAD ID"},
        {"name": "x\ny"},
        {"enabled": "yes"},
    ]
    for b in bad:
        with pytest.raises(ScheduleError):
            rule(**b)
    assert parse_rule({"days": [1], "start": "08:00", "end": "09:00", "action": "play"}).id  # id generated
    with pytest.raises(ScheduleError):
        parse_schedule({"enabled": True, "rules": [rule().to_json(), rule().to_json()]})
    with pytest.raises(ScheduleError):
        parse_schedule({"enabled": True, "rules": [rule(id=f"r{i}").to_json() for i in range(33)]})


def test_overnight_window_uses_start_day() -> None:
    r = rule(days=[4])  # Friday 23:00 -> Saturday 07:00
    assert not rule_active(r, at(4, "22:59"))
    assert rule_active(r, at(4, "23:00"))
    assert rule_active(r, at(5, "06:59"))
    assert not rule_active(r, at(5, "07:00"))
    assert not rule_active(r, at(5, "23:30"))  # Saturday night is not in the rule
    assert not rule_active(r, at(4, "06:00"))  # Friday morning belongs to Thursday's window


def test_same_day_window_and_whole_day() -> None:
    r = rule(start="08:00", end="09:30", days=[0])
    assert rule_active(r, at(0, "08:00")) and rule_active(r, at(0, "09:29"))
    assert not rule_active(r, at(0, "09:30")) and not rule_active(r, at(1, "08:30"))
    whole = rule(start="00:00", end="00:00", days=[6])
    assert rule_active(whole, at(6, "00:00")) and rule_active(whole, at(6, "23:59"))
    assert not rule_active(whole, at(0, "00:00"))
    assert not rule_active(rule(enabled=False), at(0, "23:30"))


def test_last_rule_wins_and_next_change() -> None:
    night = rule(id="night", action="standby")
    movie = rule(id="movie", start="22:00", end="23:30", action="play", scene="rain", days=[5])
    rules = [night, movie]
    assert active_rule(rules, at(5, "23:15")) == movie
    assert active_rule(rules, at(5, "23:45")) == night
    assert active_rule(rules, at(5, "21:00")) is None
    t, nxt = next_change(rules, at(5, "21:00")) or (None, None)
    assert t == at(5, "22:00") and nxt == movie
    t, nxt = next_change(rules, at(6, "06:00")) or (None, None)
    assert t == at(6, "07:00") and nxt is None
    assert next_change([], at(0, "12:00")) is None


def test_dst_wall_clock() -> None:
    """Evaluation uses local wall-clock fields, so a DST jump does not shift windows."""
    tz = timezone(timedelta(hours=3))  # after a spring-forward jump
    r = rule(start="02:30", end="03:30", days=[6])
    assert rule_active(r, datetime(2026, 12, 20, 3, 0, tzinfo=tz))
    assert not rule_active(r, datetime(2026, 12, 20, 3, 30, tzinfo=tz))


class Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.fail = False

    async def __call__(self, cmd: str, args: dict[str, Any] | None) -> Any:
        if self.fail:
            raise OSError("player restarting")
        self.calls.append((cmd, args))
        return None


async def test_scheduler_edges_and_resume() -> None:
    rules = [rule(id="night", action="standby")]
    enabled = [True]
    store: dict[str, Any] = {}
    now = [at(0, "22:00")]
    rec = Recorder()
    sch = Scheduler(
        load=lambda: (enabled[0], rules),
        call=rec,
        state_get=lambda: dict(store),
        state_set=lambda v: (store.clear(), store.update(v)),
        now=lambda: now[0],
    )
    await sch.tick()
    assert rec.calls == []  # nothing active, nothing to undo
    now[0] = at(0, "23:00")
    await sch.tick()
    assert rec.calls == [("stop", None), ("display", {"power": "standby"})]
    rec.calls.clear()
    await sch.tick()  # edge-triggered: no repeat while the same rule is active
    assert rec.calls == []
    now[0] = at(1, "07:00")
    rec.fail = True
    await sch.tick()
    assert sch.last_error and store["action"] == "standby"  # retried next tick
    rec.fail = False
    await sch.tick()
    assert rec.calls == [("display", {"power": "on"}), ("play", None)]
    assert sch.last_error is None


async def test_scheduler_play_rule_and_edit() -> None:
    rules = [rule(id="eve", start="18:00", end="22:00", action="play", scene="rain", volume=30)]
    store: dict[str, Any] = {}
    rec = Recorder()
    sch = Scheduler(
        load=lambda: (True, rules),
        call=rec,
        state_get=lambda: dict(store),
        state_set=lambda v: (store.clear(), store.update(v)),
        now=lambda: at(2, "19:00"),
    )
    await sch.tick()
    assert rec.calls == [("volume", {"volume": 30}), ("scene", {"id": "rain"}), ("play", None)]
    rec.calls.clear()
    rules[0] = rule(id="eve", start="18:00", end="22:00", action="play", scene="rain", volume=40)
    await sch.tick()  # edited rule counts as a change
    assert ("volume", {"volume": 40}) in rec.calls
