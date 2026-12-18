"""emberos-import: turn your own video into an EmberOS scene.

Re-encodes a video to the Raspberry Pi 4 reference profile (H.264 High,
<=1080p, constant frame rate, AAC 48 kHz; see docs/media/media-authoring.md),
optionally replaces or adds an audio track, and builds a seamless loop by
cross-fading the end of the clip into its beginning. The result is written as
a user scene (default /var/lib/emberos/scenes/<id>) with a validated manifest.

Only import media you are allowed to use. The license fields are recorded in
the scene manifest; the default (LicenseRef-personal-use) marks the scene as
private, not redistributable.

Example:
  sudo emberos-import ~/fire.mp4 --id my-fireplace --name "My fireplace" \\
      --duration 60 --crossfade 1.5 --play
"""

from __future__ import annotations

import argparse
import grp
import json
import os
import pwd
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import SCENE_ID_RE
from ..control import request
from ..paths import Paths
from ..scenes.manifest import (
    AUDIO_EXTS,
    CATEGORIES,
    FORMAT,
    FORMAT_VERSION,
    MANIFEST_NAME,
    VIDEO_EXTS,
    ManifestError,
    load_scene,
    sha256_file,
)

X264_PRESETS = ("ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow")
MIN_LOOP_S = 1.0
MAX_LOOP_S = 1800.0
_SPDX_RE = re.compile(r"^[A-Za-z0-9.+-]{1,64}$|^LicenseRef-[A-Za-z0-9.-]{1,64}$")


class ImportError_(Exception):
    pass


class ImportCancelled(Exception):
    pass


ProgressFn = Callable[[str, float], None]  # (stage, fraction 0..1)


@dataclass
class ImportOptions:
    video: Path
    id: str
    name: str | None = None
    description: str | None = None
    category: str = "fireplace"
    start: float = 0.0
    duration: float | None = None
    crossfade: float = 1.0
    audio: Path | None = None
    no_audio: bool = False
    audio_gain: float = 0.0
    fps: int = 30
    max_height: int = 1080
    preset: str = "fast"
    crf: int = 20
    license: str = "LicenseRef-personal-use"
    creator: str = "unknown"
    source_url: str | None = None
    attribution: str | None = None
    force: bool = False
    ffmpeg: str = "ffmpeg"
    ffprobe: str = "ffprobe"


@dataclass(frozen=True)
class Plan:
    """What to cut from the source; all times in seconds."""

    start: float
    length: float  # length of the source segment
    crossfade: float

    @property
    def output_duration(self) -> float:
        return self.length - self.crossfade


def make_plan(source_duration: float, start: float, duration: float | None, crossfade: float) -> Plan:
    if start < 0 or start >= source_duration:
        raise ImportError_(f"--start {start} is outside the video (length {source_duration:.1f} s)")
    length = source_duration - start
    if duration is not None:
        if duration <= 0:
            raise ImportError_("--duration must be positive")
        length = min(length, duration)
    length = min(length, MAX_LOOP_S + crossfade)
    if crossfade < 0:
        raise ImportError_("--crossfade must be >= 0")
    if crossfade > 0 and length < 3 * crossfade:
        raise ImportError_(f"segment of {length:.1f} s is too short for a {crossfade} s crossfade (needs 3x)")
    if length - crossfade < MIN_LOOP_S:
        raise ImportError_(f"resulting loop would be shorter than {MIN_LOOP_S} s")
    return Plan(start=start, length=round(length, 3), crossfade=crossfade)


