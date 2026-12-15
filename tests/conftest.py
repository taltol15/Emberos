from __future__ import annotations

import asyncio
import inspect
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from emberos.scenes.manifest import FORMAT, FORMAT_VERSION


def write_scene(
    base: Path,
    scene_id: str,
    *,
    video: str = "video.mp4",
    extra: dict[str, Any] | None = None,
    create_files: bool = True,
    video_bytes: bytes = b"\x00" * 16,
) -> Path:
    d = base / scene_id
    d.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, Any] = {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "id": scene_id,
        "name": f"Scene {scene_id}",
        "category": "fireplace",
        "media": {"video": {"path": video}},
        "license": {"spdx": "CC0-1.0", "creator": "tests"},
    }
    if extra:
        for k, v in extra.items():
            manifest[k] = v
    (d / "scene.json").write_text(json.dumps(manifest))
    if create_files and "/" not in video and ".." not in video:
        (d / video).write_bytes(video_bytes)
    return d


@pytest.fixture
def scene_dirs(tmp_path: Path) -> tuple[Path, Path]:
    builtin = tmp_path / "opt" / "emberos" / "scenes"
    user = tmp_path / "var" / "lib" / "emberos" / "scenes"
    builtin.mkdir(parents=True)
    user.mkdir(parents=True)
    return builtin, user


@pytest.fixture(scope="session")
def tiny_video(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A 2 s 320x180 H.264/AAC clip generated with ffmpeg (skips if missing)."""
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not installed")
    out = tmp_path_factory.mktemp("media") / "tiny.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=320x180:r=30:d=2",
            "-f",
            "lavfi",
            "-i",
            "sine=f=440:d=2",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(out),
        ],
        check=True,
    )
    return out


@pytest.hookimpl(tryfirst=True)
def pytest_pyfunc_call(pyfuncitem: pytest.Function) -> bool | None:
    """Run ``async def`` tests without a plugin dependency."""
    if inspect.iscoroutinefunction(pyfuncitem.obj):
        names = pyfuncitem._fixtureinfo.argnames
        kwargs = {n: pyfuncitem.funcargs[n] for n in names}
        asyncio.run(pyfuncitem.obj(**kwargs))
        return True
    return None
