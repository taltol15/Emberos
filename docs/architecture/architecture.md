# EmberOS architecture

Status: Phase 1 implemented (unvalidated on hardware); later phases designed.

## 1. System overview

```
 ┌───────────────────────── Raspberry Pi 4 (Raspberry Pi OS Lite 64-bit, Trixie) ───────────────────────┐
 │                                                                                                      │
 │  systemd ──► emberos-player.service (user: emberos, unprivileged, Type=notify, WatchdogSec=30)        │
 │                 │                                                                                    │
 │                 │  Supervisor (asyncio)                                                              │
 │                 │   ├─ health loop: progress, idle, IPC liveness, freeze detection                   │
 │                 │   ├─ backoff + fallback scene + display wait/hotplug                               │
 │                 │   ├─ StateStore  ──► /var/lib/emberos/state.json (atomic, debounced)               │
 │                 │   ├─ SceneLibrary ◄── /opt/emberos/scenes (built-in, ro), /var/lib/emberos/scenes  │
 │                 │   ├─ Display probe ◄── /sys/class/drm (read-only)                                  │
 │                 │   └─ PlayerBackend (abstract) ── MpvBackend ──JSON IPC──► mpv (child process)      │
 │                 │                                                     │ DRM/KMS ──► HDMI ──► TV      │
 │                 │                                                     │ V4L2 M2M / stateless decoder │
 │                 │                                                     │ ALSA (vc4-hdmi) ──► HDMI audio│
 │                 └─ ControlServer: /run/emberos/control.sock (0660, group emberos, JSON lines)        │
 │                         ▲                         ▲                                                  │
 │                    emberctl (CLI)       Phase 2: emberos-web.service (aiohttp, user emberos-web)       │
 │                                                    ▲  HTTP(S) on LAN, auth, CSRF, rate limits        │
 │                                                    │                                                 │
 │  Phase 3: emberos-helper (root, allowlisted actions: reboot, shutdown, hostname, timezone, wifi, CEC)│
 └──────────────────────────────────────────────────────────────────────────────────────────────────────┘
                                                      ▲
                                            phone / tablet / laptop on LAN
```

## 2. Components

| Component | Phase | Language | Privilege | Responsibility |
|---|---|---|---|---|
| `emberos-player.service` (`emberos.daemon`) | 1 | Python stdlib | user `emberos`, groups video/render/audio | Owns playback; must survive everything else failing |
| mpv | 1 | (Debian package) | child of player service | Decode + present video, play audio |
| `emberctl`, `emberos-diag`, `emberos-bench` | 1 | Python stdlib | invoking user (group `emberos` or root) | Local control and diagnostics |
| `emberos-web.service` | 2 | Python, aiohttp (Debian), SQLite | user `emberos-web` | JSON API, auth, static UI, uploads and imports (ADR-0009) |
| scheduler | 2 | inside web service | user `emberos-web` | Weekly rules: play / stop / TV standby through the control socket |
| `emberos-helper` | 3 | Python | root, socket-activated | Narrow allowlist of privileged operations |

Separation rationale (ADR-0005): the playback path has no network listener
and no third-party Python dependencies; a crash, memory leak or exploit in the
web stack cannot stop the fire or gain the player's device access.

## 3. Playback design

- mpv runs with `--idle=yes`, so the DRM output stays initialised between
  scene changes; media is loaded through IPC (`loadfile`), avoiding a blank
  console flash on every switch.
- Looping uses `--loop-file=inf` with demuxer cache. Loop quality is a
  hardware validation item (H-06/H-07); alternatives are listed in ADR-0003.
- Hardware decoding uses an ordered candidate list
  (`drm,v4l2m2m-copy,auto-safe`), provisional until measured. The actual
  decoder in use (`hwdec-current`) is reported in status; software decoding
  raises a visible `software_decoding` warning, never a silent fallback.
- Output: `--vo=gpu --gpu-context=drm`, connector/card auto-selected from
  `/sys/class/drm` (first connected HDMI), mode = display preferred unless
  configured (`drm_mode`).
- Audio: ALSA via mpv; HDMI-A-n mapped to `vc4hdmi(n-1)` with the
  `hdmi:` PCM (IEC958 framing handled by alsa-lib). Software volume in mpv.

## 4. Health model

A running process is not evidence of playback. Every `check_interval` (2 s)
the supervisor probes mpv over IPC and fails the player when:

