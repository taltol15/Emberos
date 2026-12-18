"""Weekly schedule: time windows that play a scene, stop, or put the TV in standby.

Semantics
- A rule is active on its weekdays from ``start`` to ``end`` (local wall-clock
  time). ``end`` earlier than ``start`` means the window runs past midnight
  into the next day; ``start == end`` means the whole day.
- When several rules are active, the one listed last wins.
- The schedule is edge-triggered: actions are applied only when the active
  rule changes. Manual changes made in between are kept until the next change.
- When a ``stop``/``standby`` window ends and no other rule takes over,
  playback resumes (and the TV is woken after ``standby``).
- Local time comes from the system time zone, so DST changes are handled by
  re-evaluating wall-clock time every tick; a window whose start falls in a
  skipped hour starts at the first minute after the jump.
"""

from __future__ import annotations

import asyncio
import logging
import re
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any

from ..config import SCENE_ID_RE

log = logging.getLogger(__name__)

ACTIONS = ("play", "stop", "standby")
MAX_RULES = 32
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_RULE_ID_RE = re.compile(r"^[a-z0-9]{1,16}$")


class ScheduleError(ValueError):
    pass


@dataclass(frozen=True)
class Rule:
    id: str
    name: str
    days: tuple[int, ...]  # 0 = Monday ... 6 = Sunday
    start: str  # "HH:MM"
    end: str
    action: str
    scene: str | None = None
    volume: int | None = None
    enabled: bool = True

    def to_json(self) -> dict[str, Any]:
        d = asdict(self)
        d["days"] = list(self.days)
        return d


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def parse_rule(raw: Any) -> Rule:
    if not isinstance(raw, dict):
        raise ScheduleError("rule must be an object")
    rid = raw.get("id") or secrets.token_hex(4)
    if not isinstance(rid, str) or not _RULE_ID_RE.match(rid):
        raise ScheduleError("invalid rule id")
    name = raw.get("name", "")
    if not isinstance(name, str) or len(name) > 60 or any(ord(c) < 32 for c in name):
        raise ScheduleError("invalid rule name")
    days = raw.get("days")
    if (
        not isinstance(days, list)
        or not days
        or not all(isinstance(d, int) and not isinstance(d, bool) and 0 <= d <= 6 for d in days)
    ):
        raise ScheduleError("days must be a non-empty list of 0-6 (Monday=0)")
    start, end = raw.get("start"), raw.get("end")
    if not isinstance(start, str) or not _TIME_RE.match(start) or not isinstance(end, str) or not _TIME_RE.match(end):
        raise ScheduleError("start and end must be HH:MM")
    action = raw.get("action")
    if action not in ACTIONS:
        raise ScheduleError(f"action must be one of {', '.join(ACTIONS)}")
    scene = raw.get("scene")
    if scene is not None and (action != "play" or not isinstance(scene, str) or not SCENE_ID_RE.match(scene)):
        raise ScheduleError("scene is only valid for play rules and must be a scene id")
    volume = raw.get("volume")
    if volume is not None and (
        action != "play" or isinstance(volume, bool) or not isinstance(volume, int) or not 0 <= volume <= 100
    ):
        raise ScheduleError("volume is only valid for play rules and must be 0-100")
    enabled = raw.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ScheduleError("enabled must be a boolean")
    return Rule(rid, name, tuple(sorted(set(days))), start, end, action, scene, volume, enabled)


def parse_schedule(raw: Any) -> tuple[bool, list[Rule]]:
    if not isinstance(raw, dict):
        raise ScheduleError("schedule must be an object")
    enabled = raw.get("enabled", False)
    rules_raw = raw.get("rules", [])
    if not isinstance(enabled, bool) or not isinstance(rules_raw, list) or len(rules_raw) > MAX_RULES:
        raise ScheduleError(f"schedule needs 'enabled' (bool) and at most {MAX_RULES} rules")
    rules = [parse_rule(r) for r in rules_raw]
    if len({r.id for r in rules}) != len(rules):
        raise ScheduleError("duplicate rule id")
    return enabled, rules


def rule_active(rule: Rule, now: datetime) -> bool:
    if not rule.enabled:
        return False
    t = now.hour * 60 + now.minute
    s, e = _minutes(rule.start), _minutes(rule.end)
    today = now.weekday()
    yesterday = (today - 1) % 7
    if s == e:
        return today in rule.days
    if s < e:
        return today in rule.days and s <= t < e
    return (today in rule.days and t >= s) or (yesterday in rule.days and t < e)


def active_rule(rules: list[Rule], now: datetime) -> Rule | None:
    found = None
    for rule in rules:
        if rule_active(rule, now):
            found = rule
    return found


def next_change(rules: list[Rule], now: datetime, horizon_days: int = 8) -> tuple[datetime, Rule | None] | None:
    """First minute after ``now`` at which the active rule differs (None if never)."""
    current = active_rule(rules, now)
    t = now.replace(second=0, microsecond=0)
    for _ in range(horizon_days * 1440):
        t += timedelta(minutes=1)
        r = active_rule(rules, t)
        if (r.id if r else None) != (current.id if current else None):
            return t, r
    return None


Call = Callable[[str, dict[str, Any] | None], Awaitable[Any]]


class Scheduler:
    """Applies the schedule through the player control client."""

    def __init__(
        self,
        load: Callable[[], tuple[bool, list[Rule]]],
        call: Call,
        state_get: Callable[[], dict[str, Any]],
        state_set: Callable[[dict[str, Any]], None],
        now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
        interval: float = 20.0,
    ) -> None:
        self._load = load
        self._call = call
        self._state_get = state_get
        self._state_set = state_set
        self._now = now
        self.interval = interval
        self.last_error: str | None = None

    async def apply(self, rule: Rule | None, previous_action: str | None) -> None:
        if rule is None:
            if previous_action in ("stop", "standby"):
                if previous_action == "standby":
                    await self._call("display", {"power": "on"})
                await self._call("play", None)
            return
        if rule.action == "play":
            if previous_action == "standby":
                await self._call("display", {"power": "on"})
            if rule.volume is not None:
                await self._call("volume", {"volume": rule.volume})
            if rule.scene:
                await self._call("scene", {"id": rule.scene})
            await self._call("play", None)
        elif rule.action == "stop":
            await self._call("stop", None)
        elif rule.action == "standby":
            await self._call("stop", None)
            await self._call("display", {"power": "standby"})

    async def tick(self) -> None:
        enabled, rules = self._load()
        state = self._state_get()
        current = active_rule(rules, self._now()) if enabled else None
        # an edited rule (same id, other action/scene/volume) counts as a change
        key = f"{current.id}:{current.action}:{current.scene}:{current.volume}" if current else None
        if key == state.get("rule"):
            return
        previous_action = state.get("action")
        log.info("schedule: %s -> %s", state.get("rule"), key)
        try:
            await self.apply(current, previous_action)
        except Exception as exc:  # the player may be restarting; retry next tick
            self.last_error = f"{type(exc).__name__}: {exc}"
            log.warning("schedule action failed: %s", self.last_error)
            return
        self.last_error = None
        self._state_set({"rule": key, "action": current.action if current else None})

    async def run(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:
                log.exception("scheduler tick failed")
            await asyncio.sleep(self.interval)
