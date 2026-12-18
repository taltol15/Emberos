# EmberOS

**Turn any screen into an atmosphere.**

EmberOS is an open-source, local-first ambient display appliance for the
Raspberry Pi. Flash it, plug in a TV, and get a full-screen fireplace (or
rain, snow, ocean...) with natural sound, controlled from any phone on your
local network. No cloud, no account, no ads, no telemetry.

> **Status: pre-alpha.** Phase 1 (playback appliance) passed hardware tests H-01..H-14 on
> one Raspberry Pi 4 Model B (see `docs/benchmarks/results/`); the 72-hour soak test has not
> been run. Phase 2 (web management page) passed most of its checks on one Pi 4 (see
> ROADMAP.md). Phase 3 (device settings, Wi-Fi setup, HTTPS, scene files, backup) is
> implemented and passes automated tests on x86-64 Linux; it has not yet been verified on a
> Raspberry Pi. The only bundled scenes are
> *synthetic test scenes*; a legally redistributable fireplace video is still an open item
> (see `docs/media/default-media-plan.md`). Your own footage can be added with the web page
> or `emberos-import`.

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

## Phase 2: web management page

- Local page for phone or computer, English and Hebrew (RTL): scenes, play/pause/stop,
  volume, mute, picture fit, TV on/standby over HDMI-CEC where the TV supports it.
- Upload your own video; the device converts it to a seamless loop.
- Weekly schedule (e.g. TV standby at night).
- First setup with a code shown on the TV; no default password; LAN only.
  See [docs/installation/web-management.md](docs/installation/web-management.md).

## Phase 3: appliance features (new, not yet verified on hardware)

- Device name, time zone, restart and shutdown, Wi-Fi from the page, through a small root
  helper with a fixed list of actions (ADR-0010).
- First start without a network: a temporary setup Wi-Fi network with its password on the TV.
- HTTPS with a certificate authority unique to each device, limited to `.local` names and
  home-network addresses (ADR-0011).
- Download a scene as a `.emberscene` file and add it to another device; settings backup and
  restore; storage view and clean-up.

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
| Web management page | [docs/installation/web-management.md](docs/installation/web-management.md) |
| Web API | [docs/architecture/web-api.md](docs/architecture/web-api.md) |
| Development | [docs/development/getting-started.md](docs/development/getting-started.md) |
| Roadmap | [ROADMAP.md](ROADMAP.md) |

## Supported hardware

| Hardware | Status |
|---|---|
| Raspberry Pi 4 Model B (ARM64) | Primary target - playback tested on one board (rev 1.5, 1080p30 H.264); no soak test yet |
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