| Condition | Detection |
|---|---|
| process exited | `returncode` set / IPC EOF |
| unresponsive (deadlock, SIGSTOP, GPU hang) | IPC request timeout (5 s) |
| frozen video | `time-pos` unchanged for `freeze_timeout` (12 s) while not paused |
| unexpected idle | `idle-active` after `startup_grace` (media ended/failed) |
| unplayable media | `loadfile` → `end-file` error, or file-loaded timeout |

Recovery: kill process group → exponential backoff (1, 2, 4 … ≤ 60 s) →
after `max_failures` within `failure_window` switch to the fallback scene →
retry the desired scene after `fallback_retry_after` (15 min). Missing media
(e.g. USB removed) falls back to the default scene, then to
`emberos-fallback`. A healthy period of `stable_after` resets the backoff.
The supervisor pets the systemd watchdog from its own loop; systemd restarts
the service itself with exponential back-off (`RestartSteps`) and never gives
up (`StartLimitIntervalSec=0`).

Display: with no connected connector the player is stopped and the state is
`waiting_for_display`. Any change of connector status or EDID restarts the
player so DRM re-negotiates the mode (hotplug is not counted as a failure).

## 5. Data and filesystem layout

| Path | Owner / mode | Content | Written |
|---|---|---|---|
| `/opt/emberos/releases/<ver>/` | root 0755 | application code (versioned) | install/update only |
| `/opt/emberos/current` | symlink | active release (atomic switch, rollback = relink) | install/update |
| `/opt/emberos/scenes/` | root 0755 | built-in scenes | install/update |
| `/etc/emberos/emberos.toml` | root 0644 | configuration | admin |
| `/var/lib/emberos/` | emberos 0750 | `state.json`, user scenes, backups | on change, debounced |
| `/run/emberos/` | emberos 0750 (tmpfs) | control + mpv sockets | runtime |

SD-card write budget during playback: zero periodic writes from EmberOS.
`state.json` is written only when the user changes something (2 s debounce).
journald is capped (64 MB, 10 min sync interval in appliance mode).

## 6. Control protocol (Phase 1, internal)

Unix socket, JSON lines: `{"cmd": "...", "args": {...}}` →
`{"ok": true, "result": ...}` | `{"ok": false, "error": {"code", "message"}}`.
Commands: `status`, `scenes`, `play`, `pause`, `stop`, `restart-player`,
`volume`, `mute`, `fit`, `scene`. Access is filesystem based (group
`emberos`). The Phase 2 REST API (`/api/v1/...`) maps onto these commands.

## 7. Image and installation (ADR-0006)

Two paths share the same installer (`scripts/install/install.sh`):
1. **Installer** on an existing Raspberry Pi OS Lite 64-bit (Trixie).
2. **Image** built by pi-gen (pinned revision) with an extra `stage-emberos`
   that runs the installer in the chroot with `--image-build`.

## 8. First boot (Phase 3 design)

1. pi-gen first-boot: partition resize, fresh SSH host keys (SSH disabled),
   machine-id generated, cloud-init applies optional `user-data`/`network-config`
   from the boot partition (Wi-Fi, SSH key, hostname - written by Raspberry Pi
   Imager or by hand).
2. `emberos-provision` (oneshot) generates per-device secrets
   (session key, pairing code) into `/var/lib/emberos/secrets` (0600).
3. Player starts the default scene immediately; until an admin password exists
   a discreet overlay shows `http://emberos.local` / IP and the pairing code.
4. The phone opens the URL, enters the pairing code, creates the admin password,
   timezone, device name and default scene. The pairing code is then invalidated.
5. Without network: Ethernet or Wi-Fi via boot-partition `network-config`; an
   optional temporary setup AP (unique WPA2 passphrase shown on screen, auto-
   disabled after setup or 30 min) is a Phase 3 evaluation item.

## 9. Persistent data protection (Phase 3 plan, ADR-0008)

V1 default: writable ext4 root with minimal writes, atomic file replacement +
fsync, SQLite WAL with `synchronous=FULL` for settings, bounded logs. Overlay
read-only root (`raspi-config` overlayfs) is evaluated in Phase 3 with
`/var/lib/emberos` on a separate writable partition. No claim of immunity to
SD-card corruption is made.

## 10. Updates (design for later)

Manual in V1: install a newer release (keeps config/state), rollback by
re-pointing `/opt/emberos/current`. Future: signed release manifests
(minisign/sigstore), channel selection, pre-update backup, health-checked
switch with automatic rollback. No remote command execution, no unattended OS
upgrades until recovery is validated.

## 11. Extension points
- PlayerBackend (alternative players), display backends (CEC/DPMS), the control
  socket (Home Assistant/MQTT bridges as separate unprivileged services), scene
  manifest `format_version`.
