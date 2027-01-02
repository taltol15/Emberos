# Roadmap

Phases follow the project plan. A phase is complete only when its acceptance
criteria are met **with evidence**; hardware criteria require measurements on
a real Raspberry Pi 4.

| Phase | Content | Status |
|---|---|---|
| 0 | Architecture, ADRs, threat model, plans | Done (living documents) |
| 1 | Playback appliance: mpv/DRM, loop, autostart, watchdog, fallback, diagnostics, installer | Checkpoint closed by owner decision on 2026-12-18: H-01..H-14 passed on one Pi 4; H-15 (72 h soak) NOT RUN, waived by the owner and moved to Phase 5; crackle audibility not verified |
| 2 | Management platform: aiohttp API, auth, SQLite, web UI (EN/HE, RTL), uploads with import, scene library, mDNS, weekly schedule, CEC TV power | Implemented 2026-12-18; automated tests pass on x86-64; on one Pi 4: W-01..W-05, W-07 (owner observation) and W-08 passed; W-06 failed on a monitor without CEC (re-test on a CEC TV) (see below) |
| 3 | Appliance: HTTPS (local CA), privileged helper (reboot, hostname, timezone, Wi-Fi), first-boot provisioning, backup/restore, scene package import/export, storage view, overlay FS | Implemented 2026-12-18 except the overlay root (evaluated and deferred, ADR-0008); automated tests pass on x86-64, including a real systemd container; NOT yet verified on a Pi (P3 checks below, all not run) |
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

## Phase 3 hardware checks (owner, on the Pi)

On 2026-12-19 the owner updated the Pi and reported that it works well overall. Individual
checks were not reported, so they stay "Not run" until each is confirmed.

| ID | Check | Status |
|---|---|---|
| P3-01 | Restart and shut down from the System page | Not run |
| P3-02 | Rename the device; the page opens at the new `.local` name (HTTP and HTTPS) | Not run |
| P3-03 | Change the time zone; the clock and schedule follow it | Not run |
| P3-04 | Wi-Fi: scan, connect to a network, forget it | Not run |
| P3-05 | HTTPS: install the device certificate on an iPhone and an Android phone; `https://<name>.local/` opens without a warning; the fingerprint matches `sudo emberos-webctl ca-fingerprint` | Not run |
| P3-06 | HTTPS by IP address after the address changed (new certificate within 5 minutes) | Not run |
| P3-07 | Download a scene, delete it, add the file back; it plays | Not run |
| P3-08 | Settings backup and restore (with and without device name and time zone) | Not run |
| P3-09 | First start without a network: the TV shows the setup network and password; a phone joins it, sets the password, picks the home Wi-Fi; the device switches | Not run |
| P3-10 | The setup network closes once the device is online and does not reopen while online | Not run |
| P3-11 | Storage view and clean-up after an interrupted upload | Not run |
| P3-12 | Playback stays smooth while a scene file is added (dropped frames in `emberctl status`) | Not run |

## Feature checks after 0.1.0 (owner, on the Pi)

| ID | Check | Status |
|---|---|---|
| C-01 | Clock "always": appears within a minute, follows the time zone set on the page, Hebrew date reads correctly | Partly observed: the owner's video of 2026-12-28 shows the clock in "always" mode on a Pi 4 with the correct local time (07:27, matching the recording time) and a correct Hebrew date; "within a minute" and a time zone change were not checked |
| C-02 | Clock "every 15 minutes for 15 seconds": appears at :00/:15/:30/:45 and hides again | Not run |
| C-03 | Playback stays smooth with the clock shown (dropped frames in `emberctl status`) | Not run |
| H-01 | Home Assistant: with the Mosquitto add-on, the page says "Connected" and the device with its controls appears in Home Assistant | Pass (owner, 2026-12-28): the owner reports "Connected"; their screenshot shows the device under MQTT with Clock, Fire, Mute, Scene, TV screen, Volume and Status, and values that match the player (playing, clock always, a scene with a Hebrew name) |
| H-02 | Home Assistant: fire on/off, scene, volume and clock from Home Assistant change the TV within a few seconds; changes made on the page show in Home Assistant | Pass (owner report, 2026-12-28: "everything works" after being asked to try these steps) |
| H-03 | Home Assistant: unplugging the Pi shows the controls as unavailable; after it boots they work again without touching anything | Pass (owner report, 2026-12-28: "everything works" after being asked to try these steps) |
| I-01 | On-screen info: weather from the Home Assistant blueprint shows on the TV in Hebrew and English and updates when the weather changes | Pass (owner report, 2026-12-28: "everything works" after being asked to try these steps) |
| I-02 | On-screen info: a personal message set on the page and from Home Assistant shows on the TV, Hebrew text right to left | Pass (owner report, 2026-12-28: "everything works" after being asked to try these steps) |
| I-03 | On-screen info: "fade" and "fade and move" look smooth on the TV and do not disturb the scene | Pass (owner report, 2026-12-28: "everything works" after being asked to try these steps) |
| A-01 | Alerts: the test buttons show the early warning, the alert and "event ended" on the TV, readable from across the room, and disappear after 15 seconds | Not run |
| A-02 | Alerts: with playback stopped, the test alert still shows on the TV | Not run |
| A-03 | Alerts: an `alert` from Home Assistant (a real one, or published by hand to `emberos/<id>/alert/set`) turns the TV on over HDMI-CEC and mutes the scene; sound returns when it ends (test alerts mute but do not turn the TV on) | Not run |
| A-04 | Alerts: a real state change of `sensor.oref_alert` reaches the TV through the blueprint within a few seconds | Not run |

## Ideas for later versions (not started)

- Photos: turn a set of photos into a scene (slow zoom and crossfades, made once by the
  import pipeline so playback stays hardware-decoded), and a playlist that alternates
  scenes and photo albums.
- Sleep timer and night dimming.

## Explicitly not in V1

See docs/architecture/v1-scope.md.
