"""Web API end to end: real supervisor (fake backend) behind the control socket."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import stat
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

aiohttp = pytest.importorskip("aiohttp")
from aiohttp import FormData, web  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

from emberos.config import Config  # noqa: E402
from emberos.control import ControlServer  # noqa: E402
from emberos.paths import Paths  # noqa: E402
from emberos.scenes.library import SceneLibrary  # noqa: E402
from emberos.web.app import WebState, build_state, create_app  # noqa: E402
from emberos.web.security import COOKIE  # noqa: E402
from tests.conftest import write_scene  # noqa: E402
from tests.unit.test_supervisor import Harness  # noqa: E402

PASSWORD = "ember-fire-42"


class Env:
    def __init__(self, client: TestClient, state: WebState, harness: Harness, paths: Paths) -> None:
        self.client, self.state, self.h, self.paths = client, state, harness, paths
        self.csrf: str | None = None
        self.set_cookie = ""

    async def req(self, method: str, path: str, body: Any = None, **kw: Any) -> tuple[int, Any]:
        headers = dict(kw.pop("headers", {}))
        if self.csrf and method != "GET":
            headers.setdefault("X-CSRF-Token", self.csrf)
        if body is not None:
            kw["json"] = body
        async with self.client.request(method, f"/api/v1{path}", headers=headers, **kw) as r:
            self.set_cookie = r.headers.get("Set-Cookie", "")
            text = await r.text()
            try:
                return r.status, json.loads(text)
            except ValueError:
                return r.status, text

    async def setup(self) -> None:
        assert self.state.pairing is not None
        st, data = await self.req("POST", "/auth/setup", {"code": self.state.pairing.code, "password": PASSWORD})
        assert st == 200, data
        self.csrf = data["csrf"]


@asynccontextmanager
async def web_env(tmp_path: Path, **cfg_overrides: Any) -> AsyncIterator[Env]:
    paths = Paths(tmp_path / "root")
    h = Harness(tmp_path)
    write_scene(paths.builtin_scenes_dir, "emberos-fallback")
    write_scene(paths.builtin_scenes_dir, "synthetic-fireplace")
    write_scene(paths.user_scenes_dir, "rain")
    h.sup.library = SceneLibrary(paths.builtin_scenes_dir, paths.user_scenes_dir)
    await h.boot()
    server = ControlServer(h.sup, paths.control_socket)
    await server.start()
    cfg = Config()
    for k, v in cfg_overrides.items():
        cfg = type(cfg)(**{**cfg.__dict__, k: v})
    state = build_state(cfg, paths)
    client = TestClient(TestServer(create_app(state)))
    await client.start_server()
    jobs = asyncio.create_task(state.jobs.run())
    try:
        yield Env(client, state, h, paths)
    finally:
        jobs.cancel()
        await client.close()
        await server.close()


async def test_setup_flow_and_auth_required(tmp_path: Path) -> None:
    async with web_env(tmp_path) as env:
        st, data = await env.req("GET", "/auth/state")
        assert st == 200 and data["setup_required"] and not data["authenticated"] and data["csrf"] is None
        pairing_file = env.paths.web_runtime_dir / "pairing-code"
        assert stat.S_IMODE(pairing_file.stat().st_mode) == 0o600
        assert pairing_file.read_text().strip() == env.state.pairing.display  # type: ignore[union-attr]
        for method, path in [("GET", "/status"), ("GET", "/scenes"), ("POST", "/player/stop"), ("GET", "/system"),
                             ("GET", "/homeassistant"), ("PUT", "/homeassistant")]:  # fmt: skip
            st, data = await env.req(method, path)
            assert st == 401, (method, path)
        st, data = await env.req("POST", "/auth/login", {"password": "whatever1"})
        assert st == 409 and data["error"]["code"] == "setup_required"
        st, data = await env.req("POST", "/auth/setup", {"code": "000000", "password": PASSWORD})
        assert st == 403 and data["error"]["code"] in ("bad_code", "too_many_attempts")
        code = env.state.pairing.code  # type: ignore[union-attr]
        st, data = await env.req("POST", "/auth/setup", {"code": code, "password": "short"})
        assert st == 400 and data["error"]["code"] == "password_too_short"
        await env.setup()
        assert not pairing_file.exists()
        assert env.set_cookie.startswith(f"{COOKIE}=")
        assert "HttpOnly" in env.set_cookie and "SameSite=Strict" in env.set_cookie
        st, data = await env.req("POST", "/auth/setup", {"code": code, "password": PASSWORD})
        assert st == 409  # no second setup
        st, data = await env.req("GET", "/auth/state")
        assert data["authenticated"] and data["csrf"] == env.csrf


async def test_csrf_origin_host_and_headers(tmp_path: Path) -> None:
    async with web_env(tmp_path) as env:
        await env.setup()
        st, data = await env.req("POST", "/player/stop", headers={"X-CSRF-Token": "wrong"})
        assert st == 403 and data["error"]["code"] == "bad_csrf"
        st, data = await env.req("POST", "/player/stop", headers={"Origin": "http://evil.example"})
        assert st == 403 and data["error"]["code"] == "bad_origin"
        st, data = await env.req("POST", "/player/stop", headers={"Origin": "null"})
        assert st == 403
        st, data = await env.req("POST", "/player/stop", headers={"Sec-Fetch-Site": "cross-site"})
        assert st == 403
        st, _ = await env.req("GET", "/status", headers={"Host": "attacker.example"})
        assert st == 421  # DNS rebinding
        host = f"127.0.0.1:{env.client.port}"
        st, _ = await env.req("POST", "/player/stop", headers={"Origin": f"http://{host}"})
        assert st == 200
        async with env.client.put("/api/v1/player/volume", data="volume=5", headers={"X-CSRF-Token": env.csrf}) as r:
            assert r.status == 415  # JSON only
        async with env.client.get("/") as r:
            assert r.status == 200
            assert "script-src 'self'" in r.headers["Content-Security-Policy"]
            assert r.headers["X-Frame-Options"] == "DENY"
            body = await r.text()
            assert "http://" not in body.replace("http://www.w3.org", "")  # no external assets
        async with env.client.get("/api/v1/status") as r:
            assert r.headers["Cache-Control"] == "no-store"
        async with env.client.get("/static/../app.py") as r:
            assert r.status in (403, 404)


async def test_login_rate_limit_logout_and_password_change(tmp_path: Path) -> None:
    async with web_env(tmp_path) as env:
        await env.setup()
        st, _ = await env.req("POST", "/auth/logout")
        assert st == 200
        env.csrf = None
        st, _ = await env.req("GET", "/status")
        assert st == 401
        codes = []
        for _ in range(6):
            st, data = await env.req("POST", "/auth/login", {"password": "wrong-pass-1"})
            codes.append(data["error"]["code"])
        assert codes[:5] == ["bad_password"] * 5 and codes[5] == "too_many_attempts"
        assert data["error"]["retry_after"] >= 1
        env.state.limiter.success("127.0.0.1")
        st, data = await env.req("POST", "/auth/login", {"password": PASSWORD})
        assert st == 200
        env.csrf = data["csrf"]
        st, data = await env.req("POST", "/auth/password", {"current": "nope-nope", "new": "another-pass-7"})
        assert st == 403
        st, data = await env.req("POST", "/auth/password", {"current": PASSWORD, "new": "another-pass-7"})
        assert st == 200
        st, _ = await env.req("GET", "/status")
        assert st == 200  # this session survives
        audit = [a["event"] for a in env.state.db.audit_log(50)]
        assert "password_changed" in audit and "login_failed" in audit
        assert PASSWORD not in json.dumps(env.state.db.audit_log(50))


async def test_player_control_and_scenes(tmp_path: Path) -> None:
    async with web_env(tmp_path) as env:
        await env.setup()
        st, data = await env.req("GET", "/status")
        assert st == 200 and data["player"]["state"] == "playing"
        assert data["schedule"]["enabled"] is False
        st, data = await env.req("PUT", "/player/volume", {"volume": 25})
        assert st == 200 and env.h.sup.user.volume == 25
        st, data = await env.req("PUT", "/player/volume", {"volume": "$(reboot)"})
        assert st == 400 and data["error"]["code"] == "invalid_argument"
        st, data = await env.req("PUT", "/player/mute", {"muted": "toggle"})
        assert st == 200 and env.h.sup.user.muted is True
        st, _ = await env.req("PUT", "/player/fit", {"fit": "fill"})
        assert st == 200 and env.h.sup.user.video_fit == "fill"
        st, _ = await env.req("POST", "/player/pause")
        assert st == 200
        st, _ = await env.req("POST", "/player/reboot")
        assert st == 404
        st, data = await env.req("GET", "/scenes")
        ids = {s["id"]: s for s in data["scenes"]}
        assert ids["rain"]["user"] and not ids["synthetic-fireplace"]["user"]
        st, _ = await env.req("POST", "/scenes/rain/activate")
        assert st == 200 and env.h.sup.desired_scene_id == "rain"
        st, data = await env.req("POST", "/scenes/..%2Fetc/activate")
        assert st in (400, 404)
        st, data = await env.req("DELETE", "/scenes/synthetic-fireplace")
        assert st == 403 and data["error"]["code"] == "builtin_scene"
        st, _ = await env.req("DELETE", "/scenes/rain")
        assert st == 200 and not (env.paths.user_scenes_dir / "rain").exists()
        assert env.h.sup.desired_scene_id != "rain"  # switched away before deleting
        st, data = await env.req("POST", "/display/standby")
        assert st == 200 and data["supported"] is False  # no CEC device in tests
        st, data = await env.req("GET", "/system")
        assert st == 200 and data["device"] is not None and "audit" in data


async def test_player_down_is_reported(tmp_path: Path) -> None:
    async with web_env(tmp_path) as env:
        await env.setup()
        env.paths.control_socket.unlink()
        st, data = await env.req("GET", "/status")
        assert st == 200 and data["player"]["available"] is False
        st, data = await env.req("POST", "/player/play")
        assert st == 503 and data["error"]["code"] == "player_unavailable"


async def test_schedule_roundtrip(tmp_path: Path) -> None:
    async with web_env(tmp_path) as env:
        await env.setup()
        rules = [
            {"name": "night", "days": [0, 1, 2, 3, 4, 5, 6], "start": "23:00", "end": "07:00", "action": "standby"}
        ]
        st, data = await env.req("PUT", "/schedule", {"enabled": True, "rules": rules})
        assert st == 200 and data["rules"][0]["id"]
        st, data = await env.req("GET", "/schedule")
        assert data["enabled"] and data["rules"][0]["name"] == "night" and data["timezone"]
        st, data = await env.req("GET", "/status")
        assert data["schedule"]["next_change"]
        st, data = await env.req("PUT", "/schedule", {"enabled": True, "rules": [{**rules[0], "action": "rm -rf"}]})
        assert st == 400 and data["error"]["code"] == "invalid_schedule"


async def test_upload_validation(tmp_path: Path) -> None:
    async with web_env(tmp_path) as env:
        await env.setup()
        headers = {"X-CSRF-Token": env.csrf}
        form = FormData()
        form.add_field("meta", json.dumps({"name": "x"}), content_type="application/json")
        form.add_field("video", b"MZ", filename="evil.exe")
        async with env.client.post("/api/v1/uploads", data=form, headers=headers) as r:
            assert r.status == 400 and (await r.json())["error"]["code"] == "unsupported_file"
        form = FormData()
        form.add_field("meta", json.dumps({"name": "x", "source_url": "javascript:alert(1)"}))
        form.add_field("video", b"0", filename="a.mp4")
        async with env.client.post("/api/v1/uploads", data=form, headers=headers) as r:
            assert r.status == 400
        assert not any(env.paths.upload_dir.iterdir())  # partial files removed
        form = FormData()
        form.add_field("meta", json.dumps({"name": "x", "duration": 2, "crossfade": 1.5}))
        form.add_field("video", b"0", filename="a.mp4")
        async with env.client.post("/api/v1/uploads", data=form, headers=headers) as r:
            assert (await r.json())["error"]["code"] == "crossfade_too_long"
        form = FormData()
        form.add_field("video", b"0", filename="a.mp4")
        async with env.client.post("/api/v1/uploads", data=form) as r:  # no CSRF token
            assert r.status == 403


@pytest.mark.integration
async def test_upload_imports_scene(tmp_path: Path, tiny_video: Path) -> None:
    async with web_env(tmp_path) as env:
        await env.setup()
        form = FormData()
        meta = {"name": "My Fire", "duration": 2, "crossfade": 0.5, "play": True, "license": "CC0-1.0"}
        form.add_field("meta", json.dumps(meta), content_type="application/json")
        form.add_field("video", tiny_video.read_bytes(), filename="clip.mp4", content_type="video/mp4")
        async with env.client.post("/api/v1/uploads", data=form, headers={"X-CSRF-Token": env.csrf}) as r:
            assert r.status == 202, await r.text()
            job = (await r.json())["job"]
        for _ in range(240):
            _, data = await env.req("GET", "/jobs")
            j = next(x for x in data["jobs"] if x["id"] == job["id"])
            if j["state"] in ("done", "failed", "cancelled"):
                break
            await asyncio.sleep(0.25)
        assert j["state"] == "done", j
        scene_dir = env.paths.user_scenes_dir / j["scene_id"]
        assert (scene_dir / "scene.json").exists()
        assert not any(env.paths.upload_dir.iterdir())  # upload removed after import
        _, data = await env.req("GET", "/scenes")
        assert j["scene_id"] in {s["id"] for s in data["scenes"]}
        assert env.h.sup.desired_scene_id == j["scene_id"]


async def test_device_endpoints_through_helper(tmp_path: Path) -> None:
    import socket as _socket

    from emberos import helper as H
    from tests.security.test_helper import FakeRun, make

    async with web_env(tmp_path) as env:
        await env.setup()
        st, data = await env.req("GET", "/device")
        assert st == 200 and data["available"] is False  # helper not running
        st, data = await env.req("POST", "/device/reboot")
        assert st == 503 and data["error"]["code"] == "helper_unavailable"

        run = FakeRun({"device status": (0, "wlan0:wifi:connected:Home"), "wifi list": (0, "*:Home:70:WPA2")})
        helper = make(tmp_path / "h", run)
        path = env.paths.helper_socket
        path.parent.mkdir(parents=True, exist_ok=True)
        srv = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
        srv.bind(str(path))
        srv.listen(4)
        task = asyncio.create_task(H.serve(helper, srv, idle_exit=30, uids={os.geteuid()}))
        try:
            st, data = await env.req("GET", "/device")
            assert st == 200 and data["available"] and data["wifi"]["available"]
            st, data = await env.req("PUT", "/device/timezone", {"timezone": "Asia/Jerusalem"})
            assert st == 200 and data["timezone"] == "Asia/Jerusalem"
            st, data = await env.req("PUT", "/device/timezone", {"timezone": "../../etc/shadow"})
            assert st == 400 and data["error"]["code"] == "invalid_argument"
            st, data = await env.req("PUT", "/device/hostname", {"hostname": "Bad Name"})
            assert st == 400
            st, data = await env.req("GET", "/wifi/scan")
            assert st == 200 and data["networks"][0]["ssid"] == "Home"
            st, data = await env.req("POST", "/wifi/connect", {"ssid": "Home", "password": "secret-pass-1"})
            assert st == 200 and data["connected"]
            assert "secret-pass-1" not in json.dumps(env.state.db.audit_log(50))
            st, data = await env.req("POST", "/device/reboot")
            assert st == 200 and data["scheduled"] == "reboot"
            st, data = await env.req("POST", "/device/poweroff")
            assert st == 409 and data["error"]["code"] == "busy"
            st, _ = await env.req("POST", "/device/selfdestruct")
            assert st == 404
            env.csrf = "wrong"
            st, _ = await env.req("POST", "/device/reboot")
            assert st == 403
        finally:
            task.cancel()


@pytest.mark.integration
async def test_scene_package_export_import(tmp_path: Path, tiny_video: Path) -> None:
    import hashlib
    import zipfile

    async with web_env(tmp_path) as env:
        await env.setup()
        # a user scene with a real H.264 video
        d = write_scene(env.paths.user_scenes_dir, "real-fire", video_bytes=tiny_video.read_bytes())
        headers = {"X-CSRF-Token": env.csrf}
        async with env.client.get("/api/v1/scenes/real-fire/package") as r:
            assert r.status == 200
            assert 'filename="real-fire.emberscene"' in r.headers["Content-Disposition"]
            pkg = await r.read()
        for _ in range(50):  # the handler removes its temporary file after the last byte
            if not any(env.paths.upload_dir.iterdir()):
                break
            await asyncio.sleep(0.02)
        assert not any(env.paths.upload_dir.iterdir())
        st, _ = await env.req("DELETE", "/scenes/real-fire")
        assert st == 200 and not d.exists()

        async def send(data: bytes, query: str = "", name: str = "real-fire.emberscene") -> tuple[int, Any]:
            form = FormData()
            form.add_field("package", data, filename=name, content_type="application/zip")
            async with env.client.post(f"/api/v1/packages{query}", data=form, headers=headers) as r:
                return r.status, await r.json()

        st, data = await send(pkg)
        assert st == 200 and data["scene_id"] == "real-fire" and not data["replaced"]
        st, data = await env.req("GET", "/scenes")
        assert "real-fire" in {s["id"] for s in data["scenes"]}
        st, data = await send(pkg)
        assert st == 409 and data["error"]["code"] == "exists"
        st, data = await send(pkg, "?replace=1")
        assert st == 200 and data["replaced"]
        st, data = await send(b"junk", name="evil.sh")
        assert st == 400 and data["error"]["code"] == "unsupported_file"

        # valid package structure, but the "video" is not H.264
        junk = b"not really a video"
        manifest = {
            "format": "emberos.scene",
            "format_version": 1,
            "id": "fake-video",
            "name": "Fake",
            "category": "fireplace",
            "media": {"video": {"path": "video.mp4", "sha256": hashlib.sha256(junk).hexdigest()}},
            "license": {"spdx": "CC0-1.0", "creator": "tests"},
        }
        p = tmp_path / "fake.emberscene"
        with zipfile.ZipFile(p, "w") as zf:
            zf.writestr("scene.json", json.dumps(manifest))
            zf.writestr("video.mp4", junk)
        st, data = await send(p.read_bytes(), name="fake.emberscene")
        assert st == 400 and data["error"]["code"] == "unsupported_video"
        assert not (env.paths.user_scenes_dir / "fake-video").exists()
        assert not any(env.paths.upload_dir.iterdir())


async def test_settings_backup_and_restore(tmp_path: Path) -> None:
    import socket as _socket

    from emberos import helper as H
    from tests.security.test_helper import FakeRun, make

    rule = {"id": "r1", "name": "Evening", "days": [0], "start": "18:00", "end": "23:00", "action": "stop"}
    async with web_env(tmp_path) as env:
        await env.setup()
        st, _ = await env.req("PUT", "/schedule", {"enabled": True, "rules": [rule]})
        assert st == 200
        st, _ = await env.req("PUT", "/player/volume", {"volume": 35})
        assert st == 200
        st, data = await env.req("PUT", "/player/clock", {"mode": "always", "language": "he"})
        assert st == 200 and data["value"]["mode"] == "always", data
        st, data = await env.req("PUT", "/player/clock", {"mode": "always", "shell": "x"})
        assert st == 400 and data["error"]["code"] == "invalid_argument"
        async with env.client.get("/api/v1/settings/backup") as r:
            assert r.status == 200
            assert "attachment" in r.headers["Content-Disposition"]
            saved = json.loads(await r.read())
        assert saved["schedule"]["rules"][0]["id"] == "r1" and saved["player"]["volume"] == 35
        assert saved["player"]["clock"]["mode"] == "always" and saved["player"]["clock"]["language"] == "he"
        assert "device" not in saved  # no helper running
        text = json.dumps(saved)
        assert "scrypt" not in text and "csrf" not in text

        # change things, then restore
        st, _ = await env.req("PUT", "/schedule", {"enabled": False, "rules": []})
        st, _ = await env.req("PUT", "/player/volume", {"volume": 80})
        st, _ = await env.req("PUT", "/player/clock", {"mode": "off"})
        saved["player"]["scene"] = "no-such-scene"
        saved["device"] = {"timezone": "Asia/Jerusalem", "hostname": "living-room"}
        st, data = await env.req("POST", "/settings/restore", saved)
        assert st == 200, data
        assert "schedule" in data["applied"] and "player.volume" in data["applied"]
        assert "player.clock" in data["applied"]
        reasons = {x["item"]: x["reason"] for x in data["skipped"]}
        assert reasons == {
            "player.scene": "not_found",
            "device.timezone": "not_requested",
            "device.hostname": "not_requested",
        }
        st, data = await env.req("GET", "/schedule")
        assert data["enabled"] and data["rules"][0]["id"] == "r1"
        st, data = await env.req("GET", "/status")
        assert data["player"]["user"]["volume"] == 35
        assert data["player"]["clock"]["mode"] == "always"

        st, data = await env.req("POST", "/settings/restore", {**saved, "admin": {"hash": "x"}})
        assert st == 400 and data["error"]["code"] == "invalid_backup"
        st, data = await env.req("POST", "/settings/restore?device=1", saved)
        assert {x["reason"] for x in data["skipped"] if x["item"].startswith("device.")} == {"helper_unavailable"}

        run = FakeRun({})
        helper = make(tmp_path / "h", run)
        path = env.paths.helper_socket
        path.parent.mkdir(parents=True, exist_ok=True)
        srv = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
        srv.bind(str(path))
        srv.listen(4)
        task = asyncio.create_task(H.serve(helper, srv, idle_exit=30, uids={os.geteuid()}))
        try:
            st, data = await env.req("POST", "/settings/restore?device=1", saved)
            assert st == 200 and "device.timezone" in data["applied"] and "device.hostname" in data["applied"]
            calls = [" ".join(c) for c in run.calls]
            assert any("set-timezone Asia/Jerusalem" in c for c in calls), calls
            assert any("set-hostname living-room" in c for c in calls), calls
            async with env.client.get("/api/v1/settings/backup") as r:
                again = json.loads(await r.read())
            assert set(again["device"]) == {"hostname", "timezone"}
        finally:
            task.cancel()


@pytest.mark.skipif(shutil.which("openssl") is None, reason="openssl not installed")
async def test_https_ca_download_redirect_and_real_handshake(tmp_path: Path) -> None:
    import ssl as _ssl

    import aiohttp

    from emberos.config import WebConfig
    from emberos.web import tls as T
    from emberos.web.app import create_app

    mgr = T.TlsManager(tmp_path / "tls", hostname=lambda: "localhost-test", addresses=lambda: ["127.0.0.1"])
    mgr.refresh()
    async with web_env(tmp_path, web=WebConfig(redirect_http=True, https_port=8443)) as env:
        env.state.tls = mgr
        # the CA is public: it can be fetched before logging in, and is never redirected
        async with env.client.get("/ca.crt", allow_redirects=False) as r:
            assert r.status == 200 and r.headers["Content-Type"] == "application/x-x509-ca-cert"
            assert (await r.text()).startswith("-----BEGIN CERTIFICATE-----")
        st, _ = await env.req("GET", "/tls")
        assert st == 401
        async with env.client.get("/", allow_redirects=False) as r:
            assert r.status == 302
            assert r.headers["Location"].startswith("https://127.0.0.1:8443/")
        await env.setup()  # API calls are not redirected
        st, data = await env.req("GET", "/tls")
        assert st == 200 and data["enabled"] and data["port"] == 8443 and not data["secure"]
        assert data["fingerprint"] == mgr.ca_fingerprint()

        # a real TLS listener with the same app; the client trusts only the device CA
        runner = web.AppRunner(create_app(env.state), access_log=None)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0, ssl_context=mgr.context)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
        try:
            client_ctx = _ssl.create_default_context(cafile=str(mgr.ca_cert))
            async with aiohttp.ClientSession() as cs:
                async with cs.get(f"https://127.0.0.1:{port}/api/v1/auth/state", ssl=client_ctx) as r:
                    assert r.status == 200
                # the session cookie is Secure over HTTPS
                async with cs.post(
                    f"https://127.0.0.1:{port}/api/v1/auth/login", json={"password": PASSWORD}, ssl=client_ctx
                ) as r:
                    assert r.status == 200
                    assert "Secure" in r.headers["Set-Cookie"]
                # without the CA the certificate is not trusted
                with pytest.raises(aiohttp.ClientConnectorCertificateError):
                    async with cs.get(f"https://127.0.0.1:{port}/", ssl=_ssl.create_default_context()):
                        pass
        finally:
            await runner.cleanup()


async def test_wifi_from_the_setup_network(tmp_path: Path) -> None:
    import socket as _socket

    from emberos import helper as H
    from emberos.web.app import overlay_text
    from tests.security.test_helper import FakeRun, make

    async with web_env(tmp_path) as env:
        net = env.state.setup_net
        assert net is not None
        net.active = {"ssid": "EmberOS-Setup-0042", "password": "abcdefghjk", "address": "10.42.0.1"}
        net.networks = [{"ssid": "Home", "signal": 70, "secure": True, "in_use": False}]
        text = overlay_text(env.state)
        assert text is not None and "EmberOS-Setup-0042" in text and "abcdefghjk" in text
        assert env.state.pairing is not None and env.state.pairing.display in text  # setup code too
        await env.setup()
        assert "Setup code" not in (overlay_text(env.state) or "")

        run = FakeRun({"device status": (0, "wlan0:wifi:connected:emberos-setup")})
        helper = make(tmp_path / "h", run)
        path = env.paths.helper_socket
        path.parent.mkdir(parents=True, exist_ok=True)
        srv = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
        srv.bind(str(path))
        srv.listen(4)
        task = asyncio.create_task(H.serve(helper, srv, idle_exit=30, uids={os.geteuid()}))
        try:
            st, data = await env.req("GET", "/wifi/scan")
            assert st == 200 and data["cached"] and data["networks"][0]["ssid"] == "Home"
            st, data = await env.req("POST", "/wifi/connect", {"ssid": "Home", "password": "short"})
            assert st == 400 and net.active is not None  # validated before switching
            st, data = await env.req("POST", "/wifi/connect", {"ssid": "Home", "password": "secret-pass-1"})
            assert st == 202 and data["switching"] and data["address"].endswith(".local/")
            assert net.active is None and net.switching_to == "Home"
            for _ in range(50):
                if any("connection up id" in " ".join(c) and "emberos-setup" not in " ".join(c) for c in run.calls):
                    break
                await asyncio.sleep(0.02)
            calls = [" ".join(c) for c in run.calls]
            assert any("connection up id" in c for c in calls), calls
            assert not any("secret-pass-1" in c for c in calls)
            st, data = await env.req("GET", "/device")
            assert data["setup_wifi"]["switching_to"] == "Home"
            for _ in range(100):  # the result reaches the TV
                if (net.notice or "").startswith("Wi-Fi connected"):
                    break
                await asyncio.sleep(0.02)
            assert net.notice == "Wi-Fi connected: Home  open http://" + data["hostname"] + ".local", net.notice
            assert overlay_text(env.state) == net.notice

            # a wrong password: the TV says so and the same setup network comes back at once
            net.active = {"ssid": "EmberOS-Setup-0042", "password": "abcdefghjk", "address": "10.42.0.1"}
            run.outputs[f"connection up id {H.con_id_for('Home')}"] = (
                4,
                "Error: Connection activation failed: Secrets were required",
            )
            st, data = await env.req("POST", "/wifi/connect", {"ssid": "Home", "password": "typo-pass-1"})
            assert st == 202
            for _ in range(100):
                if net.failed:
                    break
                await asyncio.sleep(0.02)
            assert net.failed == {"ssid": "Home", "wrong_password": True}
            assert net.previous == {"ssid": "EmberOS-Setup-0042", "password": "abcdefghjk"}
            st, data = await env.req("GET", "/device")
            assert data["setup_wifi"]["failed_ssid"] == "Home" and data["setup_wifi"]["failed_wrong_password"]
        finally:
            task.cancel()


async def test_storage_view_and_cleanup(tmp_path: Path) -> None:
    async with web_env(tmp_path) as env:
        await env.setup()
        (env.paths.user_scenes_dir / ".gone.import").mkdir()
        env.paths.upload_dir.mkdir(parents=True, exist_ok=True)
        (env.paths.upload_dir / "x.part").write_bytes(b"1234")
        st, data = await env.req("GET", "/storage")
        assert st == 200 and data["leftover_count"] == 2 and not data["busy"]
        assert [s["id"] for s in data["scenes"]] == ["rain"]  # user scenes only
        async with env.state.upload_lock:
            st, data = await env.req("POST", "/storage/cleanup")
            assert st == 409 and data["error"]["code"] == "busy"
        st, data = await env.req("POST", "/storage/cleanup")
        assert st == 200 and data["removed"] == 2
        assert (env.paths.user_scenes_dir / "rain").exists()


async def test_homeassistant_settings(tmp_path: Path) -> None:
    async with web_env(tmp_path) as env:
        await env.setup()
        st, data = await env.req("GET", "/homeassistant")
        assert st == 200 and data["enabled"] is False and data["password_set"] is False
        assert data["status"]["connected"] is False
        body = {"enabled": True, "host": "192.168.0.20", "username": "ember", "password": "broker-secret"}
        st, data = await env.req("PUT", "/homeassistant", body)
        assert st == 200 and data["password_set"] and "password" not in data
        st, data = await env.req("GET", "/homeassistant")
        assert data["host"] == "192.168.0.20" and data["node_id"].startswith("emberos_")
        assert "broker-secret" not in json.dumps(data)
        node = data["node_id"]
        st, data = await env.req("PUT", "/homeassistant", {"port": 1884})  # password kept
        assert st == 200 and data["password_set"] and data["node_id"] == node
        for bad in ({"host": "http://x"}, {"port": 99999}, {"enabled": True, "host": ""}, {"extra": 1}):
            st, data = await env.req("PUT", "/homeassistant", bad)
            assert st == 400 and data["error"]["code"] == "invalid_argument", bad
        # the broker password never goes into a settings backup
        st, data = await env.req("GET", "/settings/backup")
        assert st == 200 and "broker-secret" not in json.dumps(data)
        assert any(e["event"] == "homeassistant" for e in env.state.db.audit_log())


async def test_alert_test_and_settings(tmp_path: Path) -> None:
    async with web_env(tmp_path) as env:
        await env.setup()
        st, data = await env.req("PUT", "/player/alerts", {"enabled": True, "language": "en"})
        assert st == 200 and data["value"]["enabled"] and data["value"]["language"] == "en"
        st, data = await env.req("PUT", "/player/alerts", {"enabled": "yes"})
        assert st == 400
        st, data = await env.req("POST", "/player/alert-test", {"level": "pre_alert"})
        assert st == 200 and data["level"] == "pre_alert" and data["test"] is True
        st, data = await env.req("POST", "/player/alert-test", {"level": "ok"})
        assert st == 400
        st, data = await env.req("GET", "/settings/backup")
        assert data["player"]["alerts"]["enabled"] is True
        st, data = await env.req("GET", "/status")
        assert data["player"]["alert"]["level"] == "pre_alert" and data["player"]["alerts"]["language"] == "en"
