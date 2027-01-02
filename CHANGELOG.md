# Changelog

All notable changes are documented here. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
versioning: [SemVer](https://semver.org/).

## [Unreleased]

### Added
- Home Front Command (Pikud HaOref) alerts on the TV, **assistance only** and off by
  default: early warning (orange band), alert (the whole screen red, optionally muting the
  scene and turning the TV on over HDMI-CEC) and "the event has ended" (green band), in
  Hebrew or English, with a note on the screen to follow the official alerts. The state
  comes from Home Assistant (community integration `oref_alert` and a new blueprint);
  EmberOS fetches nothing itself. Levels that are not repeated expire. Test buttons on the
  System page.

### Fixed
- Weather and alert messages that Home Assistant publishes in Python form (single quotes,
  as a template's dictionary can come out) are accepted; before, they were dropped without
  a log line. Received and rejected weather and alert messages are now logged.
- The last weather from Home Assistant is kept across restarts of the player (it was lost
  until the next update from Home Assistant, up to 30 minutes).

## [0.3.0] - 2026-12-28

### Added
- Home Assistant: EmberOS can connect to an MQTT broker on the home network and appears in
  Home Assistant by itself (MQTT discovery) with fire on/off, scene, volume, mute, clock
  mode, TV screen (over HDMI-CEC) and a status sensor. Off by default; set up on the
  System page or with `PUT /api/v1/homeassistant`. Control from outside the home goes
  through Home Assistant's own remote access; EmberOS opens nothing to the internet. Uses a
  small built-in MQTT client (ADR-0012). See docs/installation/home-assistant.md.
- On-screen info: besides the clock and date, the weather (sent by Home Assistant through a
  ready blueprint; EmberOS itself fetches nothing from the internet) and a personal message
  (from the page or the new Home Assistant "Message" entity). Each part can be turned on
  or off. Effects: fade, or fade and move to the next corner each time it appears (also
  against burn-in).

### Fixed
- Setup Wi-Fi: when joining the home Wi-Fi from the setup network failed (for example a
  wrong password), the caption disappeared from the TV as if it had worked, the device stayed
  offline and the setup network came back only about 15 minutes later with a new password
  (the result of the join was never checked). Now the TV shows "joining", then "connected"
  with the page address, or why it failed; after a failure the same setup network (same name
  and password) opens again at once, and the Wi-Fi profile that failed is removed (or the
  previously saved one restored) so NetworkManager does not keep retrying it.
- Setup Wi-Fi on a device with a flaky Wi-Fi connection: the setup network opened again and
  again (each time taking the radio for 10 minutes, so the device could not reconnect). It
  now waits up to an hour while a saved network is in range.

### Changed
- The installer turns off Wi-Fi power saving through a NetworkManager drop-in
  (`/etc/NetworkManager/conf.d/50-emberos-wifi.conf`, removed by the uninstaller); on a
  Raspberry Pi it often makes the Wi-Fi drop every few minutes.

## [0.2.0] - 2026-12-28

First published preview (pre-release); 0.1.0 was prepared but never published.
Release notes: docs/releases/v0.2.0.md.

### Added
- Clock on the screen: off, always, or for a few seconds every few minutes (aligned to the
  wall clock). Date in English or Hebrew, 24- or 12-hour time, corner, size and opacity, set
  on the System page or with `emberctl clock`. Drawn by the player as an OSD layer (no
  re-encoding); in "always" mode it moves by a few pixels every minute against burn-in, and
  it steps aside for the setup caption. Included in the settings backup (`player.clock`).
- The installer and image add `fonts-dejavu-core` (Hebrew glyphs for the on-screen text).

## [0.1.0] - 2026-12-19

Prepared as the first preview but not published; its content ships in 0.2.0.

### Added (Phase 3, not yet verified on hardware)
- `emberos-helper` (ADR-0010): socket-activated root helper with a fixed action list.
  The web page can now restart and shut down the device, change its name and time zone,
  and scan, join and forget Wi-Fi networks.
- Scene packages (`.emberscene`): download any scene from its card and add it to another
  device from the upload page. Imports are checked strictly (see
  docs/architecture/scene-format.md) and a scene with the same ID is replaced only after
  confirmation.
- Settings backup: download the schedule, player settings, device name and time zone as a
  JSON file from the System page and restore it on this or another device. The file never
  holds the password, sessions or Wi-Fi passwords, and it is validated strictly on restore.
- HTTPS (ADR-0011): each device creates its own certificate authority, limited to `.local`
  names and local addresses, and a server certificate that follows name and address changes.
  The System page offers the certificate with install steps and its fingerprint
  (`emberos-webctl ca-fingerprint`, `new-ca`). HTTP stays available; `[web] redirect_http`.

- First start without a network: after 90 seconds offline the device opens a setup Wi-Fi
  network (new random WPA2 password, shown on the TV), lets the owner pick the home Wi-Fi on
  the System page, and closes it when online or after 30 minutes. A device that knows a
  Wi-Fi network waits 15 minutes and gives the radio back after 10.

- Storage view on the System page (free space, scenes by size, delete) and clean-up of
  leftovers of interrupted uploads, also done automatically when the web service starts.
- ADR-0008: the read-only overlay root was evaluated and deferred (it would drop scenes,
  passwords, Wi-Fi and name changes at every restart without a separate data partition).

- Experimental installer support for x86-64 PCs with Debian 13 and no desktop (not tested on
  PC hardware); the installer warns when a desktop would hide the player.
- Public README in English and Hebrew, PC install guide, download links.

### Fixed (Phase 3)
- After renaming the device, `<new-name>.local` was refused (421) until the web service
  restarted: with `ProtectHostname=yes` it kept the old name. The name is now read from
  `/etc/hostname`.

### Fixed
- Web uploads failed to import on the device: the temporary scene directory was created with
  the setgid bit, which `RestrictSUIDSGID=yes` in `emberos-web.service` refuses (EPERM). The
  directory now inherits setgid from the scene library. A new CI test runs the web service
  under a real systemd to catch sandbox problems (`tests/integration/systemd-container-test.sh`).
- TV power: a command the display did not acknowledge was reported as sent (cec-ctl exits 0
  on NACK). Delivery is now read from the transmit status; displays without a CEC address
  (most computer monitors) are reported as such, with a translated explanation.

### Added (Phase 2, partly verified on one Pi 4)
- The main page shows a running import with its progress.
- `emberos-web.service`: local management page and JSON API (aiohttp from Debian, ADR-0009),
  English and Hebrew with RTL, no external assets, strict CSP.
- First setup with a 6-digit code shown on the TV (player on-screen caption); scrypt password,
  rate limiting, HttpOnly SameSite=Strict session cookie, CSRF token, Origin and Host checks,
  audit log. `emberos-webctl` (pairing-code, reset-password, status).
- Uploads streamed to disk with size and free-space limits, then converted in the background
  with the `emberos-import` pipeline (progress, cancel); user scenes can be deleted.
- Weekly schedule: play a scene at a volume, stop, or TV standby; overnight windows.
- Player control commands `overlay`, `display` (HDMI-CEC through `cec-ctl`, reported as
  unsupported when no CEC device exists) and `system`.
- Avahi announcement of the page (`_http._tcp`). The installer adds `python3-aiohttp` and
  `v4l-utils`, the `emberos-web` user and a shared, setgid user scene library.

### Changed
- Playback default after the first Raspberry Pi 4 measurement: `render_profile = "fast"` and
  `hwdec = "v4l2m2m,drm,v4l2m2m-copy,auto-safe"` (zero-copy H.264); see ADR-0003.
  The example config now leaves these keys commented out so defaults apply.

### Fixed
- Dropped-frame counts in `emberctl status` and `emberos-bench` are now accumulated across
  loop restarts (mpv resets its counters on every loop of a looped file).
- `emberos-bench` routes audio to the same HDMI ALSA device as the player service.

### Added
- `emberos-import`: re-encode your own video to the Pi 4 profile, build a crossfade loop,
  optionally replace the audio, and install it as a user scene.
- `emberos-bench --matrix` (Raspberry Pi 4 vo/hwdec candidate matrix) and `--mpv-arg`.
- Phase 0: product requirements, architecture, threat model, ADRs 0001-0008, risk register,
  hardware test plan, benchmark methodology, media and compliance plans.
- Phase 1 playback appliance:
  - mpv/DRM player backend behind a player abstraction, with JSON IPC.
  - Playback supervisor: progress-based health checks, freeze detection, bounded
    exponential backoff, fallback scene, display wait and HDMI hotplug recovery,
    systemd watchdog integration.
  - Scene manifest format v1 with validation (path traversal, symlink escape, type allowlist).
  - Persistent user state with atomic, debounced writes.
  - Local control socket and `emberctl`; `emberos-diag`; `emberos-bench`.
  - Procedurally generated CC0 scenes: fallback glow, synthetic fireplace, loop test patterns.
  - Installer/uninstaller for Raspberry Pi OS Lite 64-bit (Trixie), appliance display mode.
  - pi-gen stage and build script (pinned pi-gen revision).
  - Guided hardware validation script.
  - CI: lint, format, mypy, shellcheck, tests (incl. real mpv), installer container test, tarball.
