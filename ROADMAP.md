# Roadmap

Phases follow the project plan. A phase is complete only when its acceptance
criteria are met **with evidence**; hardware criteria require measurements on
a real Raspberry Pi 4.

| Phase | Content | Status |
|---|---|---|
| 0 | Architecture, ADRs, threat model, plans | Done (living documents) |
| 1 | Playback appliance: mpv/DRM, loop, autostart, watchdog, fallback, diagnostics, installer | Checkpoint closed by owner decision on 2026-12-18: H-01..H-14 passed on one Pi 4; H-15 (72 h soak) NOT RUN, waived by the owner and moved to Phase 5; crackle audibility not verified |
| 2 | Management platform: FastAPI API, auth, SQLite, web UI (EN/HE, RTL), uploads, scene library, mDNS | Not started (unblocked) |
| 3 | Appliance: scheduler, display power (CEC/DPMS), first-boot provisioning, backup/restore, storage mgmt, overlay FS | Not started |
| 4 | Distribution: image CI, release artifacts, SBOM, signing, secret/license scanning, docs | Partially scaffolded |
| 5 | Beta: hardware benchmarks, 72 h soak (H-15, waived at the Phase 1 checkpoint), security review, RC | Not started |

## Next steps after the Phase 1 checkpoint

1. ~~Decide the default hwdec path from measured results (ADR-0003 update).~~ Done 2026-12-18.
2. Decide whether loop quality needs a different strategy (playlist double-buffer, re-muxing guidance).
3. Obtain the production fireplace footage (see docs/media/default-media-plan.md). Until then,
   owners can play their own footage with `emberos-import`.
4. Start Phase 2: management service as a separate systemd unit talking to the control socket.

## Explicitly not in V1

See docs/architecture/v1-scope.md.
