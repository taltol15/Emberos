# ADR-0008: Filesystem protection strategy (proposed)

## Context
Power is cut without warning in households. Options: (a) writable root with
minimal writes, (b) Raspberry Pi OS overlay filesystem (read-only root, tmpfs
upper layer), (c) A/B root partitions.

## Proposal
- V1 default (a): EmberOS writes only on user changes (atomic replace + fsync +
  directory fsync), SQLite with WAL and `synchronous=FULL` (Phase 2), journald capped.
- Phase 3 evaluates (b) with a separate writable `/var/lib/emberos` partition (ext4, `data=journal` or
  `commit=` tuning); updates then require a documented "disable overlay → update → enable" flow.
- (c) is post-V1 (bound to the signed update system).

## Not claimed
Immunity to SD card corruption. Users are advised to use quality cards (A1/A2) or USB SSD boot.
