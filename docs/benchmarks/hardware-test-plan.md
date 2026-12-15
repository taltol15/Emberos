# Hardware test plan

Physical tests on a Raspberry Pi 4 Model B. CI, containers and QEMU never
count as evidence for anything in this document.

Result vocabulary: **PASS**, **FAIL**, **SKIPPED** (deliberately not run),
**BLOCKED** (could not run because of a dependency), **NOT RUN** (default).

## Test bench record (fill in for every session)
| Item | Value |
|---|---|
| Board / RAM | Raspberry Pi 4 Model B, 4 GB |
| Power supply | (model, rating; official 5.1 V 3 A recommended) |
| Cooling | (none / passive case / fan) |
| Storage | (SD card brand/model/class, or USB SSD) |
| OS image | (file name + date, e.g. 2026-12-xx-raspios-trixie-arm64-lite) |
| Display | (TV/monitor model, resolution, HDMI port used) |
| Network | (Ethernet / Wi-Fi) |

## Phase 1 checkpoint (run `scripts/diagnostics/hardware-validation.sh`)
| ID | Test | Method | Pass criterion |
|---|---|---|---|
| H-01 | Service active after boot | automatic | `systemctl is-active` = active |
| H-02 | Cold boot to scene | stopwatch: power on → first fire frame | automatic start; time recorded (target ≈ 30 s, not a pass criterion yet) |
| H-03 | H.264 1080p30 HW decode | `hwdec-current` while playing synthetic fireplace | not `no` |
| H-04 | Clean full-screen output | visual | no console text, cursor, login prompt; full screen |
| H-05 | HDMI audio | listen | crackle and beep audible on the display's speakers |
| H-06 | Loop picture continuity | watch ≥ 4 boundaries of `loop-test-1080p30` | no black frame/flash, no visible stall |
| H-07 | Loop audio continuity | listen at same boundaries | no gap, click or doubled beep |
| H-08 | Crash recovery | SIGKILL mpv | playing again within ~10 s, restart counted |
| H-09 | Freeze recovery | SIGSTOP mpv | detected and recovered within ~40 s |
| H-10 | HDMI hotplug | unplug 10 s, replug | picture and sound return without intervention |
| H-11 | Persistence | set volume/scene, restart service | values restored |
| H-12 | Power/thermal | `vcgencmd get_throttled` after session | `0x0` |
| H-13 | Benchmark | `--bench`: emberos-bench, 120 s per hwdec candidate | numbers recorded (targets below are informational) |
| H-14 | Power interruption | pull power during playback 5×, boot each time | boots and plays every time; note any fsck messages |
| H-15 | 72 h stability | leave playing; check `emberctl status` + `emberos-diag` every 24 h | no stop, RSS of mpv/python stable (±10 %), no throttling |

## Additional (later phases / experimental)
| ID | Test |
|---|---|
| H-20 | 1080p60 H.264 (`gen_scenes --benchmark`, `loop-test-1080p60`) |
| H-21 | 4K HEVC 30p experimental (`loop-test-2160p30-hevc`, 4K display, `hdmi_enable_4kp60` if 60p) |
| H-22 | USB audio device |
| H-23 | USB storage removal during playback of a USB-stored scene |
| H-24 | Display power control (CEC / DPMS) - Phase 3 |
| IMG-01 | Flashed EmberOS image boots to scene without interaction |
| IMG-02 | Image has no usable default login (console, SSH) |
| IMG-03 | No first-boot user wizard blocks the screen |
| IMG-04 | cloud-init `user-data` on the boot partition can add an SSH key |

## Informational performance targets (from the brief, not promises)
1080p30 stable, mpv CPU < 15 % of total (4 cores), non-cache memory < 512 MB,
boot ≈ 30 s, 72 h stable. See [methodology.md](methodology.md).

## Reporting
Commit unedited reports to `docs/benchmarks/results/`. A FAIL is a valid,
valuable result - do not re-run until it passes without recording the failures.
