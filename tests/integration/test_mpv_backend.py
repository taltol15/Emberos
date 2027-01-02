"""Integration tests against a real mpv binary with null video/audio output.

These prove the IPC protocol, looping and recovery logic work with mpv.
They do NOT prove anything about Raspberry Pi hardware decoding or HDMI.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import signal
from dataclasses import replace
from pathlib import Path

import pytest

from emberos.config import Config, HealthConfig, parse_config
from emberos.player.base import MediaSpec, PlayerError
from emberos.player.mpv import MpvBackend, build_mpv_args
from emberos.scenes.library import SceneLibrary
from emberos.state import StateStore
from emberos.supervisor import PlayerState, Supervisor
from tests.conftest import write_scene

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(shutil.which("mpv") is None, reason="mpv not installed"),
]


def _backend(tmp_path: Path) -> MpvBackend:
    cfg = parse_config({"player": {"vo": "null", "hwdec": "no"}}).player
    sock = tmp_path / "mpv.sock"
    args = build_mpv_args(cfg, sock, volume=30, muted=False, drm_device=None, drm_connector=None, audio_device="null")
    return MpvBackend(args, sock, ipc_timeout=5)


async def test_load_loop_and_controls(tmp_path: Path, tiny_video: Path) -> None:
    b = _backend(tmp_path)
    await b.start()
    try:
        await b.load(MediaSpec(video=tiny_video))
        await asyncio.sleep(0.3)
        p1 = await b.probe()
        assert not p1.idle and p1.video_codec and "h264" in p1.video_codec.lower()
        assert p1.width == 320 and p1.height == 180
        assert p1.volume == 30
        # duration is 2 s; after 3 s we must still be playing (looped), not idle
        await asyncio.sleep(3.0)
        p2 = await b.probe()
        assert not p2.idle and p2.time_pos is not None
        await b.set_paused(True)
        await b.set_volume(55)
        await b.set_muted(True)
        await b.set_fit("fill")
        p3 = await b.probe()
        assert p3.paused and p3.volume == 55 and p3.muted
        await b.stop_playback()
        assert (await b.probe()).idle
    finally:
        await b.terminate()
    assert not b.is_running()


async def test_external_audio_track(tmp_path: Path, tiny_video: Path) -> None:
    import subprocess

    audio = tmp_path / "amb.flac"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=f=220:d=2", str(audio)], check=True)
    b = _backend(tmp_path)
    await b.start()
    try:
        await b.load(MediaSpec(video=tiny_video, audio=audio))
        tracks = await b.get("track-list")
        selected = [t for t in tracks if t["type"] == "audio" and t.get("selected")]
        assert selected and selected[0].get("external")
    finally:
        await b.terminate()


async def test_corrupt_file_raises(tmp_path: Path) -> None:
    bad = tmp_path / "bad.mp4"
    bad.write_bytes(os.urandom(4096))
    b = _backend(tmp_path)
    await b.start()
    try:
        with pytest.raises(PlayerError):
            await b.load(MediaSpec(video=bad))
    finally:
        await b.terminate()


async def test_missing_binary(tmp_path: Path) -> None:
    b = MpvBackend(["/nonexistent/mpv"], tmp_path / "s")
    with pytest.raises(PlayerError):
        await b.start()


async def test_supervisor_recovers_from_killed_mpv(tmp_path: Path, tiny_video: Path) -> None:
    builtin = tmp_path / "scenes"
    for sid in ("emberos-fallback", "synthetic-fireplace"):
        d = write_scene(builtin, sid, create_files=False)
        shutil.copy(tiny_video, d / "video.mp4")
    cfg = replace(
        parse_config({"player": {"vo": "null", "hwdec": "no", "audio_device": "null"}}),
        health=HealthConfig(
            check_interval=0.3, startup_grace=3, freeze_timeout=3, backoff_initial=0.2, require_display=False
        ),
    )
    sock = tmp_path / "mpv.sock"
    backends: list[MpvBackend] = []

    def factory(output, user):  # type: ignore[no-untyped-def]
        args = build_mpv_args(
            cfg.player,
            sock,
            volume=user.volume,
            muted=user.muted,
            drm_device=None,
            drm_connector=None,
            audio_device="null",
        )
        backends.append(MpvBackend(args, sock))
        return backends[-1]

    sup = Supervisor(
        cfg, SceneLibrary(builtin, tmp_path / "none"), StateStore(tmp_path / "st.json"), factory, lambda: []
    )
    task = asyncio.create_task(sup.run())
    try:
        await _wait(lambda: sup.state == PlayerState.PLAYING, 10)
        pid = backends[-1].pid
        assert pid is not None
        os.killpg(pid, signal.SIGKILL)
        await _wait(lambda: sup.total_restarts == 1, 10)
        await _wait(lambda: sup.state == PlayerState.PLAYING and len(backends) == 2, 10)
        # SIGSTOP = frozen process: IPC stops answering -> restart
        pid = backends[-1].pid
        assert pid is not None
        os.kill(pid, signal.SIGSTOP)
        await _wait(lambda: sup.total_restarts == 2, 15)
        await _wait(lambda: sup.state == PlayerState.PLAYING and len(backends) == 3, 10)
    finally:
        sup.request_stop()
        await asyncio.wait_for(task, 15)
    assert all(not b.is_running() for b in backends)


async def _wait(cond, timeout: float) -> None:  # type: ignore[no-untyped-def]
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while not cond():
        if loop.time() > end:
            raise AssertionError("condition not reached in time")
        await asyncio.sleep(0.1)


def test_config_type() -> None:
    assert isinstance(Config(), Config)


async def test_clock_layer_on_real_mpv(tmp_path: Path, tiny_video: Path) -> None:
    from datetime import datetime

    from emberos.clock import clock_ass, parse_clock

    cfg = parse_config({"player": {"vo": "null", "hwdec": "no", "audio_device": "null"}})
    sock = tmp_path / "mpv.sock"
    args = build_mpv_args(
        cfg.player, sock, volume=0, muted=True, drm_device=None, drm_connector=None, audio_device="null"
    )
    b = MpvBackend(args, sock)
    await b.start()
    try:
        await b.load(MediaSpec(video=tiny_video, audio=None, video_audio=False, loop=True))
        s = parse_clock({"mode": "always", "language": "he"})
        await b.set_clock(lambda res_x: clock_ass(s, datetime.now().astimezone(), res_x))
        assert await b.get("osd-level") == 1
        await b.set_overlay("caption")
        await b.set_overlay(None)
        assert await b.get("osd-level") == 1  # the clock keeps the OSD on
        await b.set_clock(None)
        assert await b.get("osd-level") == 0
        # Home Front Command alert layer: accepted by mpv (z order, several events), also when stopped
        from emberos.alerts import alert_ass

        await b.stop_playback()
        await b.set_alert(lambda res_x: alert_ass("alert", "he", res_x))
        assert await b.get("osd-level") == 1 and await b.get("force-window") is True
        await b.set_alert(None)
        assert await b.get("osd-level") == 0 and await b.get("force-window") is False
    finally:
        await b.terminate()
