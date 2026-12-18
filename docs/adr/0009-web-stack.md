# ADR-0009: aiohttp from Debian and a framework-free web UI

## Context
Phase 2 adds `emberos-web.service`: a local management page (phone or desktop browser,
English and Hebrew with RTL), a JSON API, video uploads, and a weekly schedule. The earlier
architecture draft named FastAPI. On Raspberry Pi OS (Debian Trixie) FastAPI, Starlette,
Pydantic and Uvicorn would have to come from PyPI into a virtualenv, which adds a second
update channel, compiled wheels (pydantic-core) and a larger supply-chain surface for a
small API. The project rules forbid external CDNs and tracking.

## Decision
- Server: **aiohttp** from the Debian package `python3-aiohttp` (3.11 on Trixie). It provides
  the HTTP server, streaming multipart uploads, static files and a test client. Everything
  else (scrypt password hashing, SQLite, JSON) comes from the Python standard library.
- Storage: one SQLite database (`/var/lib/emberos-web/web.db`, WAL) for the admin password
  hash, sessions, settings (schedule) and a capped audit log.
- UI: plain HTML, CSS and ES modules served from the package (`src/emberos/web/static`).
  No build step, no framework, no third-party assets, strict CSP (`script-src 'self'`,
  no inline scripts or styles). All text is inserted with `textContent`.
- The player stays standard-library only (ADR-0004); only the web service imports aiohttp.

## Consequences
- Security updates for the HTTP stack arrive through normal `apt upgrade`.
- No OpenAPI generation; the API is small and documented in docs/architecture/web-api.md.
- The UI is hand-written; keeping it small is a design goal.

## Validation required
- Web service memory and CPU during a large upload while a scene plays, measured on a Pi 4.
