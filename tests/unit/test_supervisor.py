"""Supervisor reliability behaviour, driven tick by tick with a manual clock."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from emberos.config import Config, HealthConfig
from emberos.display import Connector
from emberos.player.fake import FakeBackend
from emberos.scenes.library import SceneLibrary
from emberos.state import StateStore, UserState
from emberos.supervisor import CommandError, PlayerState, Supervisor
from tests.conftest import write_scene

HDMI = Connector(card=1, name="HDMI-A-1", status="connected", modes=("1920x1080",), edid_sha256="a")


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t

    def advance(self, dt: float) -> None:
        self.t += dt


class Harness:
    def __init__(self, tmp_path: Path, health: HealthConfig | None = None) -> None:
        self.clock = Clock()
        self.builtin = tmp_path / "builtin"
        self.user = tmp_path / "user"
        write_scene(self.builtin, "emberos-fallback")
        write_scene(self.builtin, "synthetic-fireplace")
        write_scene(self.user, "rain")
        self.cfg = replace(Config(), health=health or HealthConfig(startup_grace=5, freeze_timeout=10))
        self.backends: list[FakeBackend] = []
        self.displays: list[Connector] = [HDMI]
        self.store = StateStore(tmp_path / "state.json")
        self.sup = Supervisor(
            self.cfg,
            SceneLibrary(self.builtin, self.user),
            self.store,
            self._factory,
            lambda: list(self.displays),
            clock=self.clock,
        )
        self.fail_next_starts = 0
        self.fail_paths: set[Path] = set()

    def _factory(self, output: Connector | None, user: UserState) -> FakeBackend:
        b = FakeBackend(duration=20, clock=self.clock)
        b.fail_start = 1 if self.fail_next_starts > 0 else 0
        self.fail_next_starts = max(0, self.fail_next_starts - 1)
        b.fail_paths = self.fail_paths
        self.backends.append(b)
        return b

    @property
    def backend(self) -> FakeBackend:
        return self.backends[-1]

    async def boot(self) -> None:
        self.sup.user = self.store.load()
        if self.sup.user.active_scene is None:
            self.sup.user.active_scene = self.cfg.scenes.default
        self.sup.library.refresh()
        await self.sup.tick()

    async def run_for(self, seconds: float, step: float = 2.0) -> None:
        elapsed = 0.0
        while elapsed < seconds:
            self.clock.advance(step)
            elapsed += step
            await self.sup.tick()


@pytest.fixture
def h(tmp_path: Path) -> Harness:
    return Harness(tmp_path)


async def test_boot_plays_default_scene(h: Harness) -> None:
    await h.boot()
    assert h.sup.state == PlayerState.PLAYING
    assert h.sup.playing_scene is not None and h.sup.playing_scene.id == "synthetic-fireplace"
    await h.run_for(30)
    assert h.sup.state == PlayerState.PLAYING
    assert h.sup.total_restarts == 0


async def test_dropped_frames_accumulate_across_loops(h: Harness) -> None:
    await h.boot()
    h.backend.drops_per_s = 10
    await h.run_for(50)  # 20 s file: wraps twice, the raw counter resets each time
    total = h.sup.status()["player"]["dropped_frames"]
    assert total >= 450  # raw counter alone would never exceed 200


async def test_crash_is_recovered_with_backoff(h: Harness) -> None:
    await h.boot()
    h.backend.crash()
    await h.run_for(2)
    assert h.sup.state == PlayerState.RECOVERING
    assert h.sup.total_restarts == 1
    await h.run_for(2)
    assert h.sup.state == PlayerState.PLAYING
    assert len(h.backends) == 2


async def test_frozen_playback_detected(h: Harness) -> None:
    await h.boot()
    await h.run_for(6)
    h.backend.freeze()
    await h.run_for(8)
    assert h.sup.total_restarts == 0  # not yet past freeze_timeout
    await h.run_for(6)
    assert h.sup.total_restarts == 1
    assert "frozen" in (h.sup.last_error or "")


async def test_pause_is_not_a_freeze(h: Harness) -> None:
    await h.boot()
    await h.sup.cmd_pause()
    await h.run_for(60)
    assert h.sup.total_restarts == 0
    assert h.sup.state == PlayerState.PAUSED
    await h.sup.cmd_play()
    await h.run_for(4)
    assert h.sup.state == PlayerState.PLAYING


async def test_unresponsive_player(h: Harness) -> None:
    await h.boot()
    h.backend.hang_probe = True
    await h.run_for(2)
    assert h.sup.total_restarts == 1
    assert "not responding" in (h.sup.last_error or "")


async def test_repeated_failures_switch_to_fallback_and_backoff_is_bounded(h: Harness) -> None:
    await h.boot()
    delays = []
    for _ in range(h.cfg.health.max_failures):
        h.backend.crash()
        await h.sup.tick()
        delays.append(h.sup.next_attempt_at - h.clock())
        h.clock.t = h.sup.next_attempt_at
        await h.sup.tick()
    assert delays[:3] == [1.0, 2.0, 4.0]
    assert h.sup.fallback_active
    assert h.sup.playing_scene is not None and h.sup.playing_scene.id == "emberos-fallback"
    # backoff never exceeds the configured maximum
    for _ in range(12):
        h.backend.crash()
        await h.sup.tick()
        assert h.sup.next_attempt_at - h.clock() <= h.cfg.health.backoff_max
        h.clock.t = h.sup.next_attempt_at
        await h.sup.tick()


async def test_stable_playback_resets_failure_counter(h: Harness) -> None:
    await h.boot()
    h.backend.crash()
    await h.run_for(4)
    assert h.sup.consecutive_failures == 1
    await h.run_for(40)
    assert h.sup.consecutive_failures == 0


async def test_unplayable_media_falls_back_immediately(h: Harness) -> None:
    h.fail_paths.add(h.builtin / "synthetic-fireplace" / "video.mp4")
    await h.boot()
    await h.sup.tick()
    assert h.sup.fallback_active
    assert h.sup.playing_scene is not None and h.sup.playing_scene.id == "emberos-fallback"


async def test_missing_scene_uses_default(h: Harness) -> None:
    await h.boot()
    await h.sup.cmd_scene("rain")
    await h.sup.tick()
    assert h.sup.playing_scene is not None and h.sup.playing_scene.id == "rain"
    (h.user / "rain" / "video.mp4").unlink()  # e.g. USB drive removed
    h.backend.crash()
    await h.run_for(2)
    await h.run_for(2)
    assert h.sup.playing_scene is not None and h.sup.playing_scene.id == "synthetic-fireplace"
    assert h.sup.fallback_active
    assert h.sup.desired_scene_id == "rain"


async def test_fallback_retries_desired_scene_later(h: Harness) -> None:
    h.fail_paths.add(h.builtin / "synthetic-fireplace" / "video.mp4")
    await h.boot()
    await h.sup.tick()
    assert h.sup.fallback_active
    h.fail_paths.clear()
    await h.run_for(h.cfg.health.fallback_retry_after + 4)
    assert not h.sup.fallback_active
    assert h.sup.playing_scene is not None and h.sup.playing_scene.id == "synthetic-fireplace"


async def test_no_scene_at_all(tmp_path: Path) -> None:
    h = Harness(tmp_path)
    for sid in ("emberos-fallback", "synthetic-fireplace"):
        (h.builtin / sid / "video.mp4").unlink()
    await h.boot()
    await h.sup.tick()
    assert h.sup.state == PlayerState.NO_SCENE


async def test_waits_for_display_and_recovers_on_hotplug(h: Harness) -> None:
    h.displays = []
    await h.boot()
    assert h.sup.state == PlayerState.WAITING_FOR_DISPLAY
    assert h.backends == []
    h.displays = [HDMI]
    await h.run_for(2)
    assert h.sup.state == PlayerState.PLAYING
    h.displays = []
    await h.run_for(2)
    assert h.sup.state == PlayerState.WAITING_FOR_DISPLAY
    h.displays = [replace(HDMI, edid_sha256="other-tv")]
    await h.run_for(2)
    assert h.sup.state == PlayerState.PLAYING
    assert h.sup.total_restarts == 0  # hotplug is not a failure


async def test_display_swap_restarts_player(h: Harness) -> None:
    await h.boot()
    h.displays = [replace(HDMI, edid_sha256="new-tv")]
    await h.run_for(2)
    await h.run_for(2)
    assert len(h.backends) == 2
    assert h.sup.state == PlayerState.PLAYING


async def test_start_failure_is_retried(h: Harness) -> None:
    h.fail_next_starts = 2
    await h.boot()
    assert h.sup.state == PlayerState.RECOVERING
    await h.run_for(8)
    assert h.sup.state == PlayerState.PLAYING


async def test_volume_mute_scene_persist(h: Harness, tmp_path: Path) -> None:
    await h.boot()
    assert await h.sup.cmd_volume(250) == 100
    assert await h.sup.cmd_volume(35) == 35
    assert await h.sup.cmd_mute("toggle") is True
    await h.sup.cmd_scene("rain")
    assert h.backend.volume == 35 and h.backend.muted
    await h.run_for(4)  # debounce elapsed -> written
    st = StateStore(tmp_path / "state.json").load()
    assert (st.volume, st.muted, st.active_scene) == (35, True, "rain")
    # a new supervisor (reboot) restores the state
    h2 = Harness(tmp_path / "x")
    h2.store = StateStore(tmp_path / "state.json")
    h2.sup.store = h2.store
    await h2.boot()
    assert h2.sup.playing_scene is not None and h2.sup.playing_scene.id == "rain"
    assert h2.backend.volume == 35 and h2.backend.muted


async def test_invalid_commands(h: Harness) -> None:
    await h.boot()
    with pytest.raises(CommandError):
        await h.sup.cmd_scene("../../etc/passwd")
    with pytest.raises(CommandError):
        await h.sup.cmd_volume("10")
    with pytest.raises(CommandError):
        await h.sup.cmd_volume(True)
    with pytest.raises(CommandError):
        await h.sup.cmd_mute("maybe")
    with pytest.raises(CommandError):
        await h.sup.cmd_fit("zoom")


async def test_stop_and_play(h: Harness) -> None:
    await h.boot()
    await h.sup.cmd_stop()
    await h.sup.tick()
    assert h.sup.state == PlayerState.STOPPED
    await h.run_for(60)
    assert h.sup.total_restarts == 0
    await h.sup.cmd_play()
    await h.sup.tick()
    assert h.sup.state == PlayerState.PLAYING


async def test_status_shape(h: Harness) -> None:
    await h.boot()
    await h.run_for(2)
    st = h.sup.status()
    assert st["state"] == "playing"
    assert st["display"]["connector"] == "HDMI-A-1"
    assert st["player"]["hwdec"] == "fake"
    assert st["scene"]["id"] == "synthetic-fireplace"


async def test_overlay_is_validated_and_survives_restart(h: Harness) -> None:
    await h.boot()
    assert await h.sup.cmd_overlay("EmberOS setup: code 123 456") == "EmberOS setup: code 123 456"
    assert h.backend.overlay == "EmberOS setup: code 123 456"
    h.backend.crash()
    await h.run_for(10)
    assert h.sup.state == PlayerState.PLAYING
    assert h.backend.overlay == "EmberOS setup: code 123 456"  # re-applied on the new process
    assert h.sup.status()["overlay"] == "EmberOS setup: code 123 456"
    assert await h.sup.cmd_overlay(None) is None
    assert h.backend.overlay is None
    for bad in (42, "x" * 201, "bad\x07bell"):
        with pytest.raises(CommandError):
            await h.sup.cmd_overlay(bad)


async def test_display_power_reports_capability(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    await h.boot()
    monkeypatch.setattr("emberos.display.cec.shutil.which", lambda _name: None)
    result = await h.sup.cmd_display("standby")
    assert result["supported"] is False and result["sent"] is False
    assert "cec-ctl" in result["message"]
    assert h.sup.status()["display"]["power_control"]["available"] is False
    with pytest.raises(CommandError):
        await h.sup.cmd_display("off")


async def test_system_info(h: Harness) -> None:
    info = await h.sup.cmd_system()
    assert {"temperature_c", "throttled", "memory_mb", "disk", "uptime_s", "load"} <= set(info)
    assert info["memory_mb"]["total"] > 0


async def test_clock_is_drawn_hidden_and_persisted(h: Harness) -> None:
    from datetime import UTC, datetime, timedelta

    now = datetime(2026, 12, 27, 19, 15, 2, tzinfo=UTC)
    h.sup.wall = lambda: now
    await h.boot()
    await h.sup.refresh_clock(now)
    assert h.backend.clock is None  # off by default
    assert h.sup.status()["clock"]["mode"] == "off"

    result = await h.sup.cmd_clock({"mode": "interval", "interval_minutes": 15, "duration_seconds": 10})
    assert result["mode"] == "interval"
    await h.sup.refresh_clock(now)
    assert h.backend.clock is not None and "19:15" in h.backend.clock
    await h.sup.refresh_clock(now + timedelta(seconds=20))
    assert h.backend.clock is None  # outside the window

    with pytest.raises(CommandError):
        await h.sup.cmd_clock({"mode": "sometimes"})
    assert h.sup.clock_settings.mode == "interval"

    await h.sup.cmd_clock({"mode": "always", "position": "bottom-right"})
    await h.sup.cmd_overlay("EmberOS setup: code 123 456")
    await h.sup.refresh_clock(now)
    assert h.backend.clock is not None and "\\an9" in h.backend.clock  # moved up for the caption

    h.backend.crash()
    await h.run_for(10)
    assert h.backend.clock is None  # new process: nothing drawn yet
    await h.sup.refresh_clock(now)
    assert h.backend.clock is not None  # redrawn on the new process

    await h.sup.cmd_stop()
    await h.sup.tick()
    await h.sup.refresh_clock(now)
    assert h.backend.clock is None  # no clock over a stopped player

    h.sup._flush_state(force=True)
    assert h.store.load().clock == h.sup.clock_settings.to_json()


async def test_weather_message_and_effects(h: Harness) -> None:
    from datetime import UTC, datetime, timedelta

    now = datetime(2026, 12, 27, 19, 15, 2, tzinfo=UTC)
    h.sup.wall = lambda: now
    h.sup.fade_step = 0
    await h.boot()
    await h.sup.cmd_clock({"mode": "always", "show_weather": True, "message": "Shabbat shalom", "language": "en"})
    await h.sup.refresh_clock(now)
    assert h.backend.clock is not None and "Shabbat shalom" in h.backend.clock and "Rain" not in h.backend.clock
    w = await h.sup.cmd_weather({"condition": "rainy", "temperature": 17.6, "unit": "°C"})
    assert w is not None and w["condition"] == "rainy"
    assert h.sup.status()["weather"]["temperature"] == 17.6
    await h.sup.refresh_clock(now)
    assert "☂ 18°C Rain" in (h.backend.clock or "")
    with pytest.raises(CommandError):
        await h.sup.cmd_weather({"condition": "volcano"})
    assert await h.sup.cmd_weather(None) is None
    await h.sup.refresh_clock(now)
    assert "Rain" not in (h.backend.clock or "")

    # only a message, no time or date
    await h.sup.cmd_clock({"show_time": False, "show_date": False})
    await h.sup.refresh_clock(now)
    assert h.backend.clock is not None and "19:15" not in h.backend.clock and "Shabbat shalom" in h.backend.clock
    # nothing at all to show: the layer is removed
    await h.sup.cmd_clock({"message": ""})
    await h.sup.refresh_clock(now)
    assert h.backend.clock is None

    # "move": fades out, changes corner, fades in
    await h.sup.cmd_clock({"show_time": True, "effect": "move", "move_minutes": 10, "position": "top-left"})
    await h.sup.refresh_clock(now)
    # corners turn clockwise from top-left every 10 minutes of the day: 19:15 is turn 115, bottom-left
    assert "\\an1" in (h.backend.clock or "")
    h.backend.clock_history.clear()
    later = now + timedelta(minutes=10)
    await h.sup.refresh_clock(later)
    drawn = h.backend.clock_history
    assert None in drawn  # faded out completely before moving
    cut = drawn.index(None)

    def alphas(part: list[str | None]) -> list[int]:
        return [int(c.split("\\1a&H")[1][:2], 16) for c in part if c]

    out, back = alphas(drawn[:cut]), alphas(drawn[cut + 1 :])
    assert len(out) == 5 and out == sorted(out)  # more and more transparent
    assert "\\an1" in (drawn[0] or "")
    assert len(back) == 6 and back == sorted(back, reverse=True)  # then back in the new corner
    alphas_all = back
    assert "\\an7" in (h.backend.clock or "")  # next corner clockwise: top-left
    assert alphas_all[-1] == round(255 * (1 - 0.85))  # back to full opacity

    # "fade": fades when it hides (interval)
    await h.sup.cmd_clock({"mode": "interval", "interval_minutes": 15, "duration_seconds": 10, "effect": "fade"})
    start = datetime(2026, 12, 27, 19, 30, 1, tzinfo=UTC)
    await h.sup.refresh_clock(start)
    h.backend.clock_history.clear()
    await h.sup.refresh_clock(start + timedelta(seconds=20))
    assert len(h.backend.clock_history) == 6 and h.backend.clock_history[-1] is None


async def test_home_front_command_alerts(h: Harness) -> None:
    from datetime import UTC, datetime

    now = datetime(2026, 12, 27, 19, 15, 2, tzinfo=UTC)
    t = [1000.0]
    h.sup.wall = lambda: now
    h.sup.time_now = lambda: t[0]
    await h.boot()
    await h.sup.cmd_clock({"mode": "always"})

    # turned off (the default): an alert from Home Assistant is ignored
    assert (await h.sup.cmd_alert("alert"))["level"] == "ok"
    await h.sup.refresh_alert()
    assert h.backend.alert is None

    # a test from the page works even while turned off, and ends by itself
    await h.sup.cmd_alert("alert", test=True)
    await h.sup.refresh_alert()
    assert h.backend.alert is not None and "בדיקה" in h.backend.alert
    t[0] += 16
    await h.sup.refresh_alert()
    assert h.backend.alert is None

    await h.sup.cmd_alerts({"enabled": True})
    await h.sup.cmd_alert("pre_alert")
    await h.sup.refresh_alert()
    await h.sup.refresh_clock(now)
    assert "התרעה מקדימה" in (h.backend.alert or "") and h.backend.clock is not None  # a band: clock stays
    assert not h.backend.muted

    await h.sup.cmd_alert("alert")
    await h.sup.refresh_alert()
    await h.sup.refresh_clock(now)
    assert "היכנסו למרחב המוגן" in (h.backend.alert or "")
    assert h.backend.muted and not h.sup.user.muted  # muted for the alert, the saved setting is kept
    assert h.backend.clock is None  # the alert covers the screen
    assert h.sup.status()["alert"]["level"] == "alert"

    # the scene reloads during the alert (for example after a crash): still muted
    h.backend.crash()
    await h.run_for(10)
    await h.sup.refresh_alert()
    assert h.backend.muted and h.backend.alert is not None

    await h.sup.cmd_alert("end")
    await h.sup.refresh_alert()
    assert "האירוע הסתיים" in (h.backend.alert or "") and not h.backend.muted
    await h.sup.cmd_alert("ok")  # the repeated "ok" does not cut "end" short
    await h.sup.refresh_alert()
    assert h.backend.alert is not None
    t[0] += 11 * 60
    await h.sup.refresh_alert()
    assert h.backend.alert is None  # "end" shows for a few minutes

    # an alert that is not repeated (Home Assistant gone) does not stay forever
    await h.sup.cmd_alert("alert")
    t[0] += 31 * 60
    await h.sup.refresh_alert()
    assert h.backend.alert is None and not h.backend.muted

    with pytest.raises(CommandError):
        await h.sup.cmd_alert("siren")
    h.sup._flush_state(force=True)
    assert h.store.load().alerts == h.sup.alert_settings.to_json()


async def test_weather_is_kept_across_restarts(h: Harness) -> None:
    await h.boot()
    await h.sup.cmd_weather({"condition": "sunny", "temperature": 25, "unit": "°C"})
    h.sup._flush_state(force=True)
    saved = h.store.load()
    assert saved.weather is not None and saved.weather["condition"] == "sunny" and "received" in saved.weather
