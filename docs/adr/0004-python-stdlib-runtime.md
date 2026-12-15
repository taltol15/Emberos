# ADR-0004: Standard-library-only Python for the playback service

## Context
The playback service is the reliability core. Python 3.13 ships with Trixie.
Third-party wheels mean pip/venv management, compiled extensions on ARM and
supply-chain exposure.

## Decision
The player service, CLI and diagnostics use only the Python standard library
(asyncio, json, tomllib, sqlite3 later). Phase 2's web service may use FastAPI
and other vetted dependencies from Debian packages where possible, isolated in
its own service.

## Consequences
- Installation is a file copy; no network needed to install from a tarball besides apt packages.
- sd_notify and IPC are implemented in-house (small, tested).
