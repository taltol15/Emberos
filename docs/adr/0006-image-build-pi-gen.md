# ADR-0006: Image build with pinned pi-gen and a shared installer

## Decision
- Use the official `RPi-Distro/pi-gen`, branch `arm64`, pinned to commit
  `ac7da68984dee90bee0e581a3dd2af067ec824bd` (Trixie arm64, 2026-12-15). The build script verifies the commit.
- Stages: `stage0 stage1 stage2 stage-emberos` (Lite base + EmberOS); stage2 image export disabled.
- `stage-emberos` runs `scripts/install/install.sh --image-build --appliance-display` inside the chroot,
  so the image and the "install on existing OS" path are the same code.
- Built-in scenes are generated on the build host and copied in (no encoding under emulation).
- SSH disabled; first user `emberadmin` locked (no password); SSH host keys removed (regenerated on first
  boot); machine-id reset by pi-gen export. Per-device access via cloud-init `user-data` on the boot partition.
- Builds run in CI on native arm64 runners (`ubuntu-24.04-arm`), manual dispatch only.

## Consequences
Image builds are reproducible in configuration (not bit-for-bit: apt mirrors change).
Release builds record pi-gen commit, EmberOS commit and package list.

## Validation required
IMG-01..IMG-04 in the hardware test plan (image boots, no default credentials, first-boot behaviour).
