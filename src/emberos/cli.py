"""emberctl: local command-line control of the EmberOS player."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from . import __version__
from .control import request
from .paths import Paths


def _fmt_time(v: Any) -> str:
    if not isinstance(v, (int, float)):
        return "-"
    return f"{int(v // 60):02d}:{v % 60:05.2f}"


def print_status(st: dict[str, Any]) -> None:
    p = st["player"]
    scene = st.get("scene") or {}
    lines = [
        f"EmberOS {st['version']}",
        f"  state            {st['state']}",
        f"  scene            {scene.get('id', '-')}" + ("  (SYNTHETIC TEST SCENE)" if scene.get("synthetic") else ""),
        f"  desired scene    {st['desired_scene']}",
        f"  fallback         {'yes - ' + str(st['fallback_reason']) if st['fallback_active'] else 'no'}",
        f"  position         {_fmt_time(p['position'])} / {_fmt_time(p['duration'])}",
        f"  volume           {st['user']['volume']}{' (muted)' if st['user']['muted'] else ''}",
        f"  video            {p['video_codec'] or '-'} {p['width'] or '?'}x{p['height'] or '?'}"
        f" @ {p['fps'] or '?'} fps",
        f"  hwdec            {p['hwdec'] or '-'}  (hardware decoding: {p['hardware_decoding']})",
        f"  dropped frames   vo={p['dropped_frames']} decoder={p['decoder_dropped_frames']}"
        f" (since scene start, {p.get('playing_for') or 0:.0f}s ago)",
        f"  display          {st['display']['connector'] or 'none'} {st['display']['device'] or ''}",
        f"  restarts         {st['health']['total_restarts']} (last error: {st['health']['last_error'] or '-'})",
        f"  warnings         {', '.join(st['warnings']) or 'none'}",
    ]
    print("\n".join(lines))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="emberctl", description="Control the EmberOS player")
    ap.add_argument("--version", action="version", version=__version__)
    ap.add_argument("--json", action="store_true", help="print raw JSON")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("scenes")
    sub.add_parser("play")
    sub.add_parser("pause")
    sub.add_parser("stop")
    sub.add_parser("restart-player")
    v = sub.add_parser("volume")
    v.add_argument("level", type=int)
    m = sub.add_parser("mute")
    m.add_argument("value", choices=["on", "off", "toggle"])
    f = sub.add_parser("fit")
    f.add_argument("mode", choices=["fit", "fill", "stretch"])
    s = sub.add_parser("scene")
    s.add_argument("id")
    c = sub.add_parser("clock", help="show or change the on-screen clock")
    c.add_argument("mode", nargs="?", choices=["off", "always", "interval"])
    c.add_argument("--every", type=int, metavar="MIN", help="interval mode: minutes between appearances")
    c.add_argument("--for", dest="duration", type=int, metavar="SEC", help="interval mode: seconds shown")
    ns = ap.parse_args(argv)

    args: dict[str, Any] = {}
    if ns.cmd == "volume":
        args = {"volume": ns.level}
    elif ns.cmd == "mute":
        args = {"muted": {"on": True, "off": False}.get(ns.value, "toggle")}
    elif ns.cmd == "fit":
        args = {"fit": ns.mode}
    elif ns.cmd == "scene":
        args = {"id": ns.id}
    elif ns.cmd == "clock":
        change: dict[str, Any] = {}
        if ns.mode:
            change["mode"] = ns.mode
        if ns.every is not None:
            change["interval_minutes"] = ns.every
        if ns.duration is not None:
            change["duration_seconds"] = ns.duration
        args = {"clock": change or None}

    sock = Paths.from_env().control_socket
    try:
        reply = request(sock, ns.cmd, args)
    except PermissionError:
        print(f"emberctl: permission denied on {sock} (run with sudo or join group 'emberos')", file=sys.stderr)
        return 2
    except (FileNotFoundError, ConnectionRefusedError):
        print(f"emberctl: player service is not running ({sock})", file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        print(f"emberctl: {exc}", file=sys.stderr)
        return 2
    if not reply.get("ok"):
        err = reply.get("error", {})
        print(f"emberctl: {err.get('code')}: {err.get('message')}", file=sys.stderr)
        return 1
    result: Any = reply.get("result")
    if ns.json or ns.cmd not in ("status", "scenes"):
        print(json.dumps(result, indent=2, ensure_ascii=False))
    elif ns.cmd == "status":
        print_status(result)
    else:
        for sc in result["scenes"]:
            flag = " [synthetic]" if sc["synthetic"] else ""
            print(f"{sc['id']:28} {sc['category']:12} {sc['name']}{flag}  ({sc['license']})")
        for bad in result["invalid"]:
            print(f"INVALID {bad['path']}: {bad['error']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
