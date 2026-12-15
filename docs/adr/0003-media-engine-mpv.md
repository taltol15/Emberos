# ADR-0003: mpv on DRM/KMS as the media engine

## Context
Requirements: full-screen native playback on Raspberry Pi 4 without a desktop,
hardware decoding, seamless looping, scene switching without reinitialising the
display, a machine-readable control/health interface, honest decoder reporting.

Raspberry Pi 4 decoders: H.264 via the stateful V4L2 M2M driver
(`bcm2835-codec`, max 1080p60), HEVC via the stateless V4L2 request API
(`rpi-hevc-dec`, up to 4Kp60). OMX/MMAL are deprecated and removed. There is
**no 4K H.264 hardware decode** on Pi 4.

Options evaluated (desk research; hardware evaluation pending):
| | mpv | VLC (cvlc) | Custom FFmpeg/KMS |
|---|---|---|---|
| DRM/KMS output without X/Wayland | `--vo=gpu --gpu-context=drm`, `--vo=drm` | `--vout=drm` (Raspberry Pi patched VLC) | must be written |
| Pi HW decode | `hwdec=drm` (Raspberry Pi FFmpeg, v4l2-request/HEVC), `v4l2m2m(-copy)` (H.264) | Raspberry Pi's patched VLC uses the same FFmpeg paths; Raspberry Pi recommends VLC on desktop | full control, high effort |
| Control interface | JSON IPC, rich properties (`hwdec-current`, drop counters, `time-pos`) | RC/HTTP interfaces, less structured | own |
| Loop | `loop-file=inf` (seek), gapless playlists | `--loop`/`--repeat` | own (best potential) |
| Complexity | low | low | high |

## Decision
mpv is the first backend, behind the `PlayerBackend` interface. Configuration:
`--vo=gpu --gpu-context=drm --hwdec=drm,v4l2m2m-copy,auto-safe --idle=yes --loop-file=inf`.
The hwdec list is **provisional** until measured with `emberos-bench`.

## Consequences
- Health checks can use real playback progress and decoder status.
- If measurements show mpv cannot hardware-decode H.264 on Trixie, the fallback
  plan is: (1) try `--vo=drm`/other hwdec values, (2) implement `VlcBackend`, (3) custom player.
- Loop alternatives if H-06/H-07 fail: two-entry playlist of the same file with
  `--prefetch-playlist`, gapless audio, re-authoring media (see docs/media/media-authoring.md).

## Validation required (hardware test plan)
H-03 (H.264 HW decode), H-04 (output), H-06/H-07 (loop), H-13 (CPU/memory), experimental HEVC 4K.
