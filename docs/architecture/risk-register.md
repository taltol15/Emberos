# Risk register

Likelihood/Impact: L/M/H. Owner: project lead unless noted. Reviewed: 2026-12-15.

| ID | Risk | L | I | Mitigation | Status |
|---|---|---|---|---|---|
| R-01 | mpv on Raspberry Pi OS Trixie does not use the hardware H.264 decoder with the chosen `hwdec`/`vo` combination | M | H | Candidate list + `emberos-bench --matrix`; status reports `hwdec-current`; VLC kept as alternative backend | Mitigated for H.264 1080p30 on one Pi 4 (2026-12-18: zero-copy `v4l2m2m` + `--profile=fast`, see ADR-0003); soak pending |
| R-02 | Visible/audible glitch at every loop boundary (seek flush in V4L2 decoder, AAC priming gap) | H | M | Loop test pattern + beep; authoring guide (closed GOP, matching A/V length, FLAC/Opus external audio); alternatives in ADR-0003 | Open - H-06/H-07 |
| R-03 | No legally redistributable, high-quality fireplace footage available in time | M | H | Owner-recorded original footage (preferred), CC0/CC-BY sources with documented provenance; synthetic scene clearly labelled as test content | Open |
| R-04 | SD card corruption from power loss | M | H | Minimal writes, atomic replace + fsync, bounded journald; overlayfs evaluation; documented recovery; no immunity claim | Open |
| R-05 | Thermal throttling / under-voltage on Pi 4 without cooling or with weak PSU | M | M | Diagnostics report `get_throttled`; docs require official 5V/3A PSU; benchmark records cooling | Open |
| R-06 | HDMI hotplug / TV standby breaks DRM output permanently | M | M | sysfs connector polling, restart on change; hardware test H-10 | Open |
| R-07 | DRM master unavailable to unprivileged service (getty/fbcon interplay) | L | H | Service in video/render groups, tty1 getty masked in appliance mode; validate H-01/H-04 | Open |
| R-08 | Raspberry Pi OS / mpv / FFmpeg package changes break playback after updates | M | H | No unattended upgrades; pinned pi-gen revision; release notes record package versions | Accepted for V1 |
| R-09 | LAN attacker controls the device (Phase 2 web API) | M | M | Auth, sessions, CSRF/origin checks, rate limits, no root from web, HTTPS path | Planned |
| R-10 | Malicious scene packages (path traversal, zip bombs, parser exploits in FFmpeg) | M | H | Strict manifest validation (implemented), package limits, ffprobe in sandbox, data-only packages | Partly mitigated |
| R-11 | Name conflict / trademark issue with "EmberOS" | M | M | Investigation documented (naming.md); owner decision before public release | Open |
| R-12 | GPL/LGPL obligations not met for image redistribution | L | H | Notices, package manifest, source offer / source mirroring before release | Planned (Phase 4) |
| R-13 | pi-gen custom image + cloud-init/first-user behaviour differs from official images (e.g. user-rename wizard) | M | M | Installer path is primary for the first checkpoint; image tests IMG-01..04 | Open |
| R-14 | Boot to scene > 30 s | M | L | Measure (H-02); trim services; consider disabling cloud-init after first boot | Open |
| R-15 | Software decoding silently used, overheating the Pi | L | M | Warning in status/logs/diagnostics; benchmark records hwdec | Mitigated |
