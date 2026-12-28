# Architecture decision records

| ADR | Title | Status |
|---|---|---|
| [0001](0001-base-os.md) | Raspberry Pi OS Lite 64-bit (Trixie) as base OS | Accepted |
| [0002](0002-repository-layout.md) | Simplified monorepo layout | Accepted |
| [0003](0003-media-engine-mpv.md) | mpv on DRM/KMS as the media engine | Accepted, provisional pending hardware evidence |
| [0004](0004-python-stdlib-runtime.md) | Standard-library-only Python for the playback service | Accepted |
| [0005](0005-service-separation.md) | Separate player and management services | Accepted |
| [0006](0006-image-build-pi-gen.md) | Image build with pinned pi-gen + shared installer | Accepted |
| [0007](0007-media-distribution.md) | Media distribution outside git | Accepted |
| [0008](0008-filesystem-protection.md) | Writable root with minimal writes in V1; overlay root deferred | Accepted |
| [0009](0009-web-stack.md) | aiohttp from Debian and a framework-free web UI | Accepted |
| [0010](0010-privileged-helper.md) | Socket-activated root helper with a fixed action list | Accepted |
| [0011](0011-local-https.md) | HTTPS with a certificate authority unique to each device | Accepted |
| [0012](0012-mqtt-client.md) | A small built-in MQTT client for the Home Assistant bridge | Accepted |

Template: Context - Decision - Consequences - Validation required.
