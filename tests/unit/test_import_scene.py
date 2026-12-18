import json
import subprocess
from pathlib import Path

import pytest

from emberos.scenes.manifest import load_scene
from emberos.tools.import_scene import ImportError_, filter_graph, main, make_plan


def test_plan_limits() -> None:
    p = make_plan(60.0, 5.0, 30.0, 1.5)
    assert (p.start, p.length, p.output_duration) == (5.0, 30.0, 28.5)
    assert make_plan(10.0, 0.0, None, 0.0).output_duration == 10.0
    with pytest.raises(ImportError_):
        make_plan(10.0, 12.0, None, 1.0)  # start past the end
    with pytest.raises(ImportError_):
        make_plan(4.0, 0.0, None, 2.0)  # too short for the crossfade
    with pytest.raises(ImportError_):
        make_plan(10.0, 0.0, None, -1.0)


def test_filter_graph_crossfade_and_audio() -> None:
    p = make_plan(10.0, 0.0, None, 1.0)
    g = filter_graph(p, fps=30, max_height=1080, audio_input="1:a:0", gain_db=6.0)
    assert "xfade=transition=fade:duration=1.0:offset=8.0" in g
    assert "[1:a:0]" in g and "volume=6.0dB" in g and "adelay=8000" in g
    assert g.endswith("[a]")
    g0 = filter_graph(make_plan(10.0, 0.0, None, 0.0), fps=30, max_height=720, audio_input=None, gain_db=0)
    assert "xfade" not in g0 and "[a]" not in g0 and "min(720,ih)" in g0


def _ffprobe(path: Path) -> dict[str, float]:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,duration", "-of", "json", str(path)],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return {s["codec_type"]: float(s["duration"]) for s in json.loads(out)["streams"]}


def test_import_end_to_end(tiny_video: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EMBEROS_ROOT", str(tmp_path / "root"))
    out = tmp_path / "scenes"
    rc = main([str(tiny_video), "--id", "my-fire", "--crossfade", "0.5", "--preset", "ultrafast", "--out", str(out)])
    assert rc == 0
    scene = load_scene(out / "my-fire")
    assert scene.category == "fireplace" and not scene.synthetic
    assert scene.license.spdx == "LicenseRef-personal-use"
    durations = _ffprobe(scene.video_path)
    assert durations["video"] == pytest.approx(1.5, abs=0.05)
    assert durations["audio"] == pytest.approx(1.5, abs=0.05)
    assert not any(p.name.startswith(".") for p in out.iterdir())  # temp dir cleaned up
    # existing id is refused without --force; bad id refused
    assert main([str(tiny_video), "--id", "my-fire", "--out", str(out)]) == 2
    assert main([str(tiny_video), "--id", "Bad_ID", "--out", str(out)]) == 2


def test_two_step_fallback(tiny_video: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """If the one-step crossfade encode fails, the two-step path must still produce a scene."""
    monkeypatch.setenv("EMBEROS_ROOT", str(tmp_path / "root"))
    real_run = subprocess.run
    calls: list[list[str]] = []

    def flaky_run(cmd: list[str], *a: object, **kw: object) -> object:
        calls.append(cmd)
        if len(calls) == 2:  # first call is ffprobe, second the one-step encode
            raise subprocess.CalledProcessError(234, cmd)
        return real_run(cmd, *a, **kw)  # type: ignore[call-overload]

    monkeypatch.setattr("emberos.tools.import_scene.subprocess.run", flaky_run)
    out = tmp_path / "scenes"
    rc = main([str(tiny_video), "--id", "fb", "--crossfade", "0.5", "--preset", "ultrafast", "--out", str(out)])
    assert rc == 0
    assert any(str(c[-1]).endswith("intermediate.mkv") for c in calls)
    durations = _ffprobe(load_scene(out / "fb").video_path)
    assert durations["video"] == pytest.approx(1.5, abs=0.05)
    assert durations["audio"] == pytest.approx(1.5, abs=0.05)
    assert not (out / "fb" / "intermediate.mkv").exists()


def test_progress_and_cancel(tiny_video: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import threading

    from emberos.tools.import_scene import ImportCancelled, ImportOptions, run

    monkeypatch.setenv("EMBEROS_ROOT", str(tmp_path / "root"))
    out = tmp_path / "scenes"
    seen: list[tuple[str, float]] = []
    opts = ImportOptions(video=tiny_video, id="prog", crossfade=0.5, preset="ultrafast")
    target = run(opts, out, progress=lambda st, f: seen.append((st, f)), say=lambda _m: None)
    assert target.is_dir()
    assert seen and seen[-1] == ("encode", 1.0)
    assert all(0.0 <= f <= 1.0 for _, f in seen)

    cancel = threading.Event()
    cancel.set()
    with pytest.raises(ImportCancelled):
        run(ImportOptions(video=tiny_video, id="gone", crossfade=0.5), out, cancel=cancel, say=lambda _m: None)
    assert not (out / "gone").exists()
    assert not any(p.name.startswith(".") for p in out.iterdir())
