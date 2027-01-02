"""emberos-web: local web UI and REST API (``/api/v1``).

Runs as the unprivileged user ``emberos-web``. It never executes privileged
commands; everything playback-related goes through the player's control socket.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import secrets
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from aiohttp import BodyPartReader, web

from .. import __version__
from .. import helper as helper_mod
from ..config import Config, load_config
from ..paths import Paths
from ..scenes import package
from ..scenes.library import SceneLibrary
from ..scenes.manifest import AUDIO_EXTS, CATEGORIES, VIDEO_EXTS, ManifestError, ensure_inside, load_scene
from ..systemd import notify
from ..tools import import_scene
from . import auth, backup, homeassistant, provisioning, scheduler, storage, tls
from .db import Database
from .jobs import ImportManager
from .player import PlayerClient, PlayerCommandError, PlayerUnavailable
from .security import (
    NO_REDIRECT,
    Handler,
    clear_session_cookie,
    default_hosts,
    error,
    make_middleware,
    set_session_cookie,
    split_host,
)

log = logging.getLogger("emberos.web")

STATIC_DIR = Path(__file__).parent / "static"
MAX_JSON = 64 * 1024
MAX_META = 16 * 1024
UPLOAD_CHUNK = 1024 * 1024
LICENSES = ("LicenseRef-personal-use", "CC0-1.0", "CC-BY-4.0", "CC-BY-SA-4.0")
_SPDX_RE = re.compile(r"^[A-Za-z0-9.+-]{1,64}$|^LicenseRef-[A-Za-z0-9.-]{1,64}$")
_URL_RE = re.compile(r"^https?://[^\s]{1,490}$")
UPLOAD_VIDEO_EXTS = VIDEO_EXTS | {".avi", ".mts", ".m2ts", ".ts"}


@dataclass
class WebState:
    cfg: Config
    paths: Paths
    db: Database
    player: PlayerClient
    library: SceneLibrary
    jobs: ImportManager
    extra_hosts: set[str]
    helper: PlayerClient | None = None
    limiter: auth.RateLimiter = field(default_factory=auth.RateLimiter)
    pairing: auth.PairingCode | None = None
    upload_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    scheduler: scheduler.Scheduler | None = None
    overlay_shown: str | None = None
    tls: tls.TlsManager | None = None
    tls_error: str | None = None
    setup_net: provisioning.SetupNetwork | None = None
    ha: homeassistant.Bridge | None = None

    @property
    def setup_required(self) -> bool:
        return self.db.admin_hash() is None


STATE: web.AppKey[WebState] = web.AppKey("state", WebState)
DB: web.AppKey[Database] = web.AppKey("db", Database)


def st(request: web.Request) -> WebState:
    return request.app[STATE]


# ---------------------------------------------------------------- helpers


async def json_body(request: web.Request) -> dict[str, Any]:
    if request.content_type != "application/json":
        raise web.HTTPUnsupportedMediaType(text="application/json required")
    if request.content_length is not None and request.content_length > MAX_JSON:
        raise web.HTTPRequestEntityTooLarge(max_size=MAX_JSON, actual_size=request.content_length)
    try:
        data = await request.json()
    except ValueError:
        raise web.HTTPBadRequest(text="invalid JSON") from None
    if not isinstance(data, dict):
        raise web.HTTPBadRequest(text="JSON object required")
    return data


async def call_player(request: web.Request, cmd: str, args: dict[str, Any] | None = None) -> Any:
    try:
        return await st(request).player.call(cmd, args)
    except PlayerUnavailable as exc:
        raise ApiError(503, "player_unavailable", "the player service is not running") from exc
    except PlayerCommandError as exc:
        raise ApiError(404 if exc.code == "not_found" else 400, exc.code, exc.message) from exc


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str = "", **extra: Any) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.extra = status, code, message, extra


@web.middleware
async def api_errors(request: web.Request, handler: Any) -> web.StreamResponse:
    try:
        resp: web.StreamResponse = await handler(request)
        return resp
    except ApiError as exc:
        return error(exc.status, exc.code, exc.message, **exc.extra)


def client_key(request: web.Request) -> str:
    return request.remote or "unknown"


def primary_ip() -> str | None:
    """Address of the default route interface (UDP connect sends no packet)."""
    with contextlib.suppress(OSError), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("192.0.2.1", 9))  # TEST-NET-1, never contacted
        return str(s.getsockname()[0])
    return None


def setup_overlay_text(state: WebState) -> str:
    host = tls.current_hostname()
    port = "" if state.cfg.web.port == 80 else f":{state.cfg.web.port}"
    ip = primary_ip()
    addr = f"http://{host}.local{port}" + (f"  or  http://{ip}{port}" if ip else "")
    code = state.pairing.display if state.pairing else "------"
    return f"EmberOS setup: open {addr}  -  code {code}"


def slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].strip("-")
    return s if len(s) >= 2 else "scene"


def unique_scene_id(state: WebState, name: str) -> str:
    state.library.refresh()
    taken = set(state.library.scenes) | state.jobs.pending_scene_ids()
    taken |= {
        p.name for d in (state.paths.builtin_scenes_dir, state.paths.user_scenes_dir) if d.is_dir() for p in d.iterdir()
    }
    base = slugify(name)
    if base == "scene":
        base = f"scene-{secrets.token_hex(2)}"
    candidate, n = base, 2
    while candidate in taken:
        candidate = f"{base[:36]}-{n}"
        n += 1
    return candidate


def _num(meta: dict[str, Any], key: str, lo: float, hi: float, default: float | None) -> float | None:
    v = meta.get(key, default)
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
        raise ApiError(400, "invalid_argument", f"{key} must be a number between {lo} and {hi}")
    return float(v)


def _text(meta: dict[str, Any], key: str, max_len: int, required: bool = False) -> str | None:
    v = meta.get(key)
    if v is None or v == "":
        if required:
            raise ApiError(400, "invalid_argument", f"{key} is required")
        return None
    if not isinstance(v, str) or len(v) > max_len or any(ord(c) < 32 for c in v):
        raise ApiError(400, "invalid_argument", f"{key} must be text of at most {max_len} characters")
    return v.strip()


# ---------------------------------------------------------------- auth routes


async def auth_state(request: web.Request) -> web.Response:
    s = st(request)
    session = request.get("session")
    return web.json_response(
        {
            "setup_required": s.setup_required,
            "authenticated": session is not None,
            "csrf": session["csrf"] if session else None,
            "version": __version__,
        }
    )


async def _start_session(request: web.Request, resp_data: dict[str, Any]) -> web.Response:
    s = st(request)
    token, csrf = auth.new_token(), auth.new_token()
    now = time.time()
    s.db.create_session(
        auth.token_hash(token), csrf, now, now + s.cfg.web.session_days * 86400, request.headers.get("User-Agent")
    )
    resp = web.json_response({**resp_data, "csrf": csrf})
    set_session_cookie(resp, request, token, s.cfg.web.session_days)
    return resp


def _rate_check(request: web.Request) -> None:
    wait = st(request).limiter.retry_after(client_key(request), time.monotonic())
    if wait > 0:
        raise ApiError(429, "too_many_attempts", "too many attempts, wait and try again", retry_after=int(wait) + 1)


async def auth_setup(request: web.Request) -> web.Response:
    s = st(request)
    if not s.setup_required or s.pairing is None:
        raise ApiError(409, "already_set_up", "an admin password already exists")
    _rate_check(request)
    data = await json_body(request)
    if not s.pairing.check(data.get("code")):
        s.limiter.failure(client_key(request), time.monotonic())
        s.db.audit("setup_bad_code", client_key(request))
        raise ApiError(403, "bad_code", "wrong setup code (check the TV)")
    problem = auth.password_problem(data.get("password"))
    if problem:
        raise ApiError(400, problem, "password not acceptable")
    hashed = await asyncio.to_thread(auth.hash_password, str(data["password"]))
    s.db.set_admin_hash(hashed)
    s.pairing = None
    s.limiter.success(client_key(request))
    s.db.audit("setup_done", client_key(request))
    write_pairing_file(s)
    asyncio.get_running_loop().create_task(refresh_overlay(s))
    return await _start_session(request, {"ok": True})


async def auth_login(request: web.Request) -> web.Response:
    s = st(request)
    if s.setup_required:
        raise ApiError(409, "setup_required", "set an admin password first")
    _rate_check(request)
    data = await json_body(request)
    password = data.get("password")
    stored = s.db.admin_hash() or ""
    ok = isinstance(password, str) and len(password) <= auth.MAX_PASSWORD
    ok = ok and await asyncio.to_thread(auth.verify_password, str(password), stored)
    if not ok:
        s.limiter.failure(client_key(request), time.monotonic())
        s.db.audit("login_failed", client_key(request))
        raise ApiError(401, "bad_password", "wrong password")
    s.limiter.success(client_key(request))
    s.db.audit("login", client_key(request))
    return await _start_session(request, {"ok": True})


async def auth_logout(request: web.Request) -> web.Response:
    session = request["session"]
    st(request).db.delete_session(session["token_hash"])
    resp = web.json_response({"ok": True})
    clear_session_cookie(resp)
    return resp


async def auth_password(request: web.Request) -> web.Response:
    s = st(request)
    _rate_check(request)
    data = await json_body(request)
    current = data.get("current")
    ok = isinstance(current, str) and len(current) <= auth.MAX_PASSWORD
    ok = ok and await asyncio.to_thread(auth.verify_password, str(current), s.db.admin_hash() or "")
    if not ok:
        s.limiter.failure(client_key(request), time.monotonic())
        raise ApiError(403, "bad_password", "current password is wrong")
    problem = auth.password_problem(data.get("new"))
    if problem:
        raise ApiError(400, problem, "password not acceptable")
    s.db.set_admin_hash(await asyncio.to_thread(auth.hash_password, str(data["new"])))
    s.db.delete_other_sessions(request["session"]["token_hash"])
    s.db.audit("password_changed", client_key(request))
    return web.json_response({"ok": True})


# ---------------------------------------------------------------- player routes


async def status(request: web.Request) -> web.Response:
    s = st(request)
    try:
        player: Any = await s.player.call("status")
    except (PlayerUnavailable, PlayerCommandError) as exc:
        player = {"available": False, "error": str(exc)}
    enabled, rules = load_schedule(s)
    now = datetime.now().astimezone()
    active = scheduler.active_rule(rules, now) if enabled else None
    nxt = scheduler.next_change(rules, now) if enabled else None
    return web.json_response(
        {
            "player": player,
            "schedule": {
                "enabled": enabled,
                "active_rule": active.id if active else None,
                "next_change": nxt[0].isoformat(timespec="minutes") if nxt else None,
                "next_rule": (nxt[1].id if nxt[1] else None) if nxt else None,
                "last_error": s.scheduler.last_error if s.scheduler else None,
            },
            "jobs": [j.to_json() for j in s.jobs.jobs.values() if j.state in ("queued", "running")],
        }
    )


async def player_action(request: web.Request) -> web.Response:
    action = request.match_info["action"]
    cmd = {"play": "play", "pause": "pause", "stop": "stop", "restart": "restart-player"}.get(action)
    if cmd is None:
        raise ApiError(404, "not_found", "unknown action")
    await call_player(request, cmd)
    return web.json_response({"ok": True})


async def player_setting(request: web.Request) -> web.Response:
    what = request.match_info["setting"]
    data = await json_body(request)
    if what == "volume":
        result = await call_player(request, "volume", {"volume": data.get("volume")})
    elif what == "mute":
        result = await call_player(request, "mute", {"muted": data.get("muted")})
    elif what == "fit":
        result = await call_player(request, "fit", {"fit": data.get("fit")})
    elif what == "clock":
        result = await call_player(request, "clock", {"clock": data})
    elif what == "alerts":
        result = await call_player(request, "alerts", {"alerts": data})
    else:
        raise ApiError(404, "not_found", "unknown setting")
    return web.json_response({"ok": True, "value": result})


async def alert_test(request: web.Request) -> web.Response:
    """Show a Home Front Command alert level for a few seconds, to see how it looks."""
    data = await json_body(request)
    level = data.get("level", "alert")
    if level not in ("pre_alert", "alert", "end"):
        raise ApiError(400, "invalid_argument", "level must be pre_alert, alert or end")
    result = await call_player(request, "alert", {"alert": level, "test": True})
    st(request).db.audit("alert_test", level)
    return web.json_response(result)


async def display_power(request: web.Request) -> web.Response:
    power = request.match_info["power"]
    if power not in ("on", "standby"):
        raise ApiError(404, "not_found", "unknown display action")
    result = await call_player(request, "display", {"power": power})
    return web.json_response(result)


# ---------------------------------------------------------------- scenes


def scene_json(state: WebState, scene: Any) -> dict[str, Any]:
    return {
        **scene.summary(),
        "description": scene.description,
        "translations": scene.translations,
        "user": scene.directory.parent == state.paths.user_scenes_dir,
        "preview": bool(scene.preview),
        "duration": scene.video.duration,
        "source_url": scene.license.source_url,
    }


async def scenes(request: web.Request) -> web.Response:
    s = st(request)
    await asyncio.to_thread(s.library.refresh)
    items = sorted(s.library.scenes.values(), key=lambda sc: (sc.synthetic, sc.category == "test", sc.name.lower()))
    return web.json_response(
        {
            "scenes": [scene_json(s, sc) for sc in items],
            "invalid": [{"path": Path(p).name, "error": e} for p, e in s.library.invalid.items()],
        }
    )


async def scene_preview(request: web.Request) -> web.StreamResponse:
    s = st(request)
    sid = request.match_info["id"]
    scene = s.library.get(sid)
    if scene is None:
        s.library.refresh()
        scene = s.library.get(sid)
    if scene is None or not scene.preview:
        raise web.HTTPNotFound()
    try:
        path = ensure_inside(scene.directory, scene.preview, "preview")
    except ManifestError:
        raise web.HTTPNotFound() from None
    resp = web.FileResponse(path, headers={"Cache-Control": "private, max-age=300"})
    return resp


async def scene_activate(request: web.Request) -> web.Response:
    await call_player(request, "scene", {"id": request.match_info["id"]})
    return web.json_response({"ok": True})


async def scene_delete(request: web.Request) -> web.Response:
    s = st(request)
    sid = request.match_info["id"]
    s.library.refresh()
    scene = s.library.get(sid)
    if scene is None:
        raise ApiError(404, "not_found", "no such scene")
    if scene.directory.parent != s.paths.user_scenes_dir:
        raise ApiError(403, "builtin_scene", "built-in scenes cannot be deleted")
    if sid in s.jobs.pending_scene_ids():
        raise ApiError(409, "busy", "scene is being imported")
    with contextlib.suppress(ApiError):
        status_ = await call_player(request, "status")
        if status_.get("desired_scene") == sid:
            await call_player(request, "scene", {"id": s.cfg.scenes.default})
    try:
        await asyncio.to_thread(shutil.rmtree, scene.directory)
    except OSError as exc:
        raise ApiError(500, "delete_failed", f"cannot delete scene files: {exc.strerror}") from exc
    s.library.refresh()
    with contextlib.suppress(ApiError):
        await call_player(request, "scenes")
    s.db.audit("scene_deleted", sid)
    return web.json_response({"ok": True})


# ---------------------------------------------------------------- scene packages


def _video_playable(path: Path) -> str | None:
    """None if the video is H.264 up to 1920x1080 (what the player is tuned for), else a reason."""
    try:
        out = subprocess.run(
            [
                *("ffprobe", "-v", "error", "-select_streams", "v:0"),
                *("-show_entries", "stream=codec_name,width,height", "-of", "json", str(path)),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        ).stdout
        streams = json.loads(out).get("streams") or [{}]
        v = streams[0]
    except (OSError, subprocess.SubprocessError, ValueError):
        return "the video cannot be read"
    if v.get("codec_name") != "h264":
        return f"video codec {v.get('codec_name')} is not supported in packages (use Add video instead)"
    if int(v.get("width") or 0) > 1920 or int(v.get("height") or 0) > 1080:
        return "video larger than 1920x1080 is not supported in packages (use Add video instead)"
    return None


async def scene_package(request: web.Request) -> web.StreamResponse:
    s = st(request)
    await asyncio.to_thread(s.library.refresh)
    scene = s.library.get(request.match_info["id"])
    if scene is None:
        raise ApiError(404, "not_found", "no such scene")
    s.paths.upload_dir.mkdir(parents=True, exist_ok=True)
    need = sum(p.stat().st_size for p in scene.directory.rglob("*") if p.is_file())
    if shutil.disk_usage(s.paths.upload_dir).free - need < s.cfg.web.min_free_mib * 2**20:
        raise ApiError(507, "disk_full", "not enough free storage to prepare the download")
    out = s.paths.upload_dir / f"export-{secrets.token_hex(6)}{package.PACKAGE_EXT}"
    try:
        await asyncio.to_thread(package.export_scene, scene, out)
        resp = web.StreamResponse(
            headers={
                "Content-Type": "application/zip",
                "Content-Disposition": f'attachment; filename="{scene.id}{package.PACKAGE_EXT}"',
                "Content-Length": str(out.stat().st_size),
                "Cache-Control": "no-store",
            }
        )
        await resp.prepare(request)
        with out.open("rb") as fh:
            while chunk := await asyncio.to_thread(fh.read, UPLOAD_CHUNK):
                await resp.write(chunk)
        await resp.write_eof()
        s.db.audit("scene_exported", scene.id)
        return resp
    finally:
        out.unlink(missing_ok=True)


async def package_upload(request: web.Request) -> web.Response:
    s = st(request)
    replace = request.query.get("replace") == "1"
    if s.upload_lock.locked():
        raise ApiError(409, "busy", "another upload is in progress")
    async with s.upload_lock:
        max_bytes = s.cfg.web.max_upload_mib * 2**20
        min_free = s.cfg.web.min_free_mib * 2**20
        length = request.content_length
        if length is not None and length > max_bytes + 2**20:
            raise ApiError(413, "too_large", "file is larger than the upload limit")
        s.paths.upload_dir.mkdir(parents=True, exist_ok=True)
        # the package is extracted next to the upload: room for both
        if length is not None and shutil.disk_usage(s.paths.upload_dir).free - 2 * length < min_free:
            raise ApiError(507, "disk_full", "not enough free storage for this package")
        dest = s.paths.upload_dir / f"pkg-{secrets.token_hex(8)}{package.PACKAGE_EXT}"
        try:
            reader = await request.multipart()
            part = await reader.next()
            if not isinstance(part, BodyPartReader) or part.name != "package":
                raise ApiError(400, "invalid_argument", "multipart field 'package' required")
            if Path(part.filename or "").suffix.lower() not in (package.PACKAGE_EXT, ".zip"):
                raise ApiError(400, "unsupported_file", "choose a .emberscene file")
            await _save_part(part, dest, max_bytes, min_free)
            builtin = {sc.id for sc in s.library.scenes.values() if sc.directory.parent != s.paths.user_scenes_dir}
            try:
                result = await asyncio.to_thread(
                    package.import_package, dest, s.paths.user_scenes_dir, builtin, max_total=max_bytes, replace=replace
                )
            except package.PackageError as exc:
                status = 409 if exc.code == "exists" else 403 if exc.code == "builtin_scene" else 400
                raise ApiError(status, exc.code, str(exc)) from exc
            target = s.paths.user_scenes_dir / result.scene_id
            reason = await asyncio.to_thread(_video_playable, target / load_scene(target).video.path)
            if reason is not None:
                await asyncio.to_thread(shutil.rmtree, target, True)
                raise ApiError(400, "unsupported_video", reason)
        finally:
            dest.unlink(missing_ok=True)
        await asyncio.to_thread(s.library.refresh)
        with contextlib.suppress(ApiError):
            await call_player(request, "scenes")
        s.db.audit("scene_imported", f"{result.scene_id}{' (replaced)' if result.replaced else ''}")
        return web.json_response(
            {"ok": True, "scene_id": result.scene_id, "name": result.name, "replaced": result.replaced}
        )


# ---------------------------------------------------------------- uploads and jobs


def parse_upload_meta(raw: bytes) -> dict[str, Any]:
    try:
        meta = json.loads(raw)
    except ValueError:
        raise ApiError(400, "invalid_argument", "meta must be JSON") from None
    if not isinstance(meta, dict):
        raise ApiError(400, "invalid_argument", "meta must be an object")
    out: dict[str, Any] = {
        "name": _text(meta, "name", 80, required=True),
        "start": _num(meta, "start", 0, 86400, 0.0),
        "duration": _num(meta, "duration", 2, 1800, 60.0),
        "crossfade": _num(meta, "crossfade", 0, 10, 1.5),
        "audio_gain": _num(meta, "audio_gain", -20, 20, 0.0),
        "creator": _text(meta, "creator", 100) or "unknown",
        "source_url": _text(meta, "source_url", 500),
        "attribution": _text(meta, "attribution", 500),
    }
    if out["crossfade"] * 3 > out["duration"]:
        raise ApiError(400, "crossfade_too_long", "the crossfade can be at most a third of the loop duration")
    category = meta.get("category", "fireplace")
    if category not in CATEGORIES or category == "test":
        raise ApiError(400, "invalid_argument", "unknown category")
    out["category"] = category
    lic = meta.get("license", LICENSES[0])
    if not isinstance(lic, str) or not _SPDX_RE.match(lic):
        raise ApiError(400, "invalid_argument", "invalid license identifier")
    out["license"] = lic
    if out["source_url"] and not _URL_RE.match(out["source_url"]):
        raise ApiError(400, "invalid_argument", "source_url must be an http(s) URL")
    for key in ("play", "no_audio"):
        v = meta.get(key, key == "play")
        if not isinstance(v, bool):
            raise ApiError(400, "invalid_argument", f"{key} must be true or false")
        out[key] = v
    return out


async def _save_part(part: BodyPartReader, dest: Path, budget: int, min_free: int) -> int:
    written = 0
    with dest.open("xb") as fh:
        while chunk := await part.read_chunk(UPLOAD_CHUNK):
            written += len(chunk)
            if written > budget:
                raise ApiError(413, "too_large", "file is larger than the upload limit")
            if written % (64 * UPLOAD_CHUNK) < len(chunk) and shutil.disk_usage(dest.parent).free < min_free:
                raise ApiError(507, "disk_full", "not enough free storage")
            await asyncio.to_thread(fh.write, chunk)
    return written


async def upload(request: web.Request) -> web.Response:
    s = st(request)
    if s.upload_lock.locked():
        raise ApiError(409, "busy", "another upload is in progress")
    async with s.upload_lock:
        max_bytes = s.cfg.web.max_upload_mib * 2**20
        min_free = s.cfg.web.min_free_mib * 2**20
        length = request.content_length
        if length is not None and length > max_bytes + 2**20:
            raise ApiError(413, "too_large", "file is larger than the upload limit", max_mib=s.cfg.web.max_upload_mib)
        s.paths.upload_dir.mkdir(parents=True, exist_ok=True)
        if length is not None and shutil.disk_usage(s.paths.upload_dir).free - length < min_free:
            raise ApiError(507, "disk_full", "not enough free storage for this file")
        saved: dict[str, Path] = {}
        meta: dict[str, Any] | None = None
        total = 0
        try:
            reader = await request.multipart()
            while True:
                part = await reader.next()
                if part is None:
                    break
                if not isinstance(part, BodyPartReader):
                    raise ApiError(400, "invalid_argument", "nested multipart not supported")
                if part.name == "meta" and meta is None:
                    raw = await part.read(decode=False)
                    if len(raw) > MAX_META:
                        raise ApiError(400, "invalid_argument", "meta too large")
                    meta = parse_upload_meta(bytes(raw))
                elif part.name in ("video", "audio") and part.name not in saved:
                    ext = Path(part.filename or "").suffix.lower()
                    allowed = UPLOAD_VIDEO_EXTS if part.name == "video" else AUDIO_EXTS
                    if ext not in allowed:
                        raise ApiError(400, "unsupported_file", f"unsupported {part.name} file type {ext or '?'}")
                    dest = s.paths.upload_dir / f"{secrets.token_hex(8)}{ext}"
                    saved[part.name] = dest
                    total += await _save_part(part, dest, max_bytes - total, min_free)
                else:
                    await part.release()
            if meta is None or "video" not in saved:
                raise ApiError(400, "invalid_argument", "meta and video are required")
        except BaseException:
            for p in saved.values():
                p.unlink(missing_ok=True)
            raise
        scene_id = unique_scene_id(s, meta["name"])
        options = import_scene.ImportOptions(
            video=saved["video"],
            id=scene_id,
            name=meta["name"],
            description="Uploaded through the EmberOS web UI",
            category=meta["category"],
            start=meta["start"],
            duration=meta["duration"],
            crossfade=meta["crossfade"],
            audio=saved.get("audio"),
            no_audio=meta["no_audio"] and "audio" not in saved,
            audio_gain=meta["audio_gain"],
            license=meta["license"],
            creator=meta["creator"],
            source_url=meta["source_url"],
            attribution=meta["attribution"],
        )
        job = s.jobs.submit(options, meta["name"], meta["play"], list(saved.values()))
        s.db.audit("upload", f"{scene_id} {total // 2**20} MiB")
        return web.json_response({"ok": True, "job": job.to_json()}, status=202)


async def jobs_list(request: web.Request) -> web.Response:
    s = st(request)
    return web.json_response({"jobs": [j.to_json() for j in sorted(s.jobs.jobs.values(), key=lambda j: -j.created)]})


async def job_cancel(request: web.Request) -> web.Response:
    job = st(request).jobs.cancel(request.match_info["id"])
    if job is None:
        raise ApiError(404, "not_found", "no such job")
    return web.json_response({"ok": True, "job": job.to_json()})


# ---------------------------------------------------------------- schedule and system


def load_schedule(state: WebState) -> tuple[bool, list[scheduler.Rule]]:
    raw = state.db.get_setting("schedule", {"enabled": False, "rules": []})
    try:
        return scheduler.parse_schedule(raw)
    except scheduler.ScheduleError:
        log.error("stored schedule is invalid; ignoring it")
        return False, []


async def schedule_get(request: web.Request) -> web.Response:
    enabled, rules = load_schedule(st(request))
    tz = datetime.now().astimezone().tzname()
    return web.json_response({"enabled": enabled, "rules": [r.to_json() for r in rules], "timezone": tz})


async def schedule_put(request: web.Request) -> web.Response:
    s = st(request)
    data = await json_body(request)
    try:
        enabled, rules = scheduler.parse_schedule(data)
    except scheduler.ScheduleError as exc:
        raise ApiError(400, "invalid_schedule", str(exc)) from exc
    s.db.set_setting("schedule", {"enabled": enabled, "rules": [r.to_json() for r in rules]})
    s.db.audit("schedule_saved", f"enabled={enabled} rules={len(rules)}")
    if s.scheduler is not None:
        await s.scheduler.tick()
    return web.json_response({"ok": True, "enabled": enabled, "rules": [r.to_json() for r in rules]})


def _dir_size(path: Path) -> int:
    total = 0
    for p in path.rglob("*"):
        with contextlib.suppress(OSError):
            if p.is_file() and not p.is_symlink():
                total += p.stat().st_size
    return total


async def system(request: web.Request) -> web.Response:
    s = st(request)
    try:
        info: Any = await s.player.call("system")
    except (PlayerUnavailable, PlayerCommandError):
        info = None
    scenes_bytes = await asyncio.to_thread(_dir_size, s.paths.user_scenes_dir)
    return web.json_response(
        {
            "version": __version__,
            "hostname": tls.current_hostname(),
            "ip": primary_ip(),
            "timezone": datetime.now().astimezone().tzname(),
            "time": datetime.now().astimezone().isoformat(timespec="seconds"),
            "device": info,
            "storage": {"user_scenes_mb": scenes_bytes // 2**20},
            "limits": {"max_upload_mib": s.cfg.web.max_upload_mib, "min_free_mib": s.cfg.web.min_free_mib},
            "audit": s.db.audit_log(20),
        }
    )


# ---------------------------------------------------------------- storage


def _busy(s: WebState) -> bool:
    return s.upload_lock.locked() or any(j.state in ("queued", "running") for j in s.jobs.jobs.values())


async def storage_get(request: web.Request) -> web.Response:
    s = st(request)
    await asyncio.to_thread(s.library.refresh)
    user = [
        (sc.id, sc.name, sc.directory)
        for sc in s.library.scenes.values()
        if sc.directory.parent == s.paths.user_scenes_dir
    ]
    data = await asyncio.to_thread(storage.usage, s.paths.user_scenes_dir, s.paths.upload_dir, user)
    data["busy"] = _busy(s)
    data["min_free_bytes"] = s.cfg.web.min_free_mib * 2**20
    return web.json_response(data)


async def storage_cleanup(request: web.Request) -> web.Response:
    s = st(request)
    if _busy(s):
        raise ApiError(409, "busy", "an upload or import is running")
    async with s.upload_lock:
        count, freed = await asyncio.to_thread(storage.clean, s.paths.user_scenes_dir, s.paths.upload_dir)
    s.db.audit("storage_cleanup", f"{count} items, {freed // 2**20} MiB")
    return web.json_response({"ok": True, "removed": count, "freed_bytes": freed})


# ---------------------------------------------------------------- device (privileged helper)


async def call_helper(request: web.Request, cmd: str, args: dict[str, Any] | None = None) -> Any:
    helper = st(request).helper
    if helper is None:
        raise ApiError(503, "helper_unavailable", "device settings are not available")
    try:
        return await helper.call(cmd, args)
    except PlayerUnavailable as exc:
        raise ApiError(503, "helper_unavailable", "device settings are not available") from exc
    except PlayerCommandError as exc:
        status = 400 if exc.code == "invalid_argument" else 409 if exc.code == "busy" else 502
        raise ApiError(status, exc.code, exc.message) from exc


async def device_get(request: web.Request) -> web.Response:
    try:
        info = await call_helper(request, "info")
        wifi = await call_helper(request, "wifi_status")
        available = True
    except ApiError:
        info, wifi, available = {"hostname": tls.current_hostname(), "timezone": None}, None, False
    setup = st(request).setup_net
    return web.json_response(
        {"available": available, **info, "wifi": wifi, "setup_wifi": setup.public() if setup else None}
    )


async def device_timezones(request: web.Request) -> web.Response:
    zones = await call_helper(request, "timezones")
    return web.json_response({"timezones": zones}, headers={"Cache-Control": "private, max-age=3600"})


async def device_power(request: web.Request) -> web.Response:
    action = request.match_info["action"]
    if action not in ("reboot", "poweroff"):
        raise ApiError(404, "not_found", "unknown action")
    st(request).db.audit(action, client_key(request))
    result = await call_helper(request, action)
    return web.json_response({"ok": True, **result})


async def device_set(request: web.Request) -> web.Response:
    what = request.match_info["what"]
    data = await json_body(request)
    s = st(request)
    if what == "hostname":
        result = await call_helper(request, "set_hostname", {"hostname": data.get("hostname")})
        s.db.audit("hostname", f"{result.get('previous')} -> {result.get('hostname')}")
        refresh_tls_soon(s)
    elif what == "timezone":
        result = await call_helper(request, "set_timezone", {"timezone": data.get("timezone")})
        s.db.audit("timezone", str(result.get("timezone")))
    else:
        raise ApiError(404, "not_found", "unknown setting")
    return web.json_response({"ok": True, **result})


async def wifi_scan(request: web.Request) -> web.Response:
    setup = st(request).setup_net
    if setup is not None and setup.active is not None:
        # the radio is the setup access point now: offer the list taken before it opened
        return web.json_response({"networks": setup.networks, "cached": True})
    return web.json_response({"networks": await call_helper(request, "wifi_scan")})


async def wifi_connect(request: web.Request) -> web.Response:
    s = st(request)
    data = await json_body(request)
    setup = s.setup_net
    if setup is not None and setup.active is not None:
        # joining another network closes the setup network the phone is using, so answer
        # first and switch in the background
        try:
            ssid = helper_mod.valid_ssid(data.get("ssid"))
            psk = helper_mod.valid_psk(data.get("password"))
        except helper_mod.HelperError as exc:
            raise ApiError(400, "invalid_argument", exc.message) from exc
        setup.switching(ssid)
        s.db.audit("wifi_connect", f"{ssid:.32} (from the setup network)")

        async def switch() -> None:
            try:
                r = await call_helper(request, "wifi_connect", {"ssid": ssid, "password": psk})
            except ApiError as exc:
                r = {"connected": False, "message": exc.message}
            ok = isinstance(r, dict) and r.get("connected") is True
            wrong = isinstance(r, dict) and r.get("wrong_password") is True
            setup.switch_done(ok, wrong_password=wrong, address=f"http://{tls.current_hostname()}.local")
            s.db.audit("wifi_switch", f"{ssid:.32} ok={ok}{' wrong_password' if wrong else ''}")
            await refresh_overlay(s)
            if not ok:
                setup.wake()

        task = asyncio.get_running_loop().create_task(switch())
        _BACKGROUND.add(task)
        task.add_done_callback(_BACKGROUND.discard)
        await refresh_overlay(s)
        return web.json_response(
            {"switching": True, "ssid": ssid, "address": f"http://{tls.current_hostname()}.local/"}, status=202
        )
    result = await call_helper(request, "wifi_connect", {"ssid": data.get("ssid"), "password": data.get("password")})
    st(request).db.audit("wifi_connect", f"{data.get('ssid')!s:.32} ok={result.get('connected')}")
    return web.json_response(result)


async def wifi_forget(request: web.Request) -> web.Response:
    data = await json_body(request)
    result = await call_helper(request, "wifi_forget", {"ssid": data.get("ssid")})
    st(request).db.audit("wifi_forget", f"{data.get('ssid')!s:.32}")
    return web.json_response(result)


# ---------------------------------------------------------------- static UI


# ---------------------------------------------------------------- Home Assistant


def ha_settings(state: WebState) -> homeassistant.HaSettings:
    return homeassistant.load_settings(state.db.get_setting(homeassistant.SETTING_KEY))


async def ha_get(request: web.Request) -> web.Response:
    s = st(request)
    status = s.ha.status() if s.ha else {"connected": False, "error": None, "since": None}
    return web.json_response({**ha_settings(s).public(), "status": status})


async def ha_put(request: web.Request) -> web.Response:
    s = st(request)
    data = await json_body(request)
    current = ha_settings(s)
    try:
        new = homeassistant.parse_settings(data, current)
    except homeassistant.SettingsError as exc:
        raise ApiError(400, "invalid_argument", str(exc)) from exc
    s.db.set_setting(homeassistant.SETTING_KEY, homeassistant.stored(new))
    if new.enabled != current.enabled or new.host != current.host:
        s.db.audit("homeassistant", f"{'on' if new.enabled else 'off'} {new.host:.64}")
    if s.ha is not None:
        s.ha.reconfigure()
    return web.json_response({**new.public(), "status": s.ha.status() if s.ha else None})


async def index(request: web.Request) -> web.StreamResponse:
    return web.FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})


# ---------------------------------------------------------------- app


# ---------------------------------------------------------------- settings backup


async def settings_backup(request: web.Request) -> web.Response:
    s = st(request)
    enabled, rules = load_schedule(s)
    try:
        user = (await s.player.call("status")).get("user")
    except (PlayerUnavailable, PlayerCommandError):
        user = None
    try:
        device: Any = await call_helper(request, "info")
    except ApiError:
        device = None
    data = backup.build_backup({"enabled": enabled, "rules": [r.to_json() for r in rules]}, user, device)
    host = re.sub(r"[^a-z0-9-]", "", str((device or {}).get("hostname") or tls.current_hostname()).lower())[:63]
    name = f"emberos-settings-{host or 'device'}-{datetime.now().strftime('%Y%m%d')}.json"
    s.db.audit("settings_backup")
    return web.json_response(
        data,
        dumps=lambda o: json.dumps(o, indent=2, ensure_ascii=False),
        headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"},
    )


async def settings_restore(request: web.Request) -> web.Response:
    s = st(request)
    raw = await json_body(request)
    with_device = request.query.get("device") == "1"
    try:
        plan = backup.parse_backup(raw)
    except backup.BackupError as exc:
        raise ApiError(400, "invalid_backup", str(exc)) from exc
    applied: list[str] = []
    skipped: list[dict[str, str]] = []

    if plan.schedule is not None:
        enabled, rules = plan.schedule
        s.db.set_setting("schedule", {"enabled": enabled, "rules": [r.to_json() for r in rules]})
        applied.append("schedule")
    player_cmds = [
        ("volume", "volume", {"volume": plan.player.get("volume")}),
        ("muted", "mute", {"muted": plan.player.get("muted")}),
        ("fit", "fit", {"fit": plan.player.get("fit")}),
        ("clock", "clock", {"clock": plan.player.get("clock")}),
        ("alerts", "alerts", {"alerts": plan.player.get("alerts")}),
    ]
    for key, cmd, args in player_cmds:
        if key not in plan.player:
            continue
        try:
            await call_player(request, cmd, args)
            applied.append(f"player.{key}")
        except ApiError as exc:
            skipped.append({"item": f"player.{key}", "reason": exc.code})
    if "scene" in plan.player:
        await asyncio.to_thread(s.library.refresh)
        if s.library.get(plan.player["scene"]) is None:
            skipped.append({"item": "player.scene", "reason": "not_found"})
        else:
            try:
                await call_player(request, "scene", {"id": plan.player["scene"]})
                applied.append("player.scene")
            except ApiError as exc:
                skipped.append({"item": "player.scene", "reason": exc.code})
    for key, cmd in (("timezone", "set_timezone"), ("hostname", "set_hostname")):
        if key not in plan.device:
            continue
        if not with_device:
            skipped.append({"item": f"device.{key}", "reason": "not_requested"})
            continue
        try:
            await call_helper(request, cmd, {key: plan.device[key]})
            applied.append(f"device.{key}")
            if key == "hostname":
                refresh_tls_soon(s)
        except ApiError as exc:
            skipped.append({"item": f"device.{key}", "reason": exc.code})
    s.db.audit("settings_restore", ",".join(applied)[:200] or "nothing")
    if plan.schedule is not None and s.scheduler is not None:
        await s.scheduler.tick()
    return web.json_response({"ok": True, "applied": applied, "skipped": skipped})


# ---------------------------------------------------------------- HTTPS (ADR-0011)


def refresh_tls_soon(state: WebState) -> None:
    """Re-issue the server certificate after a name change (runs in the background)."""
    if state.tls is not None:
        task = asyncio.get_running_loop().create_task(_refresh_tls(state))
        _BACKGROUND.add(task)
        task.add_done_callback(_BACKGROUND.discard)


_BACKGROUND: set[asyncio.Task[None]] = set()


async def _refresh_tls(state: WebState) -> None:
    if state.tls is None:
        return
    try:
        await asyncio.to_thread(state.tls.refresh)
        state.tls_error = None
    except (OSError, subprocess.SubprocessError, ValueError, ssl.SSLError) as exc:
        state.tls_error = str(exc)[:200]
        log.error("certificate refresh failed: %s", exc)


async def ca_download(request: web.Request) -> web.Response:
    s = st(request)
    if s.tls is None or not s.tls.ca_cert.exists():
        raise web.HTTPNotFound(text="HTTPS is not enabled")
    pem = await asyncio.to_thread(s.tls.ca_pem)
    return web.Response(
        body=pem.encode("ascii"),
        headers={
            "Content-Type": "application/x-x509-ca-cert",
            "Content-Disposition": f'attachment; filename="emberos-{tls.current_hostname()}-ca.crt"',
            "Cache-Control": "no-store",
        },
    )


async def tls_info(request: web.Request) -> web.Response:
    s = st(request)
    port = s.cfg.web.https_port
    if s.tls is None:
        return web.json_response({"enabled": False, "secure": request.secure})
    info = await asyncio.to_thread(s.tls.info)
    return web.json_response(
        {
            "enabled": s.tls.context is not None,
            "error": s.tls_error,
            "port": port,
            "secure": request.secure,
            "redirect_http": s.cfg.web.redirect_http,
            "url": f"https://{tls.current_hostname()}.local{'' if port == 443 else f':{port}'}/",
            **info,
        }
    )


def make_redirect(state: WebState) -> Any:
    @web.middleware
    async def redirect_http(request: web.Request, handler: Handler) -> web.StreamResponse:
        tls_ready = state.tls is not None and state.tls.context is not None
        if (
            state.cfg.web.redirect_http
            and tls_ready
            and not request.secure
            and request.method in ("GET", "HEAD")
            and request.path not in NO_REDIRECT
            and not request.path.startswith("/api/")
        ):
            port = state.cfg.web.https_port
            host = split_host(request.host)
            host = f"[{host}]" if ":" in host else host
            raise web.HTTPFound(f"https://{host}{'' if port == 443 else f':{port}'}{request.path_qs}")
        return await handler(request)

    return redirect_http


def create_app(state: WebState) -> web.Application:
    hosts = lambda: default_hosts() | state.extra_hosts  # noqa: E731 - hostname can change at runtime
    app = web.Application(
        middlewares=[make_middleware(DB, hosts, state.cfg.web.session_days), make_redirect(state), api_errors],
        client_max_size=MAX_JSON,
    )
    app[STATE] = state
    app[DB] = state.db
    r = app.router
    r.add_get("/", index)
    r.add_get("/ca.crt", ca_download)
    r.add_get("/api/v1/tls", tls_info)
    r.add_static("/static/", STATIC_DIR, follow_symlinks=False)
    r.add_get("/api/v1/auth/state", auth_state)
    r.add_post("/api/v1/auth/setup", auth_setup)
    r.add_post("/api/v1/auth/login", auth_login)
    r.add_post("/api/v1/auth/logout", auth_logout)
    r.add_post("/api/v1/auth/password", auth_password)
    r.add_get("/api/v1/status", status)
    r.add_post("/api/v1/player/alert-test", alert_test)
    r.add_post("/api/v1/player/{action}", player_action)
    r.add_put("/api/v1/player/{setting}", player_setting)
    r.add_post("/api/v1/display/{power}", display_power)
    r.add_get("/api/v1/scenes", scenes)
    r.add_get("/api/v1/scenes/{id}/preview", scene_preview)
    r.add_post("/api/v1/scenes/{id}/activate", scene_activate)
    r.add_delete("/api/v1/scenes/{id}", scene_delete)
    r.add_get("/api/v1/scenes/{id}/package", scene_package)
    r.add_post("/api/v1/packages", package_upload)
    r.add_post("/api/v1/uploads", upload)
    r.add_get("/api/v1/jobs", jobs_list)
    r.add_post("/api/v1/jobs/{id}/cancel", job_cancel)
    r.add_get("/api/v1/schedule", schedule_get)
    r.add_put("/api/v1/schedule", schedule_put)
    r.add_get("/api/v1/system", system)
    r.add_get("/api/v1/storage", storage_get)
    r.add_post("/api/v1/storage/cleanup", storage_cleanup)
    r.add_get("/api/v1/settings/backup", settings_backup)
    r.add_post("/api/v1/settings/restore", settings_restore)
    r.add_get("/api/v1/device", device_get)
    r.add_get("/api/v1/device/timezones", device_timezones)
    r.add_post("/api/v1/device/{action}", device_power)
    r.add_put("/api/v1/device/{what}", device_set)
    r.add_get("/api/v1/wifi/scan", wifi_scan)
    r.add_post("/api/v1/wifi/connect", wifi_connect)
    r.add_post("/api/v1/wifi/forget", wifi_forget)
    r.add_get("/api/v1/homeassistant", ha_get)
    r.add_put("/api/v1/homeassistant", ha_put)
    return app


def build_state(cfg: Config, paths: Paths) -> WebState:
    paths.web_state_dir.mkdir(parents=True, exist_ok=True)
    db = Database(paths.web_db)
    player = PlayerClient(paths.control_socket)
    state = WebState(
        cfg=cfg,
        paths=paths,
        db=db,
        player=player,
        library=SceneLibrary(paths.builtin_scenes_dir, paths.user_scenes_dir),
        jobs=ImportManager(paths.user_scenes_dir, player.call),
        extra_hosts=set(cfg.web.extra_hosts),
        helper=PlayerClient(paths.helper_socket, timeout=60.0),
    )
    helper = state.helper
    assert helper is not None

    async def helper_call(cmd: str, args: dict[str, Any] | None) -> Any:
        try:
            return await helper.call(cmd, args)
        except (PlayerUnavailable, PlayerCommandError) as exc:
            raise provisioning.HelperFailed(str(exc)) from exc

    state.setup_net = provisioning.SetupNetwork(
        helper_call, enabled=cfg.web.setup_wifi, offline_after=float(cfg.web.setup_wifi_after)
    )
    reset_flag = paths.web_state_dir / "reset-admin"
    if reset_flag.exists():
        db.delete_admin()
        db.audit("admin_reset", "requested with emberos-webctl")
        reset_flag.unlink(missing_ok=True)
        log.warning("admin password reset requested: setup mode with a new pairing code")
    if state.setup_required:
        state.pairing = auth.PairingCode()
    state.scheduler = scheduler.Scheduler(
        load=lambda: load_schedule(state),
        call=player.call,
        state_get=lambda: db.get_setting("schedule_state", {}),
        state_set=lambda v: db.set_setting("schedule_state", v),
    )
    state.ha = homeassistant.Bridge(
        load=lambda: ha_settings(state),
        player=player.call,
        device_name=tls.current_hostname,
        config_url=lambda: f"http://{tls.current_hostname()}.local",
        max_volume=cfg.audio.max_volume,
    )
    write_pairing_file(state)
    return state


def write_pairing_file(state: WebState) -> None:
    """Pairing code for `emberos-webctl pairing-code` (root only; runtime dir is 0750)."""
    path = state.paths.web_runtime_dir / "pairing-code"
    try:
        if state.pairing is None:
            path.unlink(missing_ok=True)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(state.pairing.display + "\n")
        tmp.replace(path)
    except OSError as exc:
        log.warning("cannot write pairing code file: %s", exc)


def overlay_text(state: WebState) -> str | None:
    lines = []
    hotspot = state.setup_net.overlay() if state.setup_net is not None else None
    if hotspot:
        lines.append(hotspot)
        if state.setup_required and state.pairing is not None:
            lines.append(f"Setup code {state.pairing.display}")
    elif state.setup_required:
        lines.append(setup_overlay_text(state))
    text = "\n".join(lines)
    return text[:200] or None


async def refresh_overlay(state: WebState) -> None:
    text = overlay_text(state)
    try:
        await state.player.call("overlay", {"text": text})
        state.overlay_shown = text
    except (PlayerUnavailable, PlayerCommandError) as exc:
        log.debug("overlay not updated: %s", exc)


async def setup_network_loop(state: WebState) -> None:
    net = state.setup_net
    if net is None:
        return
    while True:
        was_active = net.active is not None
        delay = 10.0
        try:
            delay = await net.step()
        except Exception:  # keep the loop alive; the next step retries
            log.exception("setup network check failed")
        if (net.active is not None) != was_active:
            if net.active is not None:
                state.db.audit("setup_wifi_opened", net.active["ssid"])
            elif net.last_event:
                state.db.audit("setup_wifi_closed", net.last_event)
        if overlay_text(state) != state.overlay_shown:
            await refresh_overlay(state)
        await net.sleep(min(delay, 10.0) if net.notice else delay)


async def background(state: WebState) -> None:
    """Keep the setup overlay in sync (player restarts lose it) and purge old sessions."""
    last_code = None
    last_purge = 0.0
    last_tls = time.time()
    while True:
        if state.setup_required and state.pairing is not None and state.pairing.code != last_code:
            write_pairing_file(state)
            last_code = state.pairing.code
        if overlay_text(state) is not None or state.overlay_shown is not None:
            await refresh_overlay(state)
        if time.time() - last_purge > 3600:
            state.db.purge_sessions(time.time())
            last_purge = time.time()
        if state.tls is not None and state.tls.context is not None and time.time() - last_tls > 300:
            # addresses change with DHCP; renew before expiry
            await _refresh_tls(state)
            last_tls = time.time()
        await asyncio.sleep(15)


async def serve(cfg: Config, paths: Paths) -> None:
    state = build_state(cfg, paths)
    # nothing runs yet, so anything left in the staging places is from an interrupted run
    count, freed = await asyncio.to_thread(storage.clean, paths.user_scenes_dir, paths.upload_dir)
    if count:
        log.info("removed %d leftovers of interrupted uploads or imports (%d MiB)", count, freed // 2**20)
    app = create_app(state)
    runner = web.AppRunner(app, access_log=None, handle_signals=False)
    await runner.setup()
    host: str | None = {"all": None, "localhost": "127.0.0.1"}.get(cfg.web.bind, cfg.web.bind)
    site = web.TCPSite(runner, host=host, port=cfg.web.port, reuse_address=True)
    await site.start()
    log.info("listening on %s:%s", host or "*", cfg.web.port)
    if cfg.web.https_port:
        state.tls = tls.TlsManager(paths.web_state_dir / "tls")
        await _refresh_tls(state)
        if state.tls.context is not None:
            tls_site = web.TCPSite(runner, host=host, port=cfg.web.https_port, ssl_context=state.tls.context,
                                   reuse_address=True)  # fmt: skip
            try:
                await tls_site.start()
                log.info("HTTPS on port %s, CA SHA-256 %s", cfg.web.https_port, state.tls.ca_fingerprint())
            except OSError as exc:
                state.tls_error = f"cannot listen on port {cfg.web.https_port}: {exc}"
                state.tls.context = None
                log.error("%s", state.tls_error)
    tasks = [
        asyncio.create_task(state.jobs.run(), name="jobs"),
        asyncio.create_task(background(state), name="overlay"),
        asyncio.create_task(setup_network_loop(state), name="setup-wifi"),
    ]
    if state.ha is not None:
        tasks.append(asyncio.create_task(state.ha.run(), name="homeassistant"))
    if state.scheduler is not None:
        tasks.append(asyncio.create_task(state.scheduler.run(), name="scheduler"))
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    notify("READY=1\nSTATUS=serving")
    if state.setup_required:
        log.warning("no admin password yet: the setup code is shown on the TV (or: sudo emberos-webctl pairing-code)")
    await stop.wait()
    notify("STOPPING=1")
    for t in tasks:
        t.cancel()
    for job in state.jobs.jobs.values():
        job.cancel.set()
    await runner.cleanup()
    state.db.close()


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    paths = Paths.from_env()
    cfg = load_config(paths.config_file)
    for e in cfg.errors:
        log.warning("config: %s", e)
    asyncio.run(serve(cfg, paths))
    return 0


if __name__ == "__main__":
    sys.exit(main())
