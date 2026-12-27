"""Settings backup files are untrusted input: strict schema, no paths, no secrets."""

from __future__ import annotations

from typing import Any

import pytest

from emberos.web.backup import FORMAT, BackupError, build_backup, parse_backup

RULE = {"id": "r1", "name": "Evening", "days": [0, 1], "start": "18:00", "end": "23:00", "action": "play"}


def _good() -> dict[str, Any]:
    return build_backup(
        {"enabled": True, "rules": [RULE]},
        {"volume": 40, "muted": False, "video_fit": "fill", "active_scene": "rain", "paused": True},
        {"hostname": "living-room", "timezone": "Asia/Jerusalem", "devices": [{"secret": 1}]},
    )


def test_round_trip() -> None:
    data = _good()
    assert data["format"] == FORMAT
    assert set(data["device"]) == {"hostname", "timezone"}  # nothing else from the helper
    assert "paused" not in data["player"]
    plan = parse_backup(data)
    assert plan.schedule is not None and plan.schedule[0] and plan.schedule[1][0].id == "r1"
    assert plan.player == {"volume": 40, "muted": False, "fit": "fill", "scene": "rain"}
    assert plan.device == {"hostname": "living-room", "timezone": "Asia/Jerusalem"}


def test_clock_round_trip() -> None:
    clock = {"mode": "interval", "interval_minutes": 30, "duration_seconds": 20, "language": "he"}
    data = build_backup({"enabled": False, "rules": []}, {"volume": 40, "muted": False, "clock": clock}, None)
    plan = parse_backup(data)
    assert plan.player["clock"]["interval_minutes"] == 30
    assert plan.player["clock"]["position"] == "top-right"  # missing keys get defaults


def test_without_player_or_device() -> None:
    data = build_backup({"enabled": False, "rules": []}, None, None)
    plan = parse_backup(data)
    assert plan.player == {} and plan.device == {}


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.update(format="something.else"),
        lambda d: d.update(format_version=2),
        lambda d: d.update(format_version=True),
        lambda d: d.update(password_hash="scrypt$..."),  # unknown key
        lambda d: d["player"].update(script="/tmp/x.lua"),
        lambda d: d["player"].update(volume=101),
        lambda d: d["player"].update(volume=True),
        lambda d: d["player"].update(muted="yes"),
        lambda d: d["player"].update(fit="zoom"),
        lambda d: d["player"].update(scene="../../etc"),
        lambda d: d["device"].update(hostname="Bad Name"),
        lambda d: d["device"].update(hostname="x" * 64),
        lambda d: d["device"].update(timezone="../../../etc/shadow"),
        lambda d: d["device"].update(timezone="/etc/shadow"),
        lambda d: d["device"].update(wifi_password="hunter22"),
        lambda d: d["schedule"]["rules"].append({**RULE, "action": "rm -rf"}),
        lambda d: d.update(created="x" * 100),
        lambda d: d.update(schedule=[]),
        lambda d: d.update(player=[]),
        lambda d: d["player"].update(clock={"mode": "always", "font": "/etc/passwd"}),
        lambda d: d["player"].update(clock={"opacity": 1000}),
        lambda d: d["player"].update(clock="always"),
    ],
)
def test_rejects(mutate: Any) -> None:
    data = _good()
    mutate(data)
    with pytest.raises(BackupError):
        parse_backup(data)


def test_rejects_non_object() -> None:
    for raw in ([], "x", None, 3):
        with pytest.raises(BackupError):
            parse_backup(raw)
