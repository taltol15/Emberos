"""emberos-diag: collect a diagnostic report for troubleshooting and hardware validation.

Read-only. Runs only fixed commands (no shell, timeouts). Output contains no
secrets: no Wi-Fi credentials, no keys, no network addresses beyond the
hostname.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from . import __version__
from .config import load_config
from .control import request
from .display import list_connectors
from .paths import Paths

THROTTLE_BITS = {
    0: "under-voltage detected now",
    1: "arm frequency capped now",
    2: "throttled now",
    3: "soft temperature limit active now",
    16: "under-voltage has occurred",
    17: "arm frequency capping has occurred",
    18: "throttling has occurred",
    19: "soft temperature limit has occurred",
}


def run(argv: list[str], timeout: float = 5.0) -> str | None:
    if shutil.which(argv[0]) is None:
        return None
    try:
        out = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return (out.stdout + out.stderr).strip()


def read(path: str | Path) -> str | None:
    try:
        return Path(path).read_text(errors="replace").strip().strip("\x00")
    except OSError:
        return None


def decode_throttled(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    m = re.search(r"throttled=(0x[0-9a-fA-F]+)", raw)
    if not m:
        return None
    value = int(m.group(1), 16)
    return {"raw": m.group(1), "flags": [msg for bit, msg in THROTTLE_BITS.items() if value & (1 << bit)]}


def cpu_temperature() -> float | None:
    raw = read("/sys/class/thermal/thermal_zone0/temp")
    try:
        return round(int(raw) / 1000, 1) if raw else None
    except ValueError:
        return None


def meminfo() -> dict[str, int]:
    result: dict[str, int] = {}
    for line in (read("/proc/meminfo") or "").splitlines():
        key, _, rest = line.partition(":")
        parts = rest.split()
        if parts and parts[0].isdigit():
            result[key] = int(parts[0])  # kB
    return result


def v4l2_devices() -> list[dict[str, str]]:
    devs = []
    base = Path("/sys/class/video4linux")
    if base.is_dir():
        for d in sorted(base.iterdir()):
            devs.append({"device": f"/dev/{d.name}", "name": read(d / "name") or "?"})
    return devs


def collect(paths: Paths) -> dict[str, Any]:
    mem = meminfo()
    os_release = {}
    for line in (read("/etc/os-release") or "").splitlines():
        k, _, v = line.partition("=")
        os_release[k] = v.strip('"')
    report: dict[str, Any] = {
        "emberos_version": __version__,
        "collected_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "hostname": platform.node(),
        "hardware": {
            "model": read("/proc/device-tree/model"),
            "machine": platform.machine(),
            "cpus": os.cpu_count(),
        },
        "os": {
            "pretty_name": os_release.get("PRETTY_NAME"),
            "codename": os_release.get("VERSION_CODENAME"),
            "kernel": platform.release(),
            "kernel_build": read("/proc/version"),
            "issue": read("/etc/rpi-issue"),
        },
        "firmware": {
            "version": run(["vcgencmd", "version"]),
            "bootloader": run(["vcgencmd", "bootloader_version"]),
        },
        "power_thermal": {
            "temperature_c": cpu_temperature(),
            "throttled": decode_throttled(run(["vcgencmd", "get_throttled"])),
            "arm_clock": run(["vcgencmd", "measure_clock", "arm"]),
        },
        "memory_kb": {k: mem.get(k) for k in ("MemTotal", "MemAvailable", "Cached", "CmaTotal", "CmaFree")},
        "storage": {},
        "display": [
            {"connector": f"card{c.card}-{c.name}", "status": c.status, "modes": list(c.modes[:10])}
            for c in list_connectors(paths.sysfs_drm)
        ],
        "audio": {
            "cards": read(paths.proc_asound_cards),
            "pcm": [ln for ln in (run(["aplay", "-L"]) or "").splitlines() if ln and not ln.startswith(" ")],
        },
        "video_decoders": v4l2_devices(),
        "kms_config": {
            "config_txt_overlays": [
                ln.strip()
                for ln in (read("/boot/firmware/config.txt") or "").splitlines()
                if ln.strip().startswith(("dtoverlay", "hdmi", "gpu_mem", "max_framebuffers", "disable_"))
            ],
            "cmdline": read("/boot/firmware/cmdline.txt"),
        },
        "software": {
            "python": platform.python_version(),
            "mpv": (run(["mpv", "--version"]) or "").splitlines()[:3] or None,
            "mpv_hwdec": run(["mpv", "--hwdec=help"]),
            "ffmpeg": (run(["ffmpeg", "-hide_banner", "-version"]) or "").splitlines()[:1] or None,
            "ffmpeg_hwaccels": run(["ffmpeg", "-hide_banner", "-hwaccels"]),
        },
        "services": {
            name: run(["systemctl", "is-active", name])
            for name in ("emberos-player.service", "ssh.service", "avahi-daemon.service")
        },
        "config_errors": list(load_config(paths.config_file).errors),
    }
    for label, p in (("root", Path("/")), ("state", paths.state_dir)):
        try:
            du = shutil.disk_usage(p)
            report["storage"][label] = {"total_mb": du.total // 2**20, "free_mb": du.free // 2**20}
        except OSError:
            report["storage"][label] = None
    try:
        reply = request(paths.control_socket, "status", timeout=5)
        report["player"] = reply.get("result")
    except (OSError, ValueError) as exc:
        report["player"] = {"unavailable": str(exc)}
    return report


def to_text(r: dict[str, Any]) -> str:
    out = [f"EmberOS diagnostic report ({r['collected_at']})", "=" * 60]

    def section(title: str, value: Any) -> None:
        out.append(f"\n## {title}")
        if isinstance(value, (dict, list)):
            out.append(json.dumps(value, indent=2, ensure_ascii=False))
        else:
            out.append(str(value))

    for key in (
        "hardware",
        "os",
        "firmware",
        "power_thermal",
        "memory_kb",
        "storage",
        "display",
        "audio",
        "video_decoders",
        "kms_config",
        "software",
        "services",
        "config_errors",
        "player",
    ):
        section(key, r.get(key))
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="emberos-diag", description="Collect EmberOS diagnostics")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--output", type=Path)
    ns = ap.parse_args(argv)
    report = collect(Paths.from_env())
    text = json.dumps(report, indent=2, ensure_ascii=False) if ns.json else to_text(report)
    if ns.output:
        ns.output.write_text(text)
        print(f"written to {ns.output}")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
