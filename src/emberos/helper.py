"""emberos-helper: the only EmberOS component that runs as root (ADR-0010).

Socket-activated (``/run/emberos-helper.sock``, group ``emberos-web``, mode 0660).
It accepts one JSON request per connection, only from root or the ``emberos-web``
user (checked with SO_PEERCRED), and only these actions, each with validated
arguments and a fixed argv (never a shell):

    info, reboot, poweroff, set_hostname, set_timezone, timezones,
    wifi_status, wifi_saved, wifi_scan, wifi_connect, wifi_forget, hotspot_start, hotspot_stop

Wi-Fi passwords are written to a root-only NetworkManager keyfile instead of
being passed on a command line (where other local users could read them).
The process exits after a short idle period; systemd starts it again on demand.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import pwd
import re
import secrets
import socket
import struct
import subprocess
import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .paths import Paths

log = logging.getLogger("emberos.helper")

MAX_REQUEST = 8 * 1024
IDLE_EXIT_S = 60.0
CMD_TIMEOUT = 40.0
POWER_COOLDOWN_S = 60.0
ALLOWED_USERS = ("emberos-web",)
HOTSPOT_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
HOTSPOT_CON = "emberos-setup"
HOTSPOT_ADDRESS = "10.42.0.1"
WIFI_CON_PREFIX = "emberos-wifi-"

HOSTNAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
TZ_RE = re.compile(r"^(?:[A-Za-z0-9_+-]+)(?:/[A-Za-z0-9_+-]+){0,2}$")

Runner = Callable[[list[str], float], tuple[int, str]]


class HelperError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


def run_cmd(argv: list[str], timeout: float = CMD_TIMEOUT) -> tuple[int, str]:
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    except FileNotFoundError:
        return 127, f"{argv[0]} not installed"
    except subprocess.TimeoutExpired:
        return 124, f"{argv[0]} timed out"
    return proc.returncode, (proc.stdout + proc.stderr).strip()


# ---------------------------------------------------------------- validation


def valid_hostname(name: Any) -> str:
    if not isinstance(name, str) or not HOSTNAME_RE.match(name) or name in ("localhost",):
        raise HelperError("invalid_argument", "hostname: 1-63 lowercase letters, digits and '-'")
    return name


def valid_timezone(tz: Any, zoneinfo: Path) -> str:
    if not isinstance(tz, str) or not TZ_RE.match(tz) or ".." in tz:
        raise HelperError("invalid_argument", "unknown time zone")
    path = zoneinfo / tz
    if not path.is_file() or zoneinfo.resolve() not in path.resolve().parents:
        raise HelperError("invalid_argument", "unknown time zone")
    return tz


def valid_ssid(ssid: Any) -> str:
    if (
        not isinstance(ssid, str)
        or not 1 <= len(ssid.encode()) <= 32
        or any(ord(c) < 32 or ord(c) == 127 for c in ssid)
    ):
        raise HelperError("invalid_argument", "network name must be 1-32 bytes without control characters")
    return ssid


def valid_psk(psk: Any) -> str | None:
    if psk in (None, ""):
        return None
    if not isinstance(psk, str) or not all(32 <= ord(c) < 127 for c in psk):
        raise HelperError("invalid_argument", "password must be printable ASCII")
    if not (8 <= len(psk) <= 63 or (len(psk) == 64 and all(c in "0123456789abcdefABCDEF" for c in psk))):
        raise HelperError("invalid_argument", "Wi-Fi password must be 8-63 characters")
    return psk


def keyfile_escape(value: str) -> str:
    """Escape a string value for a GKeyFile (NetworkManager keyfile)."""
    out = value.replace("\\", "\\\\")
    if out.startswith(" "):
        out = "\\s" + out[1:]
    return out


def wifi_keyfile(con_id: str, ssid: str, psk: str | None) -> str:
    lines = [
        "[connection]",
        f"id={keyfile_escape(con_id)}",
        f"uuid={uuid.uuid4()}",
        "type=wifi",
        "autoconnect=true",
        "autoconnect-priority=10",
        "",
        "[wifi]",
        "mode=infrastructure",
        f"ssid={keyfile_escape(ssid)}",
        "",
    ]
    if psk is not None:
        lines += ["[wifi-security]", "key-mgmt=wpa-psk", f"psk={keyfile_escape(psk)}", ""]
    lines += ["[ipv4]", "method=auto", "", "[ipv6]", "addr-gen-mode=default", "method=auto", ""]
    return "\n".join(lines)


def hotspot_keyfile(ifname: str, ssid: str, psk: str) -> str:
    """Access point for first setup: WPA2-PSK (CCMP), 2.4 GHz, NAT/DHCP at 10.42.0.1, never
    started automatically by NetworkManager (only by the web service while offline)."""
    return "\n".join(
        [
            "[connection]",
            f"id={HOTSPOT_CON}",
            f"uuid={uuid.uuid4()}",
            "type=wifi",
            f"interface-name={keyfile_escape(ifname)}",
            "autoconnect=false",
            "",
            "[wifi]",
            "mode=ap",
            "band=bg",
            f"ssid={keyfile_escape(ssid)}",
            "",
            "[wifi-security]",
            "key-mgmt=wpa-psk",
            "proto=rsn",
            "pairwise=ccmp",
            "group=ccmp",
            f"psk={keyfile_escape(psk)}",
            "",
            "[ipv4]",
            f"address1={HOTSPOT_ADDRESS}/24",
            "method=shared",
            "",
            "[ipv6]",
            "method=disabled",
            "",
        ]
    )


def con_id_for(ssid: str) -> str:
    """Stable, filesystem-safe connection name for an SSID."""
    import hashlib

    return WIFI_CON_PREFIX + hashlib.sha256(ssid.encode()).hexdigest()[:10]


def split_terse(line: str) -> list[str]:
    """Split one line of ``nmcli -t`` output (``:`` separated, ``\\:`` escaped)."""
    fields, cur, i = [], [], 0
    while i < len(line):
        c = line[i]
        if c == "\\" and i + 1 < len(line):
            cur.append(line[i + 1])
            i += 2
            continue
        if c == ":":
            fields.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        i += 1
    fields.append("".join(cur))
    return fields


def parse_scan(output: str) -> list[dict[str, Any]]:
    best: dict[str, dict[str, Any]] = {}
    for line in output.splitlines():
        parts = split_terse(line)
        if len(parts) < 4:
            continue
        in_use, ssid, signal, security = parts[0], parts[1], parts[2], parts[3]
        if not ssid:
            continue
        try:
            sig = int(signal)
        except ValueError:
            sig = 0
        entry = {"ssid": ssid, "signal": sig, "secure": bool(security and security != "--"), "in_use": in_use == "*"}
        old = best.get(ssid)
        if old is None or sig > old["signal"] or entry["in_use"]:
            entry["in_use"] = entry["in_use"] or bool(old and old["in_use"])
            best[ssid] = entry
    return sorted(best.values(), key=lambda e: (not e["in_use"], -e["signal"]))[:40]


# ---------------------------------------------------------------- actions


@dataclass
class Helper:
    paths: Paths = field(default_factory=Paths)
    run: Runner = run_cmd
    clock: Callable[[], float] = time.monotonic
    last_power: float = -1e9

    @property
    def zoneinfo(self) -> Path:
        return self.paths.root / "usr/share/zoneinfo"

    @property
    def nm_dir(self) -> Path:
        return self.paths.root / "etc/NetworkManager/system-connections"

    def _check(self, argv: list[str], what: str) -> str:
        rc, out = self.run(argv, CMD_TIMEOUT)
        if rc != 0:
            raise HelperError("failed", f"{what} failed: {out[-300:]}")
        return out

    def info(self) -> dict[str, Any]:
        tz = "UTC"
        with contextlib.suppress(OSError):
            link = os.readlink(self.paths.root / "etc/localtime")
            if "zoneinfo/" in link:
                tz = link.split("zoneinfo/", 1)[1]
        return {"hostname": socket.gethostname(), "timezone": tz}

    def power(self, action: str) -> dict[str, Any]:
        now = self.clock()
        if now - self.last_power < POWER_COOLDOWN_S:
            raise HelperError("busy", "a reboot or shutdown was requested a moment ago")
        self.last_power = now
        verb = "reboot" if action == "reboot" else "poweroff"
        # delayed so the web page gets its answer before the network goes away
        self._check(["systemd-run", "--no-block", "--on-active=3", "systemctl", verb], verb)
        return {"scheduled": verb, "in_s": 3}

    def set_hostname(self, args: dict[str, Any]) -> dict[str, Any]:
        name = valid_hostname(args.get("hostname"))
        old = socket.gethostname()
        self._check(["hostnamectl", "set-hostname", name], "hostnamectl")
        hosts = self.paths.root / "etc/hosts"
        with contextlib.suppress(OSError):
            lines = hosts.read_text().splitlines()
            new = [f"127.0.1.1\t{name}" if ln.startswith("127.0.1.1") else ln for ln in lines]
            if not any(ln.startswith("127.0.1.1") for ln in lines):
                new.append(f"127.0.1.1\t{name}")
            tmp = hosts.with_name(".hosts.emberos")
            tmp.write_text("\n".join(new) + "\n")
            os.chmod(tmp, 0o644)
            tmp.replace(hosts)
        self.run(["systemctl", "try-restart", "avahi-daemon.service"], CMD_TIMEOUT)
        return {"hostname": name, "previous": old}

    def timezones(self) -> list[str]:
        rc, out = self.run(["timedatectl", "list-timezones", "--no-pager"], CMD_TIMEOUT)
        if rc == 0 and out:
            return [z for z in out.splitlines() if TZ_RE.match(z)]
        return []

    def set_timezone(self, args: dict[str, Any]) -> dict[str, Any]:
        tz = valid_timezone(args.get("timezone"), self.zoneinfo)
        self._check(["timedatectl", "set-timezone", tz], "timedatectl")
        return {"timezone": tz}

    def wifi_status(self) -> dict[str, Any]:
        rc, out = self.run(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device", "status"], CMD_TIMEOUT)
        if rc != 0:
            return {"available": False, "reason": out[-200:] or "NetworkManager not available", "devices": []}
        devices = []
        for line in out.splitlines():
            parts = split_terse(line)
            if len(parts) >= 4 and parts[1] in ("wifi", "ethernet"):
                devices.append({"device": parts[0], "type": parts[1], "state": parts[2], "connection": parts[3]})
        wifi = next((d for d in devices if d["type"] == "wifi"), None)
        hotspot = bool(wifi and wifi["connection"] == HOTSPOT_CON)
        saved = 0
        rc, out = self.run(["nmcli", "-t", "-f", "NAME,TYPE", "connection", "show"], CMD_TIMEOUT)
        if rc == 0:
            for line in out.splitlines():
                parts = split_terse(line)
                if len(parts) >= 2 and parts[1] in ("802-11-wireless", "wifi") and parts[0] != HOTSPOT_CON:
                    saved += 1
        return {"available": wifi is not None, "devices": devices, "hotspot": hotspot, "saved_wifi": saved}

    def wifi_saved(self) -> list[str]:
        """SSIDs of the saved Wi-Fi networks (never their passwords)."""
        rc, out = self.run(["nmcli", "-t", "-f", "NAME,TYPE", "connection", "show"], CMD_TIMEOUT)
        if rc != 0:
            return []
        ssids: list[str] = []
        for line in out.splitlines()[:64]:
            parts = split_terse(line)
            if len(parts) < 2 or parts[1] not in ("802-11-wireless", "wifi") or parts[0] == HOTSPOT_CON:
                continue
            rc, value = self.run(
                ["nmcli", "-g", "802-11-wireless.ssid", "connection", "show", "id", parts[0]], CMD_TIMEOUT
            )
            # -g prints the value alone; undo nmcli's backslash escapes (":" may or may not be escaped)
            ssid = re.sub(r"\\(.)", r"\1", value.strip()) if rc == 0 else ""
            if ssid and ssid not in ssids:
                ssids.append(ssid)
        return ssids

    def wifi_scan(self) -> list[dict[str, Any]]:
        out = self._check(
            ["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "device", "wifi", "list", "--rescan", "yes"],
            "Wi-Fi scan",
        )
        return parse_scan(out)

    def wifi_connect(self, args: dict[str, Any]) -> dict[str, Any]:
        ssid = valid_ssid(args.get("ssid"))
        psk = valid_psk(args.get("password"))
        con_id = con_id_for(ssid)
        self.nm_dir.mkdir(parents=True, exist_ok=True)
        path = self.nm_dir / f"{con_id}.nmconnection"
        previous = path.read_bytes() if path.exists() else None
        fd = os.open(path.with_suffix(".tmp"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(wifi_keyfile(con_id, ssid, psk))
        path.with_suffix(".tmp").replace(path)
        self._check(["nmcli", "connection", "reload"], "NetworkManager reload")
        with contextlib.suppress(HelperError):
            self.hotspot_stop()
        rc, out = self.run(["nmcli", "--wait", "30", "connection", "up", "id", con_id], 45.0)
        if rc != 0:
            # Do not keep a profile that does not work (usually a wrong password): NetworkManager
            # would keep trying it. Put back what was saved before, if anything.
            if previous is None:
                path.unlink(missing_ok=True)
            else:
                fd = os.open(path.with_suffix(".tmp"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "wb") as fb:
                    fb.write(previous)
                path.with_suffix(".tmp").replace(path)
            self.run(["nmcli", "connection", "reload"], CMD_TIMEOUT)
            return {"connected": False, "message": out[-300:], "wrong_password": "secrets" in out.lower()}
        return {"connected": True}

    def wifi_forget(self, args: dict[str, Any]) -> dict[str, Any]:
        ssid = valid_ssid(args.get("ssid"))
        con_id = con_id_for(ssid)
        self.run(["nmcli", "connection", "delete", "id", con_id], CMD_TIMEOUT)
        (self.nm_dir / f"{con_id}.nmconnection").unlink(missing_ok=True)
        return {"forgotten": ssid}

    def hotspot_start(self, args: dict[str, Any] | None = None) -> dict[str, Any]:
        """Open the setup network. ``args`` may name the previous setup network to reopen it
        with the same name and password (after a failed switch), so the phone rejoins it."""
        args = args or {}
        reuse_ssid, reuse_pw = args.get("ssid"), args.get("password")
        reuse = (
            isinstance(reuse_ssid, str)
            and isinstance(reuse_pw, str)
            and re.fullmatch(r"EmberOS-Setup-[0-9]{4}", reuse_ssid) is not None
            and re.fullmatch(r"[a-hjkmnp-z2-9]{10}", reuse_pw) is not None
        )
        status = self.wifi_status()
        wifi = next((d for d in status["devices"] if d["type"] == "wifi"), None)
        if wifi is None:
            raise HelperError("unsupported", "no Wi-Fi device")
        if not re.match(r"^[A-Za-z0-9_.-]{1,15}$", wifi["device"]):
            raise HelperError("failed", "unexpected Wi-Fi device name")
        if reuse:
            ssid, password = str(reuse_ssid), str(reuse_pw)
        else:
            ssid = f"EmberOS-Setup-{secrets.randbelow(10000):04d}"
            password = "".join(secrets.choice(HOTSPOT_ALPHABET) for _ in range(10))
        self.run(["nmcli", "connection", "delete", "id", HOTSPOT_CON], CMD_TIMEOUT)
        # the password goes into a root-only keyfile, never onto a command line
        self.nm_dir.mkdir(parents=True, exist_ok=True)
        path = self.nm_dir / f"{HOTSPOT_CON}.nmconnection"
        fd = os.open(path.with_suffix(".tmp"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(hotspot_keyfile(wifi["device"], ssid, password))
        path.with_suffix(".tmp").replace(path)
        self.run(["nmcli", "radio", "wifi", "on"], CMD_TIMEOUT)
        self._check(["nmcli", "connection", "reload"], "NetworkManager reload")
        rc, out = self.run(["nmcli", "--wait", "30", "connection", "up", "id", HOTSPOT_CON], 45.0)
        if rc != 0:
            path.unlink(missing_ok=True)
            self.run(["nmcli", "connection", "reload"], CMD_TIMEOUT)
            raise HelperError("failed", f"setup network: {out[-300:]}")
        return {"ssid": ssid, "password": password, "address": HOTSPOT_ADDRESS}

    def hotspot_stop(self) -> dict[str, Any]:
        self.run(["nmcli", "connection", "down", "id", HOTSPOT_CON], CMD_TIMEOUT)
        self.run(["nmcli", "connection", "delete", "id", HOTSPOT_CON], CMD_TIMEOUT)
        (self.nm_dir / f"{HOTSPOT_CON}.nmconnection").unlink(missing_ok=True)
        return {"stopped": True}

    def dispatch(self, cmd: str, args: dict[str, Any]) -> Any:
        table: dict[str, Callable[[], Any]] = {
            "info": self.info,
            "reboot": lambda: self.power("reboot"),
            "poweroff": lambda: self.power("poweroff"),
            "set_hostname": lambda: self.set_hostname(args),
            "timezones": self.timezones,
            "set_timezone": lambda: self.set_timezone(args),
            "wifi_status": self.wifi_status,
            "wifi_scan": self.wifi_scan,
            "wifi_connect": lambda: self.wifi_connect(args),
            "wifi_forget": lambda: self.wifi_forget(args),
            "hotspot_start": lambda: self.hotspot_start(args),
            "wifi_saved": self.wifi_saved,
            "hotspot_stop": self.hotspot_stop,
        }
        fn = table.get(cmd)
        if fn is None:
            raise HelperError("unknown_command", "unknown command")
        return fn()


# ---------------------------------------------------------------- server


def peer_uid(sock: socket.socket) -> int:
    creds = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    _pid, uid, _gid = struct.unpack("3i", creds)
    return int(uid)


def allowed_uids() -> set[int]:
    uids = {0}
    for user in ALLOWED_USERS:
        with contextlib.suppress(KeyError):
            uids.add(pwd.getpwnam(user).pw_uid)
    return uids


def handle_request(helper: Helper, raw: bytes, uid: int, uids: set[int]) -> dict[str, Any]:
    if uid not in uids:
        return {"ok": False, "error": {"code": "forbidden", "message": "not allowed"}}
    try:
        req = json.loads(raw)
        if not isinstance(req, dict) or not isinstance(req.get("cmd"), str):
            raise ValueError
        args = req.get("args") or {}
        if not isinstance(args, dict):
            raise ValueError
    except (ValueError, UnicodeDecodeError):
        return {"ok": False, "error": {"code": "bad_request", "message": "invalid request"}}
    try:
        result = helper.dispatch(req["cmd"], args)
    except HelperError as exc:
        return {"ok": False, "error": {"code": exc.code, "message": exc.message}}
    except Exception as exc:  # never crash the helper on one request
        log.exception("helper command %s failed", req["cmd"])
        return {"ok": False, "error": {"code": "internal", "message": type(exc).__name__}}
    if req["cmd"] not in ("info", "wifi_status", "timezones"):
        log.info("helper: %s by uid %s", req["cmd"], uid)
    return {"ok": True, "result": result}


def listen_socket() -> socket.socket:
    """The socket passed by systemd (LISTEN_FDS), or a development socket."""
    if os.environ.get("LISTEN_PID") == str(os.getpid()) and int(os.environ.get("LISTEN_FDS", "0")) >= 1:
        return socket.socket(fileno=3)
    path = Paths.from_env().root / "run/emberos-helper.sock"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.bind(str(path))
    os.chmod(path, 0o660)
    s.listen(8)
    return s


async def serve(
    helper: Helper, sock: socket.socket, idle_exit: float = IDLE_EXIT_S, uids: set[int] | None = None
) -> None:
    """``uids``: peers allowed to connect; root and emberos-web unless a test passes its own."""
    uids = allowed_uids() if uids is None else uids
    last = time.monotonic()
    lock = asyncio.Lock()  # one privileged action at a time

    async def client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        nonlocal last
        last = time.monotonic()
        try:
            raw_sock = writer.get_extra_info("socket")
            uid = peer_uid(raw_sock) if raw_sock is not None else -1
            line = await asyncio.wait_for(reader.readline(), 10)
            async with lock:
                reply = await asyncio.to_thread(handle_request, helper, line, uid, uids)
            writer.write((json.dumps(reply) + "\n").encode())
            await writer.drain()
        except (OSError, TimeoutError, ValueError):
            pass
        finally:
            writer.close()
            last = time.monotonic()

    server = await asyncio.start_unix_server(client, sock=sock, limit=MAX_REQUEST)
    async with server:
        while time.monotonic() - last < idle_exit or lock.locked():
            await asyncio.sleep(2)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    asyncio.run(serve(Helper(paths=Paths.from_env()), listen_socket()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
