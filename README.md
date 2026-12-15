# EmberOS

**Turn any screen into an atmosphere.**

EmberOS is an open-source, local-first ambient display appliance for the
Raspberry Pi. Flash it, plug in a TV, and get a full-screen fireplace (or
rain, snow, ocean...) with natural sound, controlled from any phone on your
local network. No cloud, no account, no ads, no telemetry.

> **Status: Phase 1 (playback appliance) - pre-alpha, not hardware-validated.**
> The playback core, supervisor, installer and image build definition exist
> and pass automated tests on x86-64 Linux. Nothing has been verified on a
> Raspberry Pi yet. The web interface is not built yet (Phase 2). The only
> bundled scenes are *synthetic test scenes*; a real, legally redistributable
> fireplace video is still an open item (see `docs/media/default-media-plan.md`).

## What works today (Phase 1)

- Native full-screen playback with **mpv on DRM/KMS** (no browser, no desktop).
- Seamless-as-possible looping, volume, mute, pause, scene switching, fit/fill/stretch.
- A **supervisor** that checks real playback progress (not just "process
  exists"), recovers from crashes and frozen playback with bounded
  exponential backoff, falls back to a safe scene, waits for a display and
  recovers from HDMI hotplug.
- Persistent settings (volume, mute, scene) with low SD-card write volume.
- Versioned, validated **scene manifest** format (data only).
- Local control CLI `emberctl`, diagnostics `emberos-diag`, benchmark `emberos-bench`.
- Installer for an existing Raspberry Pi OS Lite 64-bit (Trixie), uninstaller.
- pi-gen based image build definition (pinned upstream revision) - not yet run.

## Quick start (existing Raspberry Pi OS Lite)

See [docs/installation/install-on-raspberry-pi-os.md](docs/installation/install-on-raspberry-pi-os.md).

```sh
sudo ./scripts/install/install.sh
emberctl status
```

## Documentation

| Topic | Document |
|---|---|
| Product requirements | [docs/architecture/prd.md](docs/architecture/prd.md) |
| Architecture | [docs/architecture/architecture.md](docs/architecture/architecture.md) |
| Decisions (ADRs) | [docs/adr/](docs/adr/) |
| Threat model | [docs/security/threat-model.md](docs/security/threat-model.md) |
| Scene format | [docs/architecture/scene-format.md](docs/architecture/scene-format.md) |
| Hardware test plan | [docs/benchmarks/hardware-test-plan.md](docs/benchmarks/hardware-test-plan.md) |
| Benchmark methodology | [docs/benchmarks/methodology.md](docs/benchmarks/methodology.md) |
| Development | [docs/development/getting-started.md](docs/development/getting-started.md) |
| Roadmap | [ROADMAP.md](ROADMAP.md) |

## Supported hardware

| Hardware | Status |
|---|---|
| Raspberry Pi 4 Model B (ARM64) | Primary target - **not yet validated** |
| Everything else | Not supported, not tested |

## License

Original EmberOS code is MIT licensed (see [LICENSE](LICENSE)). A built
EmberOS image also contains Raspberry Pi OS / Debian components under their
own licenses (GPL, LGPL and others) - see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). The image as a whole is
**not** MIT licensed.

EmberOS is an independent project and is not affiliated with or endorsed by
Raspberry Pi Ltd or any other company. "Raspberry Pi" is a trademark of
Raspberry Pi Ltd. "EmberOS" is a working name (see
[docs/architecture/naming.md](docs/architecture/naming.md)).
