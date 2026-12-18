# ADR-0010: A socket-activated root helper with a fixed action list

## Context
Phase 3 needs actions only root can take: restart and shut down, device name, time zone
and Wi-Fi. The web service must stay unprivileged (ADR-0005, threat T-11): a compromised
web process must not get arbitrary root.

## Decision
- `emberos-helper` (Python standard library) runs as root, started on demand by
  `emberos-helper.socket` (`/run/emberos-helper.sock`, owner root, group `emberos-web`,
  mode 0660). It exits after 60 s without requests.
- Every connection is checked with `SO_PEERCRED`: only uid 0 and `emberos-web` are served.
- One JSON request per connection; actions: `info`, `reboot`, `poweroff`, `set_hostname`,
  `timezones`, `set_timezone`, `wifi_status`, `wifi_scan`, `wifi_connect`, `wifi_forget`,
  `hotspot_start`, `hotspot_stop`. Nothing else, no shell, fixed argv lists.
- Arguments are validated before use: RFC 1123 host label; time zone must be an existing
  file under `/usr/share/zoneinfo` (no `..`, resolved inside); SSID 1-32 bytes without
  control characters; WPA passphrase 8-63 printable ASCII or 64 hex digits.
- Wi-Fi passwords never appear on a command line: they are written to a root-only
  (0600) NetworkManager keyfile, then `nmcli connection reload` / `up`. The same holds for
  the setup network (`hotspot_start`: access point, WPA2-CCMP, `autoconnect=false`,
  shared IPv4 at 10.42.0.1), which the web service opens only while the device is offline
  (`src/emberos/web/provisioning.py`, threat T-15).
- Restart and shutdown are scheduled 3 s later (`systemd-run --on-active=3`) so the page
  receives its answer; at most one per minute.
- One action at a time; every state-changing action is logged to the journal and to the web
  audit log (without secrets).
- The unit is confined despite running as root: `NoNewPrivileges`, `ProtectSystem=true`,
  `ProtectHome`, `PrivateDevices`, syscall filter, capabilities limited to file ownership
  overrides, no IP networking (`IPAddressDeny=any`, only `AF_UNIX`/`AF_NETLINK`).

## Consequences
- A compromised web service can restart the device, rename it, change the time zone and
  Wi-Fi settings, which are exactly the features the owner wants from the web page, but it
  cannot run commands or write arbitrary files as root.
- Wi-Fi requires NetworkManager (default on Raspberry Pi OS Bookworm and Trixie).

## Validation required
- On a Pi 4: restart, shut down, rename (page reachable at the new `.local` name), time
  zone change, Wi-Fi scan/connect/forget (P3 hardware checks in ROADMAP.md).
