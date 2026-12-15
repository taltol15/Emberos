# Media player evaluation plan

Candidates: mpv (selected first, ADR-0003), VLC/cvlc, custom FFmpeg+KMS (only if both fail).

## Matrix (each on Raspberry Pi 4, Raspberry Pi OS Lite Trixie, same media)
| Case | Media |
|---|---|
| A | H.264 High 1080p30, AAC (synthetic fireplace / production scene) |
| B | H.264 1080p60 (`loop-test-1080p60`) |
| C | HEVC Main 2160p30 (`loop-test-2160p30-hevc`) on a 4K display - experimental |
| D | 10 s loop pattern with beep (`loop-test-1080p30`) - loop quality |

## Criteria per player
1. Hardware decoding actually used (player report + CPU vs software reference).
2. DRM/KMS output from a systemd service as unprivileged user.
3. CPU %, RSS/PSS, dropped frames over 120 s (`emberos-bench` for mpv; VLC run measured with the same /proc sampling - to be added as `--player vlc` if needed).
4. Temperature and throttling.
5. Loop boundary: picture and audio continuity (operator judgement + drop counters).
6. A/V sync (beep vs frame counter on the pattern).
7. HDMI compatibility on at least 2 displays (TV + monitor).
8. Control interface: pause/volume/switch latency, status richness.
9. Failure behaviour: corrupt file, missing file, display unplugged.

## mpv configurations to compare
| vo | hwdec | Expectation (to be verified) |
|---|---|---|
| gpu (drm context) | drm | zero-copy DRM PRIME if Raspberry Pi FFmpeg exposes it for H.264 |
| gpu (drm context) | v4l2m2m-copy | HW decode + copy into GL; higher CPU/memory bandwidth |
| drm | v4l2m2m-copy | no GL; CPU scaling may be expensive |
| gpu (drm context) | no | software reference |

Decision rule: pick the simplest configuration that passes 1-6 for case A
and D with mpv CPU < 15 % of total; record results in ADR-0003.
