"""emberos-bench: reproducible playback benchmark.

Runs mpv directly on the display (the emberos-player service must be stopped)
for each requested variant (vo + hwdec + extra mpv options) and samples,
every --interval seconds:

* mpv: hwdec-current, codec, time-pos, vo/decoder dropped frames (accumulated
  across loop restarts: mpv resets its counters when a looped file restarts),
  display-fps, estimated-vf-fps, mistimed/delayed frame counts,
* the mpv process: CPU (utime+stime from /proc/<pid>/stat), RSS and PSS
  (/proc/<pid>/smaps_rollup),
* the system: total CPU from /proc/stat, MemTotal-MemAvailable (excludes
  page cache), Cached, SoC temperature, vcgencmd throttling flags,
* loop boundaries (time-pos wrap) and frame drops within +-1 s of them.

Results are written as JSON (raw samples + summary) and Markdown. Nothing is
estimated: a value that could not be measured is reported as null.
Fields the tool cannot know (power supply, cooling, storage) are taken from
the command line and default to "NOT RECORDED".
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import statistics
import sys
import tempfile
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from . import diagnostics
from .config import load_config, validate_mpv_extra_args
from .display import hdmi_alsa_device, list_connectors, select_output
from .paths import Paths
from .player.base import DropCounter, MediaSpec, PlayerError
from .player.mpv import MpvBackend, build_mpv_args

CLK_TCK = os.sysconf("SC_CLK_TCK")
NCPU = os.cpu_count() or 1

# Extra mpv properties sampled by the benchmark only.
_EXTRA_PROPS = ("display-fps", "estimated-vf-fps", "mistimed-frame-count", "vo-delayed-frame-count")


@dataclass(frozen=True)
class Variant:
    name: str
    hwdec: str
    vo: str | None = None  # None: from config
    render_profile: str | None = None  # None: from config; "fast" | "none"
    extra: tuple[str, ...] = ()


# Raspberry Pi 4 candidate matrix (see docs/benchmarks/methodology.md).
PI4_MATRIX: tuple[Variant, ...] = (
    Variant("gpu+v4l2m2m-copy", "v4l2m2m-copy", "gpu", "none"),
    Variant("gpu+v4l2m2m", "v4l2m2m", "gpu", "none"),
    Variant("gpu+v4l2m2m-copy+fast", "v4l2m2m-copy", "gpu", "fast"),
    Variant("gpu+v4l2m2m+fast", "v4l2m2m", "gpu", "fast"),
    Variant("gpu+v4l2m2m+resample", "v4l2m2m", "gpu", "none", ("--video-sync=display-resample",)),
    Variant("gpu-next+v4l2m2m", "v4l2m2m", "gpu-next", "none"),
    Variant("gpu-next+v4l2m2m+fast", "v4l2m2m", "gpu-next", "fast"),
    Variant("drm+v4l2m2m", "v4l2m2m", "drm"),
    Variant("gpu+software", "no", "gpu", "none"),
)

# Benchmark-only options that the player config deliberately rejects.
_BENCH_ONLY_ARGS = frozenset({"--profile=fast"})


def check_bench_args(args: list[str]) -> list[str]:
    """Return error messages for --mpv-arg values (same rules as player.extra_args)."""
    rest = [a for a in args if a not in _BENCH_ONLY_ARGS]
    _, errors = validate_mpv_extra_args(rest)
    return [e.replace("player.extra_args", "--mpv-arg") for e in errors]


def accumulate_drops(samples: list[dict[str, Any]]) -> None:
    """Add vo_drops_total/dec_drops_total to samples (counters reset on loop)."""
    vo, dec = DropCounter(), DropCounter()
    for s in samples:
        s["vo_drops_total"] = vo.feed(s.get("vo_drops"))
        s["dec_drops_total"] = dec.feed(s.get("dec_drops"))


def proc_cpu_ticks(pid: int) -> int | None:
    raw = diagnostics.read(f"/proc/{pid}/stat")
    if not raw:
        return None
    fields = raw.rsplit(")", 1)[1].split()
    return int(fields[11]) + int(fields[12])  # utime + stime


def proc_mem_kb(pid: int) -> dict[str, int | None]:
    out: dict[str, int | None] = {"rss": None, "pss": None}
    for line in (diagnostics.read(f"/proc/{pid}/smaps_rollup") or "").splitlines():
        key, _, rest = line.partition(":")
        if key in ("Rss", "Pss"):
            out[key.lower()] = int(rest.split()[0])
    return out


def system_cpu() -> tuple[int, int] | None:
    line = (diagnostics.read("/proc/stat") or "").splitlines()[:1]
    if not line:
        return None
    vals = [int(x) for x in line[0].split()[1:]]
    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
    return sum(vals), idle


async def run_one(args: list[str], sock: Path, media: Path, duration: float, interval: float) -> dict[str, Any]:
    backend = MpvBackend(args, sock, ipc_timeout=5)
    samples: list[dict[str, Any]] = []
    loops: list[dict[str, Any]] = []
    error = None
    try:
        await backend.start()
        await backend.load(MediaSpec(video=media))
        pid = backend.pid
        assert pid is not None
        await asyncio.sleep(2.0)  # warm-up, excluded from measurement
        t0 = time.monotonic()
        last_ticks = proc_cpu_ticks(pid)
        last_sys = system_cpu()
        last_t = t0
        last_pos = None
        while time.monotonic() - t0 < duration:
            await asyncio.sleep(interval)
            now = time.monotonic()
            probe = await backend.probe()
            extra = dict(zip(_EXTRA_PROPS, await asyncio.gather(*(backend.get(p) for p in _EXTRA_PROPS)), strict=True))
            ticks = proc_cpu_ticks(pid)
            sys_cpu = system_cpu()
            mem = proc_mem_kb(pid)
            meminfo = diagnostics.meminfo()
            dt = now - last_t
            proc_pct = None
            if ticks is not None and last_ticks is not None:
                proc_pct = (ticks - last_ticks) / CLK_TCK / dt / NCPU * 100
            sys_pct = None
            if sys_cpu and last_sys and sys_cpu[0] > last_sys[0]:
                total = sys_cpu[0] - last_sys[0]
                sys_pct = (1 - (sys_cpu[1] - last_sys[1]) / total) * 100
            sample: dict[str, Any] = {
                "t": round(now - t0, 2),
                "pos": probe.time_pos,
                "hwdec": probe.hwdec,
                "codec": probe.video_codec,
                "vo_drops": probe.dropped_frames,
                "dec_drops": probe.decoder_dropped_frames,
                "display_fps": extra["display-fps"],
                "est_vf_fps": extra["estimated-vf-fps"],
                "mistimed": extra["mistimed-frame-count"],
                "vo_delayed": extra["vo-delayed-frame-count"],
                "proc_cpu_pct_of_total": round(proc_pct, 2) if proc_pct is not None else None,
                "sys_cpu_pct_of_total": round(sys_pct, 2) if sys_pct is not None else None,
                "rss_kb": mem["rss"],
                "pss_kb": mem["pss"],
                "sys_used_kb": (meminfo["MemTotal"] - meminfo["MemAvailable"]) if "MemAvailable" in meminfo else None,
                "cached_kb": meminfo.get("Cached"),
                "temp_c": diagnostics.cpu_temperature(),
            }
            samples.append(sample)
            if last_pos is not None and probe.time_pos is not None and probe.time_pos + 0.5 < last_pos:
                loops.append({"t": sample["t"]})
            last_pos = probe.time_pos
            last_ticks, last_sys, last_t = ticks, sys_cpu, now
    except PlayerError as exc:
        error = str(exc)
    finally:
        await backend.terminate()

    accumulate_drops(samples)
    # frame drops within +-1 s of each loop boundary
    for lp in loops:
        window = [s for s in samples if abs(s["t"] - lp["t"]) <= 1.0]
        drops = [s["vo_drops_total"] + s["dec_drops_total"] for s in window]
        lp["drops_in_window"] = (max(drops) - min(drops)) if drops else None
    return {"samples": samples, "loops": loops, "error": error}


def summarize(run: dict[str, Any]) -> dict[str, Any]:
    s = run["samples"]

    def col(key: str) -> list[float]:
        return [x[key] for x in s if isinstance(x.get(key), (int, float))]

    def stats(key: str) -> dict[str, float | None]:
        v = col(key)
        return {
            "avg": round(statistics.fmean(v), 2) if v else None,
            "max": round(max(v), 2) if v else None,
            "min": round(min(v), 2) if v else None,
        }

    first, last = (s[0], s[-1]) if s else ({}, {})
    span = (last["t"] - first["t"]) if len(s) > 1 else 0.0
    vo_drops = (last["vo_drops_total"] - first["vo_drops_total"]) if s else None
    dec_drops = (last["dec_drops_total"] - first["dec_drops_total"]) if s else None
    return {
        "samples": len(s),
        "error": run["error"],
        "hwdec_values_seen": sorted({str(x["hwdec"]) for x in s}),
        "codec": last.get("codec"),
        "proc_cpu_pct_of_total": stats("proc_cpu_pct_of_total"),
        "sys_cpu_pct_of_total": stats("sys_cpu_pct_of_total"),
        "rss_kb": stats("rss_kb"),
        "pss_kb": stats("pss_kb"),
        "sys_used_kb_excl_cache": stats("sys_used_kb"),
        "temp_c": stats("temp_c"),
        "measured_span_s": round(span, 2),
        "vo_drops_during_run": vo_drops,
        "decoder_drops_during_run": dec_drops,
        "vo_drops_per_s": round(vo_drops / span, 2) if vo_drops is not None and span > 0 else None,
        "display_fps": last.get("display_fps"),
        "estimated_vf_fps": stats("est_vf_fps"),
        "loop_boundaries_observed": len(run["loops"]),
        "loop_boundaries_with_drops": sum(1 for lp in run["loops"] if lp.get("drops_in_window")),
    }


def markdown(result: dict[str, Any]) -> str:
    meta = result["metadata"]
    lines = [
        f"# EmberOS playback benchmark - {meta['started_at']}",
        "",
        "| Field | Value |",
        "|---|---|",
    ]
    for k in (
        "emberos_version",
        "hardware_model",
        "os",
        "kernel",
        "firmware",
        "power_supply",
        "cooling",
        "storage",
        "display_connector",
        "display_mode",
        "media",
        "media_codec",
        "duration_s",
        "vo",
        "render_profile",
        "audio_device",
        "mpv_extra_args",
    ):
        lines.append(f"| {k} | {str(meta.get(k)).replace('|', '/')} |")
    lines += [
        "",
        "| variant | hwdec seen | proc CPU avg/max % | RSS max MB | PSS max MB | "
        "temp max C | vo drops (/s) | dec drops | est. fps avg/min | loops (with drops) | error |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for name, r in result["runs"].items():
        sm = r["summary"]
        rss = sm["rss_kb"]["max"]
        pss = sm["pss_kb"]["max"]
        lines.append(
            f"| {name} | {', '.join(sm['hwdec_values_seen'])} | {sm['proc_cpu_pct_of_total']['avg']}/"
            f"{sm['proc_cpu_pct_of_total']['max']} | {round(rss / 1024, 1) if rss else None} | "
            f"{round(pss / 1024, 1) if pss else None} | {sm['temp_c']['max']} | {sm['vo_drops_during_run']} "
            f"({sm['vo_drops_per_s']}) | {sm['decoder_drops_during_run']} | {sm['estimated_vf_fps']['avg']}/"
            f"{sm['estimated_vf_fps']['min']} | {sm['loop_boundaries_observed']} "
            f"({sm['loop_boundaries_with_drops']}) | {sm['error'] or ''} |"
        )
    lines += [
        "",
        f"Throttling flags at end: {meta.get('throttled_after')}",
        "",
        "Drop counts are accumulated across loop restarts (mpv resets them per loop).",
        "CPU % is relative to total capacity of all cores (100% = all cores busy).",
        "Memory 'sys used' = MemTotal - MemAvailable (page cache excluded).",
        "Visual loop quality (black flash / audible gap) must be judged by a person: "
        "record it in the hardware test report.",
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="emberos-bench", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--media", type=Path, required=True)
    ap.add_argument(
        "--hwdec",
        action="append",
        default=[],
        help="hwdec candidate with the configured vo (repeatable). Default: v4l2m2m-copy, v4l2m2m, no",
    )
    ap.add_argument("--matrix", action="store_true", help="run the Raspberry Pi 4 candidate matrix")
    ap.add_argument(
        "--mpv-arg", action="append", default=[], help="extra mpv option for every run, e.g. --mpv-arg=--profile=fast"
    )
    ap.add_argument("--duration", type=float, default=120.0)
    ap.add_argument("--interval", type=float, default=0.5)
    ap.add_argument("--vo", default=None, help="override vo (default from config)")
    ap.add_argument("--power-supply", default="NOT RECORDED")
    ap.add_argument("--cooling", default="NOT RECORDED")
    ap.add_argument("--storage", default="NOT RECORDED")
    ap.add_argument("--out", type=Path, default=Path("."))
    ap.add_argument("--force", action="store_true", help="run even if emberos-player is active")
    ns = ap.parse_args(argv)

    if not ns.media.is_file():
        print(f"media not found: {ns.media}", file=sys.stderr)
        return 1
    if not ns.force and diagnostics.run(["systemctl", "is-active", "emberos-player.service"]) == "active":
        print("emberos-player.service is running; stop it first: sudo systemctl stop emberos-player", file=sys.stderr)
        return 1
    arg_errors = check_bench_args(ns.mpv_arg)
    if arg_errors:
        print("\n".join(arg_errors), file=sys.stderr)
        return 2
    if ns.matrix and ns.hwdec:
        print("--matrix and --hwdec are mutually exclusive", file=sys.stderr)
        return 2
    if shutil.which("mpv") is None:
        print("mpv not installed", file=sys.stderr)
        return 1

    paths = Paths.from_env()
    cfg = load_config(paths.config_file)
    pc = cfg.player if ns.vo is None else replace(cfg.player, vo=ns.vo)
    output = select_output(list_connectors(paths.sysfs_drm), pc.drm_device, pc.drm_connector)
    # same audio routing as the daemon, so results match the appliance
    audio: str | None = pc.audio_device
    if audio == "auto":
        audio = hdmi_alsa_device(output, paths.proc_asound_cards) or None
    if ns.matrix:
        variants = list(PI4_MATRIX)
    else:
        variants = [Variant(hw, hw) for hw in ns.hwdec or ["v4l2m2m-copy", "v4l2m2m", "no"]]
    diag = diagnostics.collect(paths)
    meta = {
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "emberos_version": diag["emberos_version"],
        "hardware_model": diag["hardware"]["model"],
        "os": diag["os"]["pretty_name"],
        "rpi_issue": diag["os"]["issue"],
        "kernel": diag["os"]["kernel"],
        "firmware": diag["firmware"]["version"],
        "mpv": diag["software"]["mpv"],
        "power_supply": ns.power_supply,
        "cooling": ns.cooling,
        "storage": ns.storage,
        "display_connector": output.name if output else None,
        "display_mode": pc.drm_mode,
        "vo": pc.vo,  # default; matrix variants override it
        "render_profile": pc.render_profile,
        "audio_device": audio,
        "mpv_extra_args": " ".join(ns.mpv_arg) or None,
        "media": str(ns.media),
        "media_codec": diagnostics.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=codec_name,profile,width,height,r_frame_rate,bit_rate",
                "-of",
                "compact",
                str(ns.media),
            ]
        ),
        "duration_s": ns.duration,
        "interval_s": ns.interval,
        "throttled_before": diag["power_thermal"]["throttled"],
    }
    result: dict[str, Any] = {"metadata": meta, "runs": {}}
    with tempfile.TemporaryDirectory(prefix="emberos-bench-") as tmp:
        sock = Path(tmp) / "mpv.sock"
        for v in variants:
            print(f"== {v.name}: {ns.duration:.0f}s ...", flush=True)
            vcfg = replace(
                pc,
                hwdec=v.hwdec,
                vo=v.vo or pc.vo,
                render_profile=v.render_profile or pc.render_profile,
                extra_args=(*pc.extra_args, *v.extra, *ns.mpv_arg),
            )
            args = build_mpv_args(
                vcfg,
                sock,
                volume=cfg.audio.default_volume,
                muted=False,
                drm_device=output.device if output else None,
                drm_connector=output.name if output else None,
                audio_device=audio,
            )
            run = asyncio.run(run_one(args, sock, ns.media, ns.duration, ns.interval))
            run["summary"] = summarize(run)
            run["mpv_args"] = args
            run["variant"] = {
                "vo": vcfg.vo,
                "hwdec": v.hwdec,
                "render_profile": vcfg.render_profile,
                "extra": list(v.extra),
            }
            result["runs"][v.name] = run
            print(json.dumps(run["summary"], indent=2))
            time.sleep(3)
    meta["throttled_after"] = diagnostics.decode_throttled(diagnostics.run(["vcgencmd", "get_throttled"]))
    ns.out.mkdir(parents=True, exist_ok=True)
    stem = ns.out / f"bench-{time.strftime('%Y%m%d-%H%M%S')}"
    stem.with_suffix(".json").write_text(json.dumps(result, indent=2))
    stem.with_suffix(".md").write_text(markdown(result))
    print(f"results: {stem}.json, {stem}.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
