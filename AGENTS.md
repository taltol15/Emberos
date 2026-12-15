# Guidance for AI coding agents

This file applies to any automated contributor (and is a good summary for humans).

## Project in one paragraph
EmberOS is a Raspberry Pi 4 ambient display appliance: Raspberry Pi OS Lite
64-bit (Trixie) + mpv on DRM/KMS + a Python supervisor (`src/emberos`). The
playback service must keep working without network, web UI or user input.

## Rules
- Runtime Python code uses the **standard library only** (ADR-0004). Dev tools: pytest, ruff, mypy.
- Never pass user/config values through a shell. Build argv lists; validate first.
- mpv options from configuration go through `config.validate_mpv_extra_args` (deny-list of dangerous options).
- Scene manifests are untrusted input: keep `scenes/manifest.py` validation strict and add security tests for new fields.
- Do not claim hardware support or performance that was not measured on hardware. Tests that did not run are NOT RUN.
- Never commit media files to git (scenes are generated or distributed as release assets).
- Never add telemetry, analytics, external CDNs or outbound network calls.
- Every architectural change: add/update an ADR in `docs/adr/`.
- Code, comments, commits and docs in English.

## Commands
```sh
python3 -m pytest                       # all tests (integration tests need mpv + ffmpeg)
ruff check . && ruff format --check . && mypy
shellcheck scripts/*/*.sh os/image-builder/build.sh
PYTHONPATH=src python3 -m emberos.tools.gen_scenes --out /tmp/scenes
```

## Layout
- `src/emberos/` application (supervisor, player backends, scenes, display, control socket, CLI, tools)
- `os/` systemd unit, provisioning examples, filesystem configs, pi-gen stage + build script
- `scripts/` install, uninstall, diagnostics, release
- `tests/` unit, security, integration (`tests/hardware` is documentation for manual runs)
- `docs/` architecture, ADRs, security, benchmarks, installation, media, compliance
