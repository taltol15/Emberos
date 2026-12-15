# EmberOS - Product requirements (V1)

## Vision
Turn any screen into an atmosphere. A household appliance that shows a
realistic ambient scene (initially a fireplace with natural crackle) on a
TV, controlled from a phone on the local network, with no cloud dependency.

## Target users
- Households wanting a decorative fireplace/ambience on a spare TV (kitchen, living room).
- Hobbyists who can flash an SD card but should not need Linux knowledge.

## Primary user journey
1. Download `emberos-rpi4-arm64-vX.Y.Z.img.xz` from GitHub Releases.
2. Flash with Raspberry Pi Imager or balenaEtcher.
3. Insert card, connect HDMI and power.
4. Fireplace appears within ~30 s; a first-boot screen guides pairing if needed.
5. Open `http://emberos.local` (or the shown IP) on a phone; set an admin password.
6. From then on it behaves like an appliance (schedules, scenes, volume).

## Functional requirements (V1)
| ID | Requirement | Phase |
|---|---|---|
| F-1 | Full-screen native video playback, continuous loop, autostart at boot | 1 |
| F-2 | Play/pause/stop, volume, mute, scene switch, fit/fill/stretch | 1 (CLI), 2 (UI) |
| F-3 | Automatic recovery from crashes, frozen playback, missing media, HDMI hotplug | 1 |
| F-4 | Hardware decode status and dropped-frame reporting | 1 |
| F-5 | Scene library with validated manifest; import/export of data-only packages | 1 (format), 2 (import/export) |
| F-6 | Mobile-first web management UI, English + Hebrew (RTL) | 2 |
| F-7 | Authentication, sessions, rate limiting, CSRF/origin checks | 2 |
| F-8 | Streaming uploads with progress and validation | 2 |
| F-9 | Scheduling (daily/weekly/seasonal, quiet hours, overrides, DST-correct) | 3 |
| F-10 | Display control with honest capability reporting (CEC, DPMS, software blank) | 3 |
| F-11 | First-boot provisioning (pairing code, admin password, timezone, name) | 3 |
| F-12 | Backup/restore, storage quotas, factory reset | 3 |
| F-13 | Image + installer distribution with checksums, SBOM, notices | 4 |

## Non-functional requirements
- Offline operation after setup; no telemetry/analytics/ads/accounts.
- Raspberry Pi 4 targets (engineering targets, not promises): stable 1080p30,
  hardware-assisted decode, app memory < 512 MB, mpv CPU < 15 % of total, boot
  to scene ~30 s, 72 h stability.
- Tolerates power loss; minimal SD writes; bounded logs.
- Management services unprivileged; no root command execution from the web.

## Out of scope for V1
See [v1-scope.md](v1-scope.md).
