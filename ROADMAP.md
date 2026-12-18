# Roadmap

Phases follow the project plan. A phase is complete only when its acceptance
criteria are met **with evidence**; hardware criteria require measurements on
a real Raspberry Pi 4.

| Phase | Content | Status |
|---|---|---|
| 0 | Architecture, ADRs, threat model, plans | Done (living documents) |
| 1 | Playback appliance: mpv/DRM, loop, autostart, watchdog, fallback, diagnostics, installer | Checkpoint closed by owner decision on 2026-12-18: H-01..H-14 passed on one Pi 4; H-15 (72 h soak) NOT RUN, waived by the owner and moved to Phase 5; crackle audibility not verified |
| 2 | Management platform: aiohttp API, auth, SQLite, web UI (EN/HE, RTL), uploads with import, scene library, mDNS, weekly schedule, CEC TV power | Implemented 2026-12-18; automated tests pass on x86-64; on one Pi 4: W-01..W-05, W-07 (owner observation) and W-08 passed; W-06 failed on a monitor without CEC (re-test on a CEC TV) (see below) |
| 3 | Appliance: HTTPS (local CA), privileged helper (reboot, hostname, timezone, Wi-Fi), first-boot provisioning, backup/restore, scene package import/export, overlay FS | Not started (scheduler and CEC power were pulled into Phase 2) |
| 4 | Distribution: image CI, release artifacts, SBOM, signing, secret/license scanning, docs | Partially scaffolded |
| 5 | Beta: hardware benchmarks, 72 h soak (H-15, waived at the Phase 1 checkpoint), security review, RC | Not started |

## Next steps after the Phase 1 checkpoint

1. ~~Decide the default hwdec path from measured results (ADR-0003 update).~~ Done 2026-12-18.
2. Decide whether loop quality needs a different strategy (playlist double-buffer, re-muxing guidance).
3. Obtain the production fireplace footage (see docs/media/default-media-plan.md). Until then,
   owners can play their own footage with `emberos-import`.
4. ~~Start Phase 2: management service as a separate systemd unit talking to the control socket.~~ Done.

## Phase 2 hardware checks (owner, on the Pi)

Results: docs/benchmarks/results/2026-12-18-rpi4b-rev1.5-web-checks.md

| ID | Check | Status |
|---|---|---|
| W-01 | After install, the TV shows the setup caption with address and code | PASS (2026-12-18) |
| W-02 | Setup from a phone with that code; login; logout | PASS (2026-12-18) |
| W-03 | Scene switch, volume, mute, fit from the phone | PASS (2026-12-18) |
| W-04 | Upload a phone video; import finishes; it plays as a loop | PASS (2026-12-18, after fixing a sandbox permission bug) |
| W-05 | Playback stays smooth while an import runs (dropped frames in `emberctl status`) | PASS (720p30 scene; 0 drops during an import) |
| W-06 | TV on/standby button (HDMI-CEC; depends on the TV) | FAIL on a Lenovo monitor (likely no CEC); false success report fixed; re-test on a CEC TV |
| W-07 | A schedule rule a few minutes ahead fires and ends as expected | PASS (owner observation, times not checked in the log) |
| W-08 | `sudo emberos-webctl reset-password` returns to setup mode | PASS (2026-12-18) |

## Explicitly not in V1

See docs/architecture/v1-scope.md.
