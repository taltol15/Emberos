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
`--vo=gpu --gpu-context=drm --profile=fast --hwdec=v4l2m2m,drm,v4l2m2m-copy,auto-safe --idle=yes --loop-file=inf`.

### Update 2026-12-18 (first hardware measurement)
The original provisional list was `--hwdec=drm,v4l2m2m-copy,auto-safe` without a render profile.
Measured on a Raspberry Pi 4 Model B Rev 1.5 at 1080p60 output, H.264 1080p30 content
([results](../benchmarks/results/2026-12-18-rpi4b-rev1.5-bench-matrix-1080p30.md)):
- `hwdec=drm` does not decode H.264 on the Pi 4 (falls back to software); H.264 uses the
  stateful V4L2 M2M decoder. `drm` stays in the list for HEVC (v4l2-request).
- With mpv's default `vo=gpu` renderer, about 15 frames/s were dropped by the VO, whatever the
  decoder (software decoding too): the GL render path, not decoding, was the bottleneck.
- `--profile=fast` removed the drops. Zero-copy `v4l2m2m` used about 5% CPU, half of
  `v4l2m2m-copy` + `fast` (16%).
- `gpu-next` + `v4l2m2m` also had no drops at about 6% CPU; it is the first alternative.
- `vo=drm` used 68% CPU (software conversion/scaling) and is not suitable.

New default: `vo=gpu`, `render_profile=fast`, `hwdec=v4l2m2m,drm,v4l2m2m-copy,auto-safe`.
This still needs H-13 (120 s) and H-15 (72 h soak) on the default. The HEVC path is unmeasured.

## Consequences
- Health checks can use real playback progress and decoder status.
- If measurements show mpv cannot hardware-decode H.264 on Trixie, the fallback
  plan is: (1) try `--vo=drm`/other hwdec values, (2) implement `VlcBackend`, (3) custom player.
- Loop alternatives if H-06/H-07 fail: two-entry playlist of the same file with
  `--prefetch-playlist`, gapless audio, re-authoring media (see docs/media/media-authoring.md).

## Validation required (hardware test plan)
H-03 (H.264 HW decode), H-04 (output), H-06/H-07 (loop), H-13 (CPU/memory), experimental HEVC 4K.