def filter_graph(
    plan: Plan, *, fps: int, max_height: int, audio_input: str | None, gain_db: float, edge_fades: bool = True
) -> str:
    """ffmpeg -filter_complex for video [v] and, if audio_input is given, audio [a].

    Loop construction with crossfade X over a segment of length L: the output is
    source[X:L] whose last X seconds fade into source[0:X]. It starts at
    source time X and ends at source time X, so the loop point is continuous.
    """
    length, x = plan.length, plan.crossfade
    scale = (
        f"scale=w='min(1920,iw)':h='min({max_height},ih)':force_original_aspect_ratio=decrease"
        ":force_divisible_by=2:flags=lanczos"
    )
    v = f"[0:v]trim=0:{length},setpts=PTS-STARTPTS,{scale},fps={fps},format=yuv420p,setsar=1"
    parts: list[str] = []
    if x > 0:
        parts.append(f"{v},split[va][vb]")
        # fps= again on each branch: xfade needs a known constant frame rate on
        # both inputs, and some FFmpeg versions lose it after trim (FFmpeg 7.1).
        parts.append(f"[va]trim=start={x},setpts=PTS-STARTPTS,fps={fps}[vm]")
        parts.append(f"[vb]trim=end={x},setpts=PTS-STARTPTS,fps={fps}[vh]")
        parts.append(f"[vm][vh]xfade=transition=fade:duration={x}:offset={round(length - 2 * x, 3)},format=yuv420p[v]")
    else:
        parts.append(f"{v}[v]")
    if audio_input is not None:
        a = (
            f"[{audio_input}]atrim=0:{length},asetpts=PTS-STARTPTS,"
            f"aformat=sample_rates=48000:channel_layouts=stereo,volume={gain_db}dB"
        )
        if x > 0:
            # fade-out/fade-in + amix instead of acrossfade: acrossfade fed from
            # asplit of one source produced no output with some FFmpeg versions
            off = round(length - 2 * x, 3)
            parts.append(f"{a},asplit[aa][ab]")
            parts.append(f"[aa]atrim=start={x},asetpts=PTS-STARTPTS,afade=t=out:st={off}:d={x}:curve=tri[am]")
            delay = round(off * 1000)
            parts.append(f"[ab]atrim=end={x},asetpts=PTS-STARTPTS,afade=t=in:d={x}:curve=tri,adelay={delay}:all=1[ah]")
            parts.append("[am][ah]amix=inputs=2:duration=first:normalize=0[a]")
        elif not edge_fades:
            parts.append(f"{a}[a]")
        else:
            fade_out = round(length - 0.02, 3)
            parts.append(f"{a},afade=t=in:d=0.02,afade=t=out:st={fade_out}:d=0.02[a]")
    return ";".join(parts)


def probe(ffprobe: str, path: Path) -> dict[str, Any]:
    out = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "format=duration:stream=codec_type", "-of", "json", str(path)],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    data = json.loads(out)
    try:
        duration = float(data["format"]["duration"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ImportError_(f"cannot read the duration of {path}") from exc
    types = {s.get("codec_type") for s in data.get("streams", [])}
    if "video" not in types:
        raise ImportError_(f"{path} has no video stream")
    return {"duration": duration, "has_audio": "audio" in types}


def ffmpeg_command(
    ffmpeg: str,
    src: Path,
    out: Path,
    plan: Plan,
    *,
    audio: Path | None,
    use_source_audio: bool,
    fps: int,
    max_height: int,
    gain_db: float,
    preset: str,
    crf: int,
    intermediate: bool = False,
) -> list[str]:
    """Encode command. intermediate=True: normalise only (CFR, scaled, near-lossless MKV)."""
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-stats", "-y"]
    # -reinit_filter 0: keep one filter graph even if frame properties change mid-stream
    cmd += ["-reinit_filter", "0", "-ss", str(plan.start), "-t", str(plan.length), "-i", str(src)]
    audio_input: str | None = None
    if audio is not None:
        cmd += ["-stream_loop", "-1", "-i", str(audio)]
        audio_input = "1:a:0"
    elif use_source_audio:
        audio_input = "0:a:0"
    graph = filter_graph(
        plan, fps=fps, max_height=max_height, audio_input=audio_input, gain_db=gain_db, edge_fades=not intermediate
    )
    cmd += ["-filter_complex", graph, "-map", "[v]"]
    if intermediate:
        cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "12", "-pix_fmt", "yuv420p"]
        if audio_input is not None:
            cmd += ["-map", "[a]", "-c:a", "pcm_s16le"]
        return [*cmd, "-t", str(plan.length), str(out)]
    cmd += [
        "-c:v",
        "libx264",
        "-preset",
        preset,
        "-profile:v",
        "high",
        "-level",
        "4.2" if fps > 30 else "4.1",
        "-crf",
        str(crf),
        "-maxrate",
        "12M",
        "-bufsize",
        "24M",
        "-g",
        str(fps),
        "-x264-params",
        "open-gop=0:scenecut=0",
    ]
    if audio_input is not None:
        cmd += ["-map", "[a]", "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2"]
    cmd += ["-t", str(plan.output_duration), "-movflags", "+faststart", str(out)]
    return cmd


def run_ffmpeg(
    cmd: list[str],
    *,
    total_s: float,
    stage: str,
    progress: ProgressFn | None,
    cancel: threading.Event | None,
) -> None:
    """Run an ffmpeg command; with progress/cancel, parse -progress output and allow cancellation."""
    if progress is None and cancel is None:
        subprocess.run(cmd, check=True)
        return
    cmd = [a for a in cmd if a != "-stats"]
    cmd[1:1] = ["-nostats", "-progress", "pipe:1"]
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err, text=True)
        assert proc.stdout is not None
        stopper: threading.Thread | None = None
        if cancel is not None:

            def watch() -> None:
                while proc.poll() is None:
                    if cancel.wait(0.5):
                        proc.terminate()
                        return

            stopper = threading.Thread(target=watch, daemon=True)
            stopper.start()
        for line in proc.stdout:
            key, _, value = line.strip().partition("=")
            if key == "out_time_us" and value.isdigit() and progress is not None and total_s > 0:
                progress(stage, min(1.0, int(value) / 1e6 / total_s))
        rc = proc.wait()
        if stopper is not None:
            stopper.join(timeout=1)
        if cancel is not None and cancel.is_set():
            raise ImportCancelled("import cancelled")
        if rc != 0:
            err.seek(0)
            tail = err.read()[-600:].decode(errors="replace").strip()
            raise subprocess.CalledProcessError(rc, cmd, stderr=tail)
    if progress is not None:
        progress(stage, 1.0)


