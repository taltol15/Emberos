# ADR-0005: Separate player and management services

## Decision
- `emberos-player.service`: unprivileged, no network sockets (`RestrictAddressFamilies=AF_UNIX AF_NETLINK`,
  `IPAddressDeny=any`), owns mpv and the display.
- `emberos-web.service` (Phase 2): unprivileged separate user, talks to the player only through the
  control socket; the only component listening on the network.
- `emberos-helper` (Phase 3): root, socket-activated, executes a fixed allowlist
  (reboot, shutdown, set hostname/timezone, Wi-Fi profile, CEC power) with validated arguments.

## Consequences
Playback continues if the web stack crashes or is compromised; compromise of the
web service does not give arbitrary root.
