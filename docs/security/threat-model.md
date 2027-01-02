# EmberOS threat model

Method: STRIDE per component, assets first. Scope: V1 (Phases 1-3). Status
column: **Implemented** (Phase 1, tested), **Planned** (designed, phase noted).

## Assets
1. Device integrity (no attacker code execution, especially as root).
2. Household privacy (no data leaves the device; usage patterns not exposed).
3. Availability of the ambient experience.
4. Admin credentials and session secrets.
5. The LAN (the device must not become a pivot or an open service).

## Trust boundaries
```
[Internet] ─x─ (no inbound, no outbound by EmberOS) ─x─ [Home router]
[LAN devices] ──HTTP(S) :80/:443──► emberos-web (Phase 2)  ──unix socket──► emberos-player ──► mpv
                                       │                                         ▲
                                       └──unix socket (allowlist)──► emberos-helper (root, Phase 3)
[Physical access: SD card, HDMI, USB, keyboard]
[Imported content: scene packages, uploads, backups]  ──validation──► /var/lib/emberos
```

## Threats and mitigations

| # | Threat (STRIDE) | Component | Mitigation | Status |
|---|---|---|---|---|
| T-1 | Malicious manifest escapes scene directory (path traversal, symlinks) (T, E) | scenes | Strict relative-path regex, `..`/absolute rejected, resolve-inside check, symlinked manifests/dirs ignored | Implemented (tests/security) |
| T-2 | Malicious package: zip bomb, executable payload, special files (D, E) | import | Size/ratio/count limits, allowlisted extensions, regular files only, safe relative names, staging inside the library + atomic rename, mandatory sha256, no unreferenced files, built-in IDs protected, ffprobe check (H.264 ≤ 1080p) before the scene is offered; runs as `emberos-web` inside its sandbox | Implemented (tests/security/test_scene_package.py) |
| T-3 | Crafted media exploits FFmpeg/mpv parser (E) | mpv | mpv runs unprivileged, `NoNewPrivileges`, `ProtectSystem=strict`, no network (`IPAddressDeny=any`), empty capability set; uploads are probed and re-encoded by ffprobe/ffmpeg inside `emberos-web.service` (separate user, no device access, `PrivateDevices`, `ProtectSystem=strict`, LAN-only IP filter, syscall filter) before the player ever opens them | Implemented (sandboxing); parser bugs themselves remain a residual risk |
| T-4 | Config injects dangerous mpv options (`--script`, `--input-ipc-server`, ...) (E) | config | Deny-list + strict option syntax; argv list, no shell | Implemented |
| T-5 | Local user without group membership controls player (S, T) | control socket | `/run/emberos` 0750, socket 0660 group `emberos`; mpv socket 0600 (umask 077) | Implemented |
| T-6 | Oversized/malformed control requests (D) | control socket | 16 KiB line limit, JSON validation, command allowlist, client cap, idle timeout | Implemented |
| T-7 | Unauthenticated LAN control (S, E) | web | Mandatory admin auth, no default password; first setup needs a 6-digit pairing code shown on the TV (5 wrong tries regenerate it); `emberos-webctl reset-password` for recovery | Implemented (tests/security/test_web_api.py) |
| T-8 | Password guessing (S) | web | scrypt (stdlib, n=2^14, r=8, p=1, per-password salt), per-client + global rate limiting, lockout backoff up to 15 min, audit log | Implemented |
| T-9 | CSRF / DNS rebinding from a malicious website in the user's browser (S, T) | web | Session cookie `SameSite=Strict; HttpOnly`, per-session CSRF token header on every state change, `Origin`/`Sec-Fetch-Site` check, `Host` allowlist (IP literals, hostname, hostname.local, localhost, configured names; others get 421), JSON-only bodies, no CORS, strict CSP | Implemented |
| T-10 | Session theft on untrusted LAN (I) | web | HTTPS on port 443 with a CA unique to each device (ADR-0011), name-constrained to `.local` and local addresses; `Secure` cookie over HTTPS; HTTP stays available (the page says it is unencrypted) until the owner turns on `redirect_http`; sessions expire (14 days default) and a password change logs out other sessions | Implemented (tests/security/test_tls.py); not yet verified with phones |
| T-11 | Web compromise → root (E) | helper | Separate users; root helper (ADR-0010) serves only uid 0 and `emberos-web` (SO_PEERCRED), enumerated actions with validated arguments, fixed argv, no shell, Wi-Fi secrets via 0600 keyfiles not argv, restart/shutdown rate limited, confined unit | Implemented (tests/security/test_helper.py, systemd container test) |
| T-12 | Shared secrets in image (S, I) | image | No passwords, SSH disabled, host keys removed, machine-id reset, secrets generated on first boot; CI check | Implemented (build script) / Planned (CI check) |
| T-13 | Exposure to the internet (I, E) | network | No UPnP; `emberos-web.service` uses `IPAddressAllow` for loopback, link-local and private ranges with `IPAddressDeny=any`, so packets from public addresses are dropped even if a router forwards the port; docs warn | Implemented |
| T-14 | Malicious backup restore (T, E) | backup | Restore needs an admin session and CSRF token; strict schema (unknown keys refused, every value validated with the same rules as the API, at most 64 KiB); a backup holds only values an admin could set through the API (schedule, volume, mute, picture fit, scene ID, device name and time zone), never paths, commands, the password hash, sessions or Wi-Fi passwords; device name and time zone are applied only when asked for and go through the helper's own validation. The planned per-device HMAC was dropped: it would prevent restoring onto a new device, and it adds no protection when the file can only contain values the admin may set anyway | Implemented (tests/security/test_backup.py) |
| T-15 | Setup access point left open (S, I) | provisioning | Opens only after 90 s offline on a device without a saved Wi-Fi network (15 min, open at most 10 min, with one); WPA2-PSK (CCMP) with a new random 10-character password per opening, shown only on the TV (reopened with the same name and password only right after a failed switch, so the phone can rejoin; the helper accepts only values of the exact generated form); password in a root-only keyfile, never on a command line; closes when the device is online and after 30 min, then stays closed until a restart; `autoconnect=false`; the page still needs the admin password or the setup code from the TV | Implemented (tests/unit/test_provisioning.py); not yet verified on hardware |
| T-16 | Home Assistant bridge misused (S, T, I) | web / MQTT | Off by default; connects only to the broker the owner names and only if it resolves to a local or VPN address (also enforced by the web unit's `IPAddressAllow`); commands map to a fixed list of player actions with validated values (fire, scene, volume, mute, clock mode, TV screen), at most 2 per second; payloads over 256 bytes and broker packets over 256 KiB are dropped; the broker password is kept in the web service's database (group `emberos-web` only), never returned by the API and never in a settings backup; no TLS to the broker in this version, so the broker password crosses the home network as in a standard Home Assistant setup; anyone allowed to publish to the device's topics on the broker can control it (broker access rules are the owner's) | Implemented (tests/unit/test_homeassistant.py, against Mosquitto); not yet verified with a real Home Assistant |
| T-17 | False, missing or stuck Home Front Command alert on the TV (S, T, D) | player / Home Assistant | Presented everywhere as assistance only, never as an alert system, with a note on the screen to follow the official alerts and no claim of any connection to the Home Front Command; off by default; only the levels ok / pre_alert / alert / end with fixed texts (no text from the network is shown); a level that is not repeated expires (30 min, "end" 10 min) so a lost connection cannot leave it on; alert messages bypass the MQTT rate limit; a false alert needs publish rights on the owner's broker (broker access rules) | Implemented (tests/unit/test_alerts.py, tests/unit/test_supervisor.py, tests/unit/test_homeassistant.py); not yet verified on hardware |
| T-16 | Resource exhaustion: disk full by uploads, log flooding (D) | storage | Upload size limit and minimum free reserve (checked before and during streaming), one upload at a time, one import job at a time, journald caps, `MemoryMax` per service | Implemented |
| T-17 | Telemetry/tracking or silent outbound connections (I) | all | None implemented; player has `IPAddressDeny=any`; web service can only reach local ranges; frontend assets bundled locally (no CDN), CSP `default-src 'self'`; review checklist | Implemented |
| T-18 | Supply chain: dependency or CI compromise (T) | build | Pinned action SHAs, least-privilege workflow permissions, no secrets in PR workflows, pinned pi-gen commit, SBOM, dependency scanning | Partly implemented |
| T-19 | Physical attacker with SD card access (all) | device | Out of scope: physical access = full access. Documented. | Accepted |
| T-20 | Player DoS via repeated crashes (D) | supervisor | Bounded backoff, fallback scene, systemd exponential restart | Implemented |

## HTTP on the LAN (Phase 2 statement)
Plain HTTP lets anyone on the same network observe session cookies and
passwords. V1 will (1) refuse to run without authentication, (2) offer HTTPS
with a per-device certificate authority whose root certificate the user can
install once on their phone (documented flow; not "click through the warning"),
(3) optionally accept a user-provided certificate (e.g. via their own DNS name
and ACME DNS-01 done off-device). The trade-off is documented in the UI.

## Review cadence
Update this document with every phase and before every release candidate.