def two_step_encode(
    ns: ImportOptions,
    tmp: Path,
    video: Path,
    plan: Plan,
    use_source_audio: bool,
    progress: ProgressFn | None = None,
    cancel: threading.Event | None = None,
) -> None:
    """Fallback: first a constant-frame-rate intermediate, then the crossfade from it."""
    mid = tmp / "intermediate.mkv"
    try:
        run_ffmpeg(
            ffmpeg_command(
                ns.ffmpeg,
                ns.video,
                mid,
                Plan(start=plan.start, length=plan.length, crossfade=0.0),
                audio=ns.audio,
                use_source_audio=use_source_audio,
                fps=ns.fps,
                max_height=ns.max_height,
                gain_db=ns.audio_gain,
                preset="ultrafast",
                crf=12,
                intermediate=True,
            ),
            total_s=plan.length,
            stage="normalise",
            progress=progress,
            cancel=cancel,
        )
        has_audio = ns.audio is not None or use_source_audio
        run_ffmpeg(
            ffmpeg_command(
                ns.ffmpeg,
                mid,
                video,
                Plan(start=0.0, length=plan.length, crossfade=plan.crossfade),
                audio=None,
                use_source_audio=has_audio,
                fps=ns.fps,
                max_height=ns.max_height,
                gain_db=0.0,
                preset=ns.preset,
                crf=ns.crf,
            ),
            total_s=plan.output_duration,
            stage="encode",
            progress=progress,
            cancel=cancel,
        )
    finally:
        mid.unlink(missing_ok=True)


def build_manifest(ns: ImportOptions, video: Path, plan: Plan, has_audio: bool, height: int) -> dict[str, Any]:
    lic: dict[str, Any] = {"spdx": ns.license, "creator": ns.creator}
    if ns.source_url:
        lic["source_url"] = ns.source_url
    if ns.attribution:
        lic["attribution"] = ns.attribution
    return {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "id": ns.id,
        "name": ns.name or ns.id.replace("-", " ").capitalize(),
        "description": ns.description or f"Imported from {ns.video.name}",
        "category": ns.category,
        "synthetic": False,
        "tags": ["imported"],
        "media": {
            "video": {
                "path": "video.mp4",
                "sha256": sha256_file(video),
                "codec": "h264",
                "height": height,
                "fps": ns.fps,
                "duration": round(plan.output_duration, 3),
            },
            "preview": "preview.jpg",
        },
        "playback": {"loop": True, "video_audio": has_audio},
        "license": lic,
    }


