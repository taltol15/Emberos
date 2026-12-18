# ADR-0008: Filesystem protection strategy

Status: Accepted for V1 (writable root with minimal writes); read-only root deferred.

## Context
Power is cut without warning in households. Options: (a) writable root with
minimal writes, (b) Raspberry Pi OS overlay filesystem (read-only root, tmpfs
upper layer), (c) A/B root partitions.

## Evaluation of (b), Phase 3 (on paper, not tested on hardware)
Raspberry Pi OS offers an overlay root (`raspi-config` > Performance > Overlay File System):
the whole root filesystem becomes read-only and every change lives in RAM until reboot.
With EmberOS that would silently drop, at every restart:
- user scenes (`/var/lib/emberos/scenes`) and player state;
- the web database (admin password, sessions, schedule) and the device CA
  (`/var/lib/emberos-web`);
- Wi-Fi networks (`/etc/NetworkManager/system-connections`), device name (`/etc/hostname`,
  `/etc/hosts`) and time zone (`/etc/localtime`), all written by the helper (ADR-0010).

Making (b) usable needs a separate persistent data partition (ext4) created by the image,
bind mounts or symlinks for every path above, an update flow (disable overlay, update,
enable), and power-cut testing on real hardware. That is image and update work (Phase 4/5),
not something the installer can do safely on an existing system.

## Decision
- V1 keeps (a): EmberOS writes only on user changes, with atomic replace + fsync + directory
  fsync (`state.atomic_write_bytes`), SQLite in WAL mode, root-only keyfiles written to a
  temporary file and renamed, journald caps, imports staged next to the library and
  renamed into place, and leftovers of interrupted uploads removed at service start and on
  the System page (`web/storage.py`).
- (b) with a data partition is reconsidered together with (c), the signed A/B update system
  (post-V1). Until then nothing claims protection against SD card corruption.

## Not claimed
Immunity to SD card corruption or power cuts during a write. Users are advised to use
quality cards (A1/A2) or USB SSD boot. No power-cut test has been run.
