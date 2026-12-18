"""HTTP security: host allowlist (DNS rebinding), origin and CSRF checks, sessions, headers.

Threat model T-7, T-9, T-10, T-13. The session cookie is HttpOnly and
SameSite=Strict; every state-changing API request must also carry the
per-session CSRF token in ``X-CSRF-Token`` and, when the browser sends one, an
``Origin`` matching the ``Host``.
"""

from __future__ import annotations

import hmac
import ipaddress
import time
from collections.abc import Awaitable, Callable
from typing import Any

from aiohttp import web

from .auth import token_hash
from .tls import current_hostname

COOKIE = "emberos_session"
CSRF_HEADER = "X-CSRF-Token"
MUTATING = frozenset({"POST", "PUT", "PATCH", "DELETE"})
PUBLIC_API = frozenset({("GET", "/api/v1/auth/state"), ("POST", "/api/v1/auth/setup"), ("POST", "/api/v1/auth/login")})
# Paths reachable over plain HTTP even when redirect_http is on.
NO_REDIRECT = frozenset({"/ca.crt"})
TOUCH_EVERY = 3600.0

CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'"
)
SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
}

Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


def split_host(host: str) -> str:
    host = host.strip().lower()
    if host.startswith("["):  # [v6]:port
        return host[1 : host.find("]")] if "]" in host else host
    if host.count(":") == 1:
        host = host.split(":", 1)[0]
    return host.rstrip(".")


def default_hosts() -> set[str]:
    name = current_hostname()
    return {name, f"{name}.local", "localhost"}


def host_allowed(host_header: str | None, allowed: set[str]) -> bool:
    """IP literals are always fine (rebinding needs a DNS name); names must be allowlisted."""
    if not host_header:
        return False
    host = split_host(host_header)
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return host in allowed
    return True


def error(status: int, code: str, message: str = "", **extra: Any) -> web.Response:
    return web.json_response({"error": {"code": code, "message": message, **extra}}, status=status)


def make_middleware(app_key_db: Any, allowed_hosts: Callable[[], set[str]], session_days: int) -> Any:
    @web.middleware
    async def security(request: web.Request, handler: Handler) -> web.StreamResponse:
        if not host_allowed(request.headers.get("Host"), allowed_hosts()):
            return web.Response(status=421, text="Unknown host name. Use the device address.")
        path = request.path
        is_api = path.startswith("/api/")
        if request.method in MUTATING:
            origin = request.headers.get("Origin")
            if origin is not None and origin != "null":
                expected = {f"http://{request.host}", f"https://{request.host}"}
                if origin.lower() not in {e.lower() for e in expected}:
                    return error(403, "bad_origin", "cross-origin request refused")
            elif origin == "null" or request.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site"):
                return error(403, "bad_origin", "cross-origin request refused")

        db = request.app[app_key_db]
        session = None
        token = request.cookies.get(COOKIE)
        now = time.time()
        if token and len(token) < 200:
            th = token_hash(token)
            session = db.get_session(th, now)
            if session is not None:
                session["token_hash"] = th
                if now - session["last_seen"] > TOUCH_EVERY:
                    db.touch_session(th, now, now + session_days * 86400)
        request["session"] = session

        if is_api and (request.method, path) not in PUBLIC_API:
            if session is None:
                return error(401, "unauthorized", "login required")
            if request.method in MUTATING:
                sent = request.headers.get(CSRF_HEADER, "")
                if not hmac.compare_digest(sent.encode(), str(session["csrf"]).encode()):
                    return error(403, "bad_csrf", "missing or wrong CSRF token")

        try:
            resp = await handler(request)
        except web.HTTPException as exc:
            _add_headers(exc, is_api)
            raise
        _add_headers(resp, is_api)
        return resp

    return security


def _add_headers(resp: web.StreamResponse | web.HTTPException, is_api: bool) -> None:
    for k, v in SECURITY_HEADERS.items():
        resp.headers.setdefault(k, v)
    if is_api:
        resp.headers.setdefault("Cache-Control", "no-store")


def set_session_cookie(resp: web.StreamResponse, request: web.Request, token: str, days: int) -> None:
    resp.set_cookie(
        COOKIE,
        token,
        max_age=days * 86400,
        path="/",
        httponly=True,
        samesite="Strict",
        secure=request.secure,
    )


def clear_session_cookie(resp: web.StreamResponse) -> None:
    resp.del_cookie(COOKIE, path="/")