def _height(ffprobe: str, path: Path) -> int:
    out = subprocess.run(
        [ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=height", "-of", "csv=p=0", path],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    return int(out)


def _chown_tree(path: Path, user: str, group: str) -> None:
    try:
        uid = pwd.getpwnam(user).pw_uid
        gid = grp.getgrnam(group).gr_gid
    except KeyError:
        return
    for p in [path, *path.rglob("*")]:
        os.chown(p, uid, gid, follow_symlinks=False)


def scene_owner() -> str:
    """User that should own imported scenes: the web service user if installed (so the
    web UI can delete them), otherwise the player user."""
    for user in ("emberos-web", "emberos"):
        try:
            pwd.getpwnam(user)
        except KeyError:
            continue
        return user
    return "root"


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="emberos-import", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("video", type=Path, help="source video file")
    ap.add_argument("--id", required=True, help="scene id: lowercase letters, digits and '-'")
    ap.add_argument("--name", help="display name (default: from id)")
    ap.add_argument("--description")
    ap.add_argument("--category", default="fireplace", choices=CATEGORIES)
    ap.add_argument("--start", type=float, default=0.0, help="start of the segment in the source (s)")
    ap.add_argument("--duration", type=float, help="segment length to use (s); default: to the end")
    ap.add_argument("--crossfade", type=float, default=1.0, help="loop crossfade length (s); 0 = hard cut")
    ap.add_argument("--audio", type=Path, help="audio file to use instead of the video's own sound (looped)")
    ap.add_argument("--no-audio", action="store_true", help="drop all audio")
    ap.add_argument("--audio-gain", type=float, default=0.0, help="audio gain in dB (e.g. 6)")
    ap.add_argument("--fps", type=int, default=30, choices=(25, 30, 50, 60))
    ap.add_argument("--max-height", type=int, default=1080, choices=(720, 1080))
    ap.add_argument("--preset", default="fast", choices=X264_PRESETS, help="x264 speed/size trade-off")
    ap.add_argument("--crf", type=int, default=20, help="x264 quality (lower = better, 16-26)")
    ap.add_argument("--license", default="LicenseRef-personal-use", help="SPDX id of the media license")
    ap.add_argument("--creator", default="unknown", help="who made the footage")
    ap.add_argument("--source-url", help="where the footage came from")
    ap.add_argument("--attribution", help="attribution text required by the license")
    ap.add_argument("--out", type=Path, help="scene library directory (default: user scenes)")
    ap.add_argument("--force", action="store_true", help="replace an existing scene with this id")
    ap.add_argument("--play", action="store_true", help="switch the player to the new scene")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--ffprobe", default="ffprobe")
    return ap.parse_args(argv)


def options_from_args(ns: argparse.Namespace) -> ImportOptions:
    known = ImportOptions.__dataclass_fields__
    return ImportOptions(**{k: v for k, v in vars(ns).items() if k in known})


def validate_args(ns: ImportOptions) -> None:
    if not SCENE_ID_RE.match(ns.id):
        raise ImportError_("--id must be 2-64 chars: lowercase letters, digits and '-', starting with a letter/digit")
    if not ns.video.is_file():
        raise ImportError_(f"video not found: {ns.video}")
    if ns.video.suffix.lower() not in VIDEO_EXTS | {".avi", ".mts", ".m2ts", ".ts"}:
        raise ImportError_(f"unsupported video file type {ns.video.suffix!r}")
    if ns.audio is not None:
        if ns.no_audio:
            raise ImportError_("--audio and --no-audio are mutually exclusive")
        if not ns.audio.is_file():
            raise ImportError_(f"audio not found: {ns.audio}")
        if ns.audio.suffix.lower() not in AUDIO_EXTS:
            raise ImportError_(f"unsupported audio file type {ns.audio.suffix!r}")
    if not 10 <= ns.crf <= 35:
        raise ImportError_("--crf must be between 10 and 35")
    if not -30 <= ns.audio_gain <= 30:
        raise ImportError_("--audio-gain must be between -30 and 30 dB")
    if not _SPDX_RE.match(ns.license):
        raise ImportError_("--license must be an SPDX identifier or LicenseRef-*")


def run(
    ns: ImportOptions,
    library: Path | None = None,
    *,
    progress: ProgressFn | None = None,
    cancel: threading.Event | None = None,
    say: Callable[[str], None] = print,
) -> Path:
    """Import a video as a scene. Raises ImportError_, ImportCancelled, ManifestError or
    subprocess.CalledProcessError. With progress/cancel, ffmpeg output is parsed instead of shown."""
    validate_args(ns)
    for tool in (ns.ffmpeg, ns.ffprobe):
        if shutil.which(tool) is None:
            raise ImportError_(f"{tool} not found")
    paths = Paths.from_env()
    library = library or paths.user_scenes_dir
    target: Path = library / str(ns.id)
    if not SCENE_ID_RE.match(ns.id):  # also checked in validate_args; keeps paths safe
        raise ImportError_("invalid scene id")
    if target.exists() and not ns.force:
        raise ImportError_(f"scene {ns.id!r} already exists in {library} (use --force to replace it)")
    if (paths.builtin_scenes_dir / ns.id).exists():
        raise ImportError_(f"{ns.id!r} is a built-in scene id; choose another id")

    info = probe(ns.ffprobe, ns.video)
    plan = make_plan(info["duration"], ns.start, ns.duration, ns.crossfade)
    use_source_audio = info["has_audio"] and ns.audio is None and not ns.no_audio
    has_audio = ns.audio is not None or use_source_audio

    library.mkdir(parents=True, exist_ok=True)
    tmp = library / f".{ns.id}.import"
    shutil.rmtree(tmp, ignore_errors=True)
    # No setgid bit here: the service runs with RestrictSUIDSGID=yes (EPERM). New directories
    # inherit setgid and group emberos from the library directory (2770) instead.
    tmp.mkdir(mode=0o770 if os.geteuid() != 0 else 0o755)
    try:
        video = tmp / "video.mp4"
        say(
            f"encoding {plan.output_duration:.1f} s loop ({ns.max_height}p{ns.fps}, crossfade {plan.crossfade} s, "
            f"audio: {'external' if ns.audio else 'source' if use_source_audio else 'none'}) ..."
        )
        cmd = ffmpeg_command(
            ns.ffmpeg,
            ns.video,
            video,
            plan,
            audio=ns.audio,
            use_source_audio=use_source_audio,
            fps=ns.fps,
            max_height=ns.max_height,
            gain_db=ns.audio_gain,
            preset=ns.preset,
            crf=ns.crf,
        )
        try:
            run_ffmpeg(cmd, total_s=plan.output_duration, stage="encode", progress=progress, cancel=cancel)
        except subprocess.CalledProcessError:
            if plan.crossfade <= 0:
                raise
            say("one-step encode failed; retrying in two steps (normalise, then crossfade) ...")
            two_step_encode(ns, tmp, video, plan, use_source_audio, progress, cancel)
        subprocess.run(
            [
                *(ns.ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-ss", "1", "-i", str(video)),
                *("-frames:v", "1", "-vf", "scale=640:-2", "-q:v", "4", str(tmp / "preview.jpg")),
            ],
            check=True,
        )
        manifest = build_manifest(ns, video, plan, has_audio, _height(ns.ffprobe, video))
        (tmp / MANIFEST_NAME).write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", "utf-8")
        load_scene(tmp)  # validate before installing
        if os.geteuid() == 0:
            # CLI run as root: hand the scene to the service users (group emberos reads it)
            for f in tmp.iterdir():
                f.chmod(0o640)
            tmp.chmod(0o2750)
            _chown_tree(tmp, scene_owner(), "emberos")
        else:
            for f in tmp.iterdir():
                f.chmod(0o660)
        if target.exists():
            shutil.rmtree(target)
        tmp.rename(target)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return target


def main(argv: list[str] | None = None) -> int:
    ns = parse_args(argv)
    try:
        target = run(options_from_args(ns), ns.out)
    except ImportError_ as exc:
        print(f"emberos-import: {exc}", file=sys.stderr)
        return 2
    except ManifestError as exc:
        print(f"emberos-import: generated manifest is invalid: {exc}", file=sys.stderr)
        return 1
    except subprocess.CalledProcessError as exc:
        print(f"emberos-import: {Path(str(exc.cmd[0])).name} failed (exit {exc.returncode})", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("emberos-import: interrupted", file=sys.stderr)
        return 130
    print(f"scene installed: {target}")
    if ns.play:
        try:
            reply = request(Paths.from_env().control_socket, "scene", {"id": ns.id})
        except OSError as exc:
            print(f"could not switch scene ({exc}); run: emberctl scene {ns.id}", file=sys.stderr)
            return 0
        if reply.get("ok"):
            print(f"now playing {ns.id}")
        else:
            err = reply.get("error", {})
            print(f"player refused the scene: {err.get('code')}: {err.get('message')}", file=sys.stderr)
            return 1
    else:
        print(f"play it with: emberctl scene {ns.id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
