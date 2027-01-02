"""Playback supervisor.

Owns the player backend and keeps the screen showing a scene:

* starts the player and loads the desired scene,
* verifies *progress* (a running process is not proof of playback),
* restarts the player with bounded exponential backoff,
* switches to the fallback scene after repeated failures or missing media,
* waits for a display and restarts the player on HDMI hotplug,
* persists user state (volume, mute, scene) with debounced writes,
* pets the systemd watchdog only while its own loop is alive.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
from collections import deque
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
from enum import StrEnum
from typing import Any

from . import __version__
from . import alerts as haalerts
from . import clock as wallclock
from .config import VIDEO_FITS, Config
from .display import Connector, cec, display_signature, select_output
from .player.base import DropCounter, MediaSpec, PlaybackProbe, PlayerBackend, PlayerError
from .scenes.library import SceneLibrary
from .scenes.manifest import Scene
from .state import StateStore, UserState

log = logging.getLogger(__name__)

SAVE_DEBOUNCE = 2.0

BackendFactory = Callable[[Connector | None, UserState], PlayerBackend]
DisplayProbe = Callable[[], list[Connector]]


def local_now() -> datetime:
    """Local time; re-reads the time zone so a change made from the web page applies at once."""
    time.tzset()
    return datetime.now().astimezone()


class PlayerState(StrEnum):
    STARTING = "starting"
    PLAYING = "playing"
    PAUSED = "paused"
    STOPPED = "stopped"
    RECOVERING = "recovering"
    WAITING_FOR_DISPLAY = "waiting_for_display"
    NO_SCENE = "no_scene"


MAX_OVERLAY_CHARS = 200


class CommandError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class Supervisor:
    def __init__(
        self,
        cfg: Config,
        library: SceneLibrary,
        store: StateStore,
        backend_factory: BackendFactory,
        display_probe: DisplayProbe,
        *,
        clock: Callable[[], float] = time.monotonic,
        notify: Callable[[str], bool] | None = None,
        wall: Callable[[], datetime] = local_now,
    ) -> None:
        self.cfg = cfg
        self.h = cfg.health
        self.library = library
        self.store = store
        self.backend_factory = backend_factory
        self.display_probe = display_probe
        self.clock = clock
        self.wall = wall
        self.notify = notify or (lambda _msg: False)

        self.user = UserState(volume=cfg.audio.default_volume)
        self.backend: PlayerBackend | None = None
        self.state = PlayerState.STARTING
        self.playing_scene: Scene | None = None
        self.fallback_active = False
        self.fallback_reason: str | None = None
        self.fallback_since = 0.0
        self._substitute: str | None = None
        self.failures: deque[float] = deque()
        self.consecutive_failures = 0
        self.total_restarts = 0
        self.next_attempt_at = 0.0
        self.healthy_since: float | None = None
        self.loaded_at = 0.0
        self.last_pos: float | None = None
        self.last_progress_at = 0.0
        self.last_probe: PlaybackProbe | None = None
        self.vo_drops = DropCounter()
        self.dec_drops = DropCounter()
        self.last_error: str | None = None
        self.output: Connector | None = None
        self.display_sig: Any = None
        self.warnings: set[str] = set()
        self.events: deque[dict[str, Any]] = deque(maxlen=50)
        self._reload_needed = False
        self._save_due: float | None = None
        self._lock = asyncio.Lock()
        self._wake = asyncio.Event()
        self._stopping = False
        self.overlay_text: str | None = None
        self._clock_wake = asyncio.Event()
        self._clock_drawn: Any = None  # what the clock layer shows now, None = nothing
        self._clock_backend: PlayerBackend | None = None
        self._clock_render: Callable[[float], Callable[[int], str]] | None = None  # current drawing, by fade
        self._clock_position: str | None = None
        self.fade_step = 0.08  # seconds between the steps of a fade
        self.weather: wallclock.Weather | None = None  # from Home Assistant
        self.time_now: Callable[[], float] = time.time
        # Home Front Command alert (from Home Assistant), see alerts.py
        self.alert_level = "ok"
        self.alert_at = 0.0  # time_now() when the level was last sent
        self.alert_test = False
        self._alert_drawn: Any = None
        self._alert_backend: PlayerBackend | None = None
        self._alert_muted = False
        self._bg: set[asyncio.Task[Any]] = set()
        self.last_power_request: dict[str, Any] | None = None

    # -- helpers -----------------------------------------------------------

    def _event(self, kind: str, message: str) -> None:
        self.events.append({"t": round(time.time(), 1), "kind": kind, "message": message})

    def _mark_dirty(self) -> None:
        self._save_due = self.clock() + SAVE_DEBOUNCE

    def _flush_state(self, force: bool = False) -> None:
        if self._save_due is None or (not force and self.clock() < self._save_due):
            return
        self._save_due = None
        try:
            self.store.save(self.user)
        except OSError as exc:
            log.error("cannot persist state: %s", exc)
            self.warnings.add("state_not_persisted")

    def wake(self) -> None:
        self._wake.set()

    @property
    def desired_scene_id(self) -> str:
        return self.user.active_scene or self.cfg.scenes.default

    def _resolve_scene(self) -> Scene | None:
        desired = self.desired_scene_id
        if not self.fallback_active:
            scene = self.library.revalidate(desired)
            if scene is not None:
                return scene
            self._enter_fallback(f"scene {desired!r} unavailable")
            # A missing (not failing) scene: prefer the configured default.
            if self.cfg.scenes.default != desired:
                self._substitute = self.cfg.scenes.default
        if self._substitute is not None:
            scene = self.library.revalidate(self._substitute)
            if scene is not None:
                return scene
            self._substitute = None
        scene = self.library.revalidate(self.cfg.scenes.fallback)
        if scene is None:
            self.library.refresh()
            scene = self.library.get(self.cfg.scenes.fallback)
        return scene

    def _enter_fallback(self, reason: str) -> None:
        if not self.fallback_active:
            log.warning("using fallback: %s", reason)
            self._event("fallback", reason)
        self.fallback_active = True
        self.fallback_reason = reason
        self.fallback_since = self.clock()
        self._substitute = None
        self.failures.clear()

    def _leave_fallback(self) -> None:
        self.fallback_active = False
        self.fallback_reason = None
        self._substitute = None
        self.failures.clear()
        self.consecutive_failures = 0
        self.next_attempt_at = 0.0

    async def _kill(self) -> None:
        backend, self.backend = self.backend, None
        self.playing_scene = None
        self.last_probe = None
        if backend is not None:
            try:
                await backend.terminate()
            except Exception:  # pragma: no cover - defensive
                log.exception("error while terminating player")

    async def _fail(self, reason: str) -> None:
        now = self.clock()
        log.error("player failure: %s", reason)
        self.last_error = reason
        self._event("failure", reason)
        self.failures.append(now)
        while self.failures and now - self.failures[0] > self.h.failure_window:
            self.failures.popleft()
        self.consecutive_failures += 1
        self.total_restarts += 1
        backoff = min(self.h.backoff_initial * 2 ** (self.consecutive_failures - 1), self.h.backoff_max)
        self.next_attempt_at = now + backoff
        self.healthy_since = None
        await self._kill()
        self.state = PlayerState.RECOVERING
        if len(self.failures) >= self.h.max_failures and not self.fallback_active:
            self._enter_fallback(f"{len(self.failures)} failures within {self.h.failure_window:.0f}s: {reason}")
            self.next_attempt_at = now + self.h.backoff_initial

    # -- main loop ---------------------------------------------------------

    async def run(self) -> None:
        self.user = self.store.load()
        if self.user.weather is not None:
            with contextlib.suppress(wallclock.ClockError):
                self.weather = wallclock.weather_from_state(self.user.weather)
        if self.user.active_scene is None:
            self.user.active_scene = self.cfg.scenes.default
        self.library.refresh()
        self._event("start", f"EmberOS {__version__} supervisor started")
        first = True
        clock_task = asyncio.create_task(self._clock_loop())
        try:
            while not self._stopping:
                try:
                    async with self._lock:
                        await self.tick()
                except Exception:
                    # The supervisor must never die because of one bad tick.
                    log.exception("unexpected supervisor error")
                    await self._kill()
                    self.next_attempt_at = self.clock() + self.h.backoff_max
                if first:
                    self.notify("READY=1")
                    first = False
                self.notify("WATCHDOG=1")
                self.notify(f"STATUS={self.state.value}")
                try:
                    await asyncio.wait_for(self._wake.wait(), timeout=self.h.check_interval)
                except TimeoutError:
                    pass
                self._wake.clear()
        finally:
            clock_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await clock_task
            self._flush_state(force=True)
            await self._kill()

    def request_stop(self) -> None:
        self._stopping = True
        self._wake.set()
        self._clock_wake.set()

    # -- on-screen clock ---------------------------------------------------

    @property
    def clock_settings(self) -> wallclock.ClockSettings:
        if self.user.clock is None:
            return wallclock.ClockSettings()
        try:
            return wallclock.parse_clock(self.user.clock)
        except wallclock.ClockError:
            return wallclock.ClockSettings()

    async def _clock_loop(self) -> None:
        while not self._stopping:
            now = self.wall()
            try:
                await self.refresh_alert()
            except Exception:
                log.exception("cannot draw the alert")
            try:
                await self.refresh_clock(now)
            except Exception:
                log.exception("cannot draw the clock")
            wait = min(wallclock.seconds_until_change(self.clock_settings, now), self._alert_remaining())
            try:
                await asyncio.wait_for(self._clock_wake.wait(), timeout=wait + 0.05)
            except TimeoutError:
                pass
            self._clock_wake.clear()

    async def refresh_clock(self, now: datetime | None = None) -> None:
        """Draw, update or remove the info layer so it matches the settings and the time."""
        now = now or self.wall()
        s = self.clock_settings
        backend = self.backend
        if backend is None or not backend.is_running():
            self._clock_drawn, self._clock_backend, self._clock_render, self._clock_position = None, None, None, None
            return
        caption = bool(self.overlay_text)
        weather = wallclock.weather_line(self.weather, s.language, time.time()) if s.show_weather else None
        show = (
            self.state in (PlayerState.PLAYING, PlayerState.PAUSED)
            and self.active_alert() != "alert"  # the alert covers the whole screen
            and wallclock.visible(s, now)
            and bool(wallclock.info_lines(s, now, weather))
        )
        position = wallclock.effective_position(s, caption, now)
        want: Any = (s, now.replace(second=0, microsecond=0), caption, weather) if show else None
        if backend is self._clock_backend and want == self._clock_drawn:
            return

        def render_at(fade: float) -> Callable[[int], str]:
            return lambda res_x: wallclock.clock_ass(s, now, res_x, caption_shown=caption, weather=weather, fade=fade)

        same_backend = backend is self._clock_backend
        moved = show and same_backend and self._clock_position not in (None, position)
        faded_out = False
        if s.effect != "none" and same_backend and self._clock_render is not None and (moved or not show):
            faded_out = await self._fade(backend, self._clock_render, fade_in=False)
        if show and s.effect != "none" and (moved or not same_backend or self._clock_render is None):
            ok = await self._fade(backend, render_at, fade_in=True)
        elif not show and faded_out:
            ok = True  # the fade already removed it
        else:
            ok = await self._set_clock(backend, render_at(1.0) if show else None)
        if ok:
            self._clock_drawn, self._clock_backend = want, backend
            self._clock_render = render_at if show else None
            self._clock_position = position if show else None

    async def _set_clock(self, backend: PlayerBackend, render: Callable[[int], str] | None) -> bool:
        async with self._lock:
            if self.backend is not backend:
                return False
            try:
                await backend.set_clock(render)
            except PlayerError as exc:
                log.warning("cannot draw the clock: %s", exc)
                return False
        return True

    async def _fade(
        self, backend: PlayerBackend, render_at: Callable[[float], Callable[[int], str]], *, fade_in: bool
    ) -> bool:
        steps = 6
        for i in range(1, steps + 1):
            level = i / steps if fade_in else 1 - i / steps
            if not await self._set_clock(backend, render_at(level) if level > 0 else None):
                return False
            if i < steps:
                await asyncio.sleep(self.fade_step)
        return True

    # -- Home Front Command alerts (assistance only) -------------------------

    @property
    def alert_settings(self) -> haalerts.AlertSettings:
        if self.user.alerts is None:
            return haalerts.AlertSettings()
        try:
            return haalerts.parse_alert_settings(self.user.alerts)
        except haalerts.AlertError:
            return haalerts.AlertSettings()

    def active_alert(self) -> str | None:
        """The level to show now, or None (turned off, ``ok``, or expired)."""
        if self.alert_level == "ok" or not (self.alert_settings.enabled or self.alert_test):
            return None
        age = self.time_now() - self.alert_at
        limit = haalerts.TEST_SECONDS if self.alert_test else haalerts.MAX_AGE[self.alert_level]
        return self.alert_level if age < limit else None

    def _alert_remaining(self) -> float:
        if self.active_alert() is None:
            return 60.0
        limit = haalerts.TEST_SECONDS if self.alert_test else haalerts.MAX_AGE[self.alert_level]
        return max(0.05, limit - (self.time_now() - self.alert_at))

    async def refresh_alert(self) -> None:
        """Draw or remove the alert layer; mute the scene during an alert if asked."""
        backend = self.backend
        if backend is None or not backend.is_running():
            self._alert_drawn, self._alert_backend = None, None
            return
        settings = self.alert_settings
        level = self.active_alert()
        mute = level == "alert" and settings.mute
        if mute != self._alert_muted:
            self._alert_muted = mute
            async with self._lock:
                if self.backend is backend:
                    with contextlib.suppress(PlayerError):
                        await backend.set_muted(self.user.muted or mute)
        want = (level, settings.language, self.alert_test) if level else None
        if backend is self._alert_backend and want == self._alert_drawn:
            return
        test = self.alert_test
        render = (lambda res_x: haalerts.alert_ass(level, settings.language, res_x, test=test)) if level else None
        async with self._lock:
            if self.backend is not backend:
                return
            try:
                await backend.set_alert(render)
            except PlayerError as exc:
                log.warning("cannot draw the alert: %s", exc)
                return
        self._alert_drawn, self._alert_backend = want, backend

    async def cmd_alert(self, raw: Any, test: bool = False) -> dict[str, Any]:
        """Alert level from Home Assistant (``test``: a short test from the page)."""
        try:
            level = haalerts.parse_alert(raw)
        except haalerts.AlertError as exc:
            raise CommandError("invalid_argument", str(exc)) from exc
        if not test and not self.alert_settings.enabled:
            level = "ok"  # turned off: remember nothing
        before = self.active_alert()
        if level == "ok" and before == "end" and not self.alert_test:
            return self.alert_status()  # "the event has ended" stays for its few minutes
        self.alert_level, self.alert_at, self.alert_test = level, self.time_now(), test
        now_level = self.active_alert()
        if now_level != before and now_level in ("pre_alert", "alert", "end"):
            self._event("alert", f"Home Front Command {now_level}{' (test)' if test else ''}")
        if now_level == "alert" and before != "alert" and self.alert_settings.tv_on and not test:
            task = asyncio.create_task(self.cmd_display("on"))  # best effort, do not wait for CEC
            self._bg.add(task)
            task.add_done_callback(self._bg.discard)
        self._clock_wake.set()
        return self.alert_status()

    async def cmd_alerts(self, raw: Any) -> dict[str, Any]:
        """Return the alert settings; with an object, change them first."""
        if raw is not None:
            try:
                new = haalerts.parse_alert_settings(raw, self.alert_settings)
            except haalerts.AlertError as exc:
                raise CommandError("invalid_argument", str(exc)) from exc
            async with self._lock:
                self.user.alerts = new.to_json()
                self._mark_dirty()
            self._clock_wake.set()
        return self.alert_settings.to_json()

    def alert_status(self) -> dict[str, Any]:
        return {"level": self.active_alert() or "ok", "test": self.alert_test and self.active_alert() is not None,
                "since": round(self.alert_at, 1) if self.alert_at else None}  # fmt: skip

    async def cmd_weather(self, raw: Any) -> dict[str, Any] | None:
        """Weather for the info layer (from Home Assistant); ``None`` clears it."""
        if raw is None:
            self.weather = None
        else:
            try:
                self.weather = wallclock.parse_weather(raw, self.time_now())
            except wallclock.ClockError as exc:
                raise CommandError("invalid_argument", str(exc)) from exc
        async with self._lock:
            self.user.weather = self.weather.to_state() if self.weather else None
            self._mark_dirty()
        self._clock_wake.set()
        return self.weather.to_json(time.time()) if self.weather else None

    async def cmd_clock(self, raw: Any) -> dict[str, Any]:
        """Return the clock settings; with an object, change them first (partial updates allowed)."""
        if raw is not None:
            try:
                new = wallclock.parse_clock(raw, self.clock_settings)
            except wallclock.ClockError as exc:
                raise CommandError("invalid_argument", str(exc)) from exc
            async with self._lock:
                self.user.clock = new.to_json()
                self._mark_dirty()
            self._clock_wake.set()
        return self.clock_settings.to_json()

    async def tick(self) -> None:
        now = self.clock()
        self._flush_state()

        connectors = self.display_probe()
        output = select_output(connectors, self.cfg.player.drm_device, self.cfg.player.drm_connector)
        sig = display_signature(connectors)
        if self.h.require_display and output is None:
            if self.backend is not None:
                log.warning("no display connected; stopping player")
                self._event("display", "display disconnected")
                await self._kill()
            self.state = PlayerState.WAITING_FOR_DISPLAY
            self.display_sig = sig
            self.output = None
            return
        if self.display_sig is not None and sig != self.display_sig and self.backend is not None:
            log.info("display configuration changed; restarting player")
            self._event("display", "display changed, re-initialising output")
            await self._kill()
            self.next_attempt_at = now
        self.display_sig = sig
        self.output = output

        if self.backend is not None and not self.backend.is_running():
            await self._fail("player process exited")
            return
        if self.backend is None:
            if now < self.next_attempt_at:
                self.state = PlayerState.RECOVERING
                return
            await self._start()
            return

        if self.fallback_active and now - self.fallback_since >= self.h.fallback_retry_after:
            log.info("retrying desired scene %s", self.desired_scene_id)
            self.library.refresh()
            self._leave_fallback()
            self._reload_needed = True
        if self._reload_needed:
            await self._apply_scene()
            return
        await self._check_health(now)

    async def _start(self) -> None:
        self.state = PlayerState.STARTING
        backend = self.backend_factory(self.output, self.user)
        try:
            await backend.start()
        except PlayerError as exc:
            try:
                await backend.terminate()
            finally:
                await self._fail(f"player failed to start: {exc}")
            return
        self.backend = backend
        await self._apply_scene()

    async def _apply_scene(self) -> None:
        self._reload_needed = False
        backend = self.backend
        if backend is None:
            return
        if self.user.stopped:
            try:
                await backend.stop_playback()
            except PlayerError as exc:
                await self._fail(f"stop failed: {exc}")
                return
            self.playing_scene = None
            self.state = PlayerState.STOPPED
            return
        scene = self._resolve_scene()
        if scene is None:
            log.error("no playable scene (fallback %r missing)", self.cfg.scenes.fallback)
            self.last_error = "no playable scene installed"
            self.playing_scene = None
            self.state = PlayerState.NO_SCENE
            try:
                await backend.stop_playback()
            except PlayerError:
                pass
            return
        media = MediaSpec(
            video=scene.video_path,
            audio=scene.audio_path,
            video_audio=scene.video_audio,
            loop=scene.loop,
        )
        try:
            await backend.set_volume(self.user.volume)
            await backend.set_muted(self.user.muted or self._alert_muted)
            await backend.set_fit(self.user.video_fit or self.cfg.player.video_fit)
            await backend.load(media)
            await backend.set_paused(self.user.paused)
        except PlayerError as exc:
            if backend.is_running() and scene.id != self.cfg.scenes.fallback and not self.fallback_active:
                # The process is fine but this media is not playable.
                self.last_error = f"scene {scene.id} failed to load: {exc}"
                self._event("failure", self.last_error)
                self._enter_fallback(self.last_error)
                self._reload_needed = True
                self.wake()
                return
            await self._fail(f"cannot load scene {scene.id}: {exc}")
            return
        now = self.clock()
        self.playing_scene = scene
        self.loaded_at = now
        self.last_progress_at = now
        self.last_pos = None
        self.vo_drops.reset()
        self.dec_drops.reset()
        self.state = PlayerState.PAUSED if self.user.paused else PlayerState.PLAYING
        self._event("scene", f"playing {scene.id}")
        if self.overlay_text:
            try:
                await backend.set_overlay(self.overlay_text)
            except PlayerError as exc:
                log.warning("cannot show overlay: %s", exc)
        self._clock_backend = None  # redraw the clock after every load
        self._alert_backend = None
        self._clock_wake.set()
        if scene.synthetic:
            self.warnings.add("synthetic_test_scene")
        else:
            self.warnings.discard("synthetic_test_scene")

    async def _check_health(self, now: float) -> None:
        assert self.backend is not None
        try:
            probe = await self.backend.probe()
        except PlayerError as exc:
            await self._fail(f"player not responding: {exc}")
            return
        self.last_probe = probe
        self.vo_drops.feed(probe.dropped_frames)
        self.dec_drops.feed(probe.decoder_dropped_frames)
        if self.user.stopped or self.playing_scene is None:
            return
        in_grace = now - self.loaded_at < self.h.startup_grace
        if probe.idle:
            if not in_grace:
                await self._fail("player went idle unexpectedly (media ended or failed)")
            return
        if probe.paused or self.user.paused:
            self.last_progress_at = now
        elif probe.time_pos is not None and (self.last_pos is None or abs(probe.time_pos - self.last_pos) > 0.001):
            self.last_pos = probe.time_pos
            self.last_progress_at = now
        elif now - self.last_progress_at > self.h.freeze_timeout:
            await self._fail(f"playback frozen for {now - self.last_progress_at:.0f}s")
            return
        if self.healthy_since is None:
            self.healthy_since = now
        elif now - self.healthy_since >= self.h.stable_after and self.consecutive_failures:
            log.info("playback stable again")
            self.consecutive_failures = 0
        if probe.video_codec and probe.hardware_decoding is False:
            if "software_decoding" not in self.warnings:
                log.warning("video is decoded in SOFTWARE (codec %s)", probe.video_codec)
                self._event("warning", f"software decoding of {probe.video_codec}")
            self.warnings.add("software_decoding")
        elif probe.hardware_decoding:
            self.warnings.discard("software_decoding")

    # -- commands (called from the control server) -------------------------

    async def _with_backend(self, op: Callable[[PlayerBackend], Any]) -> None:
        if self.backend is None or not self.backend.is_running():
            return
        try:
            await op(self.backend)
        except PlayerError as exc:
            log.warning("player command failed: %s", exc)

    async def cmd_play(self) -> None:
        async with self._lock:
            was_stopped = self.user.stopped
            self.user.paused = False
            self.user.stopped = False
            self._mark_dirty()
            if was_stopped or self.playing_scene is None:
                self._reload_needed = True
            else:
                await self._with_backend(lambda b: b.set_paused(False))
                self.state = PlayerState.PLAYING
        self.wake()

    async def cmd_pause(self) -> None:
        async with self._lock:
            self.user.paused = True
            self._mark_dirty()
            await self._with_backend(lambda b: b.set_paused(True))
            if self.state == PlayerState.PLAYING:
                self.state = PlayerState.PAUSED
        self.wake()

    async def cmd_stop(self) -> None:
        async with self._lock:
            self.user.stopped = True
            self._mark_dirty()
            self._reload_needed = True
        self.wake()

    async def cmd_volume(self, volume: Any) -> int:
        if isinstance(volume, bool) or not isinstance(volume, int):
            raise CommandError("invalid_argument", "volume must be an integer")
        level: int = max(0, min(volume, self.cfg.audio.max_volume))
        async with self._lock:
            self.user.volume = level
            self._mark_dirty()
            await self._with_backend(lambda b: b.set_volume(level))
        return level

    async def cmd_mute(self, muted: Any) -> bool:
        async with self._lock:
            if muted == "toggle":
                muted = not self.user.muted
            if not isinstance(muted, bool):
                raise CommandError("invalid_argument", "muted must be true, false or 'toggle'")
            self.user.muted = muted
            self._mark_dirty()
            await self._with_backend(lambda b: b.set_muted(muted))
        return muted

    async def cmd_fit(self, fit: Any) -> str:
        if fit not in VIDEO_FITS:
            raise CommandError("invalid_argument", f"fit must be one of {', '.join(VIDEO_FITS)}")
        async with self._lock:
            self.user.video_fit = fit
            self._mark_dirty()
            await self._with_backend(lambda b: b.set_fit(fit))
        return str(fit)

    async def cmd_scene(self, scene_id: Any) -> str:
        if not isinstance(scene_id, str):
            raise CommandError("invalid_argument", "scene id must be a string")
        async with self._lock:
            self.library.refresh()
            if self.library.get(scene_id) is None:
                raise CommandError("not_found", f"scene {scene_id!r} is not installed or invalid")
            self.user.active_scene = scene_id
            self.user.stopped = False
            self._mark_dirty()
            self._leave_fallback()
            self._reload_needed = True
        self.wake()
        return scene_id

    async def cmd_restart(self) -> None:
        async with self._lock:
            self._event("restart", "player restart requested")
            await self._kill()
            self.next_attempt_at = 0.0
        self.wake()

    async def cmd_overlay(self, text: Any) -> str | None:
        """Show (or with None/"" remove) a small caption, e.g. the web setup address."""
        if text is not None and not isinstance(text, str):
            raise CommandError("invalid_argument", "text must be a string or null")
        if text:
            if len(text) > MAX_OVERLAY_CHARS or any(ord(c) < 32 and c != "\n" for c in text):
                raise CommandError("invalid_argument", f"text must be at most {MAX_OVERLAY_CHARS} printable chars")
        async with self._lock:
            self.overlay_text = text or None
            await self._with_backend(lambda b: b.set_overlay(self.overlay_text))
        self._clock_wake.set()
        return self.overlay_text

    async def cmd_display(self, power: Any) -> dict[str, Any]:
        """Ask the display to wake up or enter standby via HDMI-CEC (best effort)."""
        if power not in ("on", "standby"):
            raise CommandError("invalid_argument", "power must be 'on' or 'standby'")
        cap = cec.capability(self.output)
        ok, message, reason = await cec.set_power(cap, power == "on")
        self.last_power_request = {
            "t": round(time.time(), 1),
            "power": power,
            "sent": ok,
            "reason": reason,
            "message": message,
        }
        self._event("display", f"CEC {power}: {'acknowledged' if ok else reason}")
        return {"supported": cap.available, "sent": ok, "reason": reason, "message": message}

    async def cmd_system(self) -> dict[str, Any]:
        from . import diagnostics  # local import: diagnostics imports the control client

        def collect() -> dict[str, Any]:
            mem = diagnostics.meminfo()
            try:
                st = os.statvfs(self.store.path.parent)
                disk: dict[str, int | None] = {
                    "free_mb": st.f_bavail * st.f_frsize // 2**20,
                    "total_mb": st.f_blocks * st.f_frsize // 2**20,
                }
            except OSError:
                disk = {"free_mb": None, "total_mb": None}
            uptime = diagnostics.read("/proc/uptime")
            return {
                "temperature_c": diagnostics.cpu_temperature(),
                "throttled": diagnostics.decode_throttled(diagnostics.run(["vcgencmd", "get_throttled"])),
                "memory_mb": {
                    "total": mem.get("MemTotal", 0) // 1024,
                    "available": mem.get("MemAvailable", 0) // 1024,
                },
                "disk": disk,
                "uptime_s": int(float(uptime.split()[0])) if uptime else None,
                "load": (diagnostics.read("/proc/loadavg") or "").split()[:3],
            }

        return await asyncio.to_thread(collect)

    def cmd_scenes(self) -> dict[str, Any]:
        self.library.refresh()
        return {
            "scenes": [s.summary() for s in self.library.scenes.values()],
            "invalid": [{"path": p, "error": e} for p, e in self.library.invalid.items()],
        }

    def _power_capability(self) -> dict[str, Any]:
        cap = cec.capability(self.output)
        return {"method": "cec" if cap.available else None, "available": cap.available, "detail": cap.reason}

    def status(self) -> dict[str, Any]:
        now = self.clock()
        p = self.last_probe
        scene = self.playing_scene
        return {
            "version": __version__,
            "state": self.state.value,
            "scene": scene.summary() if scene else None,
            "desired_scene": self.desired_scene_id,
            "fallback_active": self.fallback_active,
            "fallback_reason": self.fallback_reason,
            "user": asdict(self.user),
            "player": {
                "backend": self.cfg.player.backend,
                "running": bool(self.backend and self.backend.is_running()),
                "position": p.time_pos if p else None,
                "duration": p.duration if p else None,
                "hwdec": p.hwdec if p else None,
                "hardware_decoding": p.hardware_decoding if p else None,
                "video_codec": p.video_codec if p else None,
                "width": p.width if p else None,
                "height": p.height if p else None,
                "fps": p.fps if p else None,
                # totals since the current scene was loaded (across loop resets)
                "dropped_frames": self.vo_drops.total if p else None,
                "decoder_dropped_frames": self.dec_drops.total if p else None,
                "playing_for": round(now - self.loaded_at, 1) if p and self.playing_scene else None,
            },
            "display": {
                "connected": self.output is not None,
                "connector": self.output.name if self.output else None,
                "device": self.output.device if self.output else None,
                "modes": list(self.output.modes[:8]) if self.output else [],
                "power_control": self._power_capability(),
                "last_power_request": self.last_power_request,
            },
            "overlay": self.overlay_text,
            "clock": self.clock_settings.to_json(),
            "weather": self.weather.to_json(time.time()) if self.weather else None,
            "alert": self.alert_status(),
            "alerts": self.alert_settings.to_json(),
            "health": {
                "consecutive_failures": self.consecutive_failures,
                "recent_failures": len(self.failures),
                "total_restarts": self.total_restarts,
                "last_error": self.last_error,
                "healthy_for": round(now - self.healthy_since, 1) if self.healthy_since else 0,
            },
            "warnings": sorted(self.warnings),
            "events": list(self.events)[-10:],
        }
