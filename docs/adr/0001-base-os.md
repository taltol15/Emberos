# ADR-0001: Raspberry Pi OS Lite 64-bit (Trixie) as base OS

## Context
EmberOS needs a maintained ARM64 Linux with working Raspberry Pi firmware,
KMS display driver, V4L2 video decoders and HDMI audio. Raspberry Pi OS
switched to Debian 13 "Trixie" in October 2025; images through December 2026
are Trixie-based (kernel 6.12 → 6.18 series). Bookworm images remain
available as "legacy".

## Decision
Use the current Raspberry Pi OS Lite 64-bit (Trixie). No custom kernel or
distribution. The installer refuses other releases unless `--force-os`.

## Consequences
- Upstream security updates and Raspberry Pi-specific patches (FFmpeg/V4L2, KMS) for free.
- Trixie uses cloud-init + netplan for first-boot customisation; EmberOS provisioning builds on that.
- systemd ≥ 257 allows `RestartSteps`/`RestartMaxDelaySec` in the unit.
- Bookworm is unsupported (Python and systemd versions are fine, but it is not validated).

## Validation required
Exact image date, kernel and firmware versions are recorded by `emberos-diag` in every hardware report.
