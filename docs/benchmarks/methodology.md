# Benchmark methodology

Goal: reproducible, honest measurements of playback on real hardware.

## Preparation
1. Fresh boot, EmberOS installed, `sudo systemctl stop emberos-player` (the benchmark owns the display).
2. Wait 2 minutes after boot (background first-boot jobs, apt timers).
3. Record bench conditions (power supply, cooling, storage) via CLI flags.
4. Room temperature noted manually.

## Running
```sh
sudo systemctl stop emberos-player
emberos-bench --media /opt/emberos/scenes/synthetic-fireplace/video.mp4 \
  --duration 120 --power-supply "RPi 5.1V 3A official" --cooling "passive case" \
  --storage "SanDisk Extreme 32GB A2" --out ~/bench
sudo systemctl start emberos-player
```
Default: the configured `vo` with hwdec `v4l2m2m-copy`, `v4l2m2m`, `no` (software reference).
`--hwdec X` (repeatable) picks hwdec values; `--matrix` runs the Raspberry Pi 4 candidate
matrix instead (vo `gpu`/`gpu-next`/`drm`, zero-copy `v4l2m2m` vs `v4l2m2m-copy`,
`--profile=fast`, `--video-sync=display-resample`, software reference). `--mpv-arg=--opt=value`
adds an option to every run (same allowlist rules as `player.extra_args`, plus `--profile=fast`).
Audio goes to the same HDMI ALSA device the player service would use.

Note: `hwdec=drm` does not apply to H.264 on the Pi 4 (H.264 uses the stateful V4L2 M2M
decoder); it silently falls back to software decoding and is therefore not in the matrix.
For the reference content use H.264 High, 1080p30, AAC 48 kHz (synthetic fireplace or a production scene).

## What is measured (every 0.5 s, after a 2 s warm-up)
| Metric | Source | Notes |
|---|---|---|
| Decoder in use | mpv `hwdec-current` | evidence of HW decoding as seen by mpv |
| Dropped frames | mpv `frame-drop-count` (VO), `decoder-frame-drop-count` | mpv resets these when a looped file restarts; the tool accumulates across resets and reports the total and drops/s |
| Frame pacing | mpv `display-fps`, `estimated-vf-fps`, `mistimed-frame-count`, `vo-delayed-frame-count` | raw samples in JSON |
| mpv CPU | `/proc/<pid>/stat` utime+stime / CLK_TCK / wall / ncpu | % of total 4-core capacity |
| System CPU | `/proc/stat` | % of total |
| mpv memory | `/proc/<pid>/smaps_rollup` Rss, Pss | PSS splits shared pages fairly |
| System memory | MemTotal − MemAvailable | excludes reclaimable page cache |
| Page cache | `Cached` | reported separately, not counted as usage |
| Temperature | `/sys/class/thermal/thermal_zone0/temp` | SoC |
| Throttling | `vcgencmd get_throttled` before/after | any bit set is reported |
| Loop boundaries | `time-pos` wrap | drops within ±1 s of each boundary |

GPU/CMA memory (DMA buffers) is not part of RSS; `CmaTotal/CmaFree` are in
the diagnostics report. Additional evidence of hardware decoding: kernel
decoder device activity (`/sys/class/video4linux`), and CPU usage compared with
`hwdec=no`.

## Not measurable by the tool (operator records)
Visual loop quality, audio gaps, A/V sync by eye/ear, boot time by stopwatch.

## Rules
- Never estimate or extrapolate. Missing values are `null`/"NOT RECORDED".
- Publish raw JSON and Markdown together; note the EmberOS commit.
- x86 development machine results are never published as device results.
