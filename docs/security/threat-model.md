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
| T-2 | Malicious package: zip bomb, executable payload, special files (D, E) | import | Size/ratio/count limits, allowlisted extensions, no symlinks/devices, staging + atomic rename | Planned (P2) |
| T-3 | Crafted media exploits FFmpeg/mpv parser (E) | mpv | mpv runs unprivileged, `NoNewPrivileges`, `ProtectSystem=strict`, no network (`IPAddressDeny=any`), empty capability set; upload ffprobe in sandbox | Partly implemented |
| T-4 | Config injects dangerous mpv options (`--script`, `--input-ipc-server`, ...) (E) | config | Deny-list + strict option syntax; argv list, no shell | Implemented |
| T-5 | Local user without group membership controls player (S, T) | control socket | `/run/emberos` 0750, socket 0660 group `emberos`; mpv socket 0600 (umask 077) | Implemented |
| T-6 | Oversized/malformed control requests (D) | control socket | 16 KiB line limit, JSON validation, command allowlist, client cap, idle timeout | Implemented |
| T-7 | Unauthenticated LAN control (S, E) | web | Mandatory admin auth, no default password, pairing code shown on the TV for first setup | Planned (P2/P3) |
| T-8 | Password guessing (S) | web | Argon2id (or scrypt from stdlib if Argon2 unavailable), per-IP + global rate limiting, lockout backoff | Planned (P2) |
| T-9 | CSRF / DNS rebinding from a malicious website in the user's browser (S, T) | web | Session cookie `SameSite=Strict; HttpOnly`, CSRF token for state changes, `Origin`/`Host` allowlist (hostname, `.local`, IPs), strict CORS (none) | Planned (P2) |
| T-10 | Session theft on untrusted LAN (I) | web | HTTPS path: per-device local CA or user-supplied cert; HTTP limitation documented; short session lifetime | Planned (P2) |
| T-11 | Web compromise → root (E) | helper | Separate users; helper accepts only enumerated actions with validated args; no shell; reboot/shutdown rate limited | Planned (P3) |
| T-12 | Shared secrets in image (S, I) | image | No passwords, SSH disabled, host keys removed, machine-id reset, secrets generated on first boot; CI check | Implemented (build script) / Planned (CI check) |
| T-13 | Exposure to the internet (I, E) | network | No UPnP, no port forwarding, binds LAN only, docs warn | Planned (P2) |
| T-14 | Malicious backup restore (T, E) | backup | Signed-by-device (HMAC) backups, schema validation, no paths from backup used unvalidated | Planned (P3) |
| T-15 | Setup access point left open (S, I) | provisioning | Unique WPA2 passphrase shown on screen, auto-disable after setup/timeout | Planned (P3, optional) |
| T-16 | Resource exhaustion: disk full by uploads, log flooding (D) | storage | Quotas + minimum free reserve, streaming uploads, journald caps, `MemoryMax` per service | Partly implemented |
| T-17 | Telemetry/tracking or silent outbound connections (I) | all | None implemented; player has `IPAddressDeny=any`; frontend assets bundled locally (no CDN); review checklist | Implemented (player) |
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
