# V1 scope

## In scope
Everything in the PRD table marked phases 1-4, validated in phase 5 on a
Raspberry Pi 4 Model B.

## Deliberately excluded from V1
| Excluded | Reason |
|---|---|
| Hardware other than Raspberry Pi 4 | Not tested; claims require evidence |
| Browser-based playback (Chromium/Electron/kiosk) | Memory/CPU cost and stability; native DRM playback is the core value |
| HDR output, 4K as a supported feature | Requires validation; 4K HEVC is *experimental* only |
| Cloud features, accounts, remote access, UPnP/port forwarding | Local-first, attack surface |
| Home Assistant / MQTT / HomeKit | Extension points only (control socket, future API) |
| Multi-device sync, community catalog, signed repositories | Post-V1 |
| Audio mixer with independent loops | Reliability risk; V1 supports one embedded or one external track per scene |
| Automatic unattended OS/app updates | Needs validated rollback first; V1 is manual update |
| Custom kernel/distribution | Raspberry Pi OS Lite is sufficient (ADR-0001) |
| Docker, Redis, PostgreSQL, Kubernetes at runtime | Unnecessary complexity |
| Bluetooth audio, touchscreen UI, overlays (clock/weather) | Post-V1 |
