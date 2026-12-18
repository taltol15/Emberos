# ADR-0011: HTTPS with a certificate authority unique to each device

## Context
Phase 2 served the management page over plain HTTP (threat T-10): anyone on the same
network could read the session cookie. Public certificate authorities cannot issue
certificates for `.local` names or private addresses, a shared certificate in the image would
be a universal secret, and no external service may be contacted.

## Decision
- On first start, `emberos-web` creates with `openssl` (EC P-256, SHA-256):
  - a certificate authority unique to the device (10 years), `pathlen:0`, with critical name
    constraints: DNS `local` and `localhost`, IP 10/8, 172.16/12, 192.168/16, 169.254/16,
    100.64/10, 127/8, fc00::/7, fe80::/10, ::1. A client that enforces name constraints
    rejects anything this CA signs for a public name or address, even if the key leaked;
  - a server certificate (397 days) for `<hostname>.local`, `localhost` and the device's
    current local addresses. It is re-issued when the name or the addresses change (checked
    every 5 minutes and right after a rename) and 30 days before it expires, and reloaded
    without a restart. The CA stays the same.
- Keys live in `/var/lib/emberos-web/tls/` (directory 0700, keys 0600, owner `emberos-web`),
  without a passphrase so the service starts unattended. Nothing is in the image.
- HTTPS listens on port 443 (`[web] https_port`, 0 turns it off). HTTP on port 80 stays on,
  because a phone sees certificate warnings until it trusts the CA; `[web] redirect_http`
  sends browsers to HTTPS once every device trusts it. `/ca.crt` is always served over HTTP.
- The System page offers the CA (`/ca.crt`), shows its SHA-256 fingerprint and short
  install steps; `sudo emberos-webctl ca-fingerprint` prints the same fingerprint locally,
  `sudo emberos-webctl new-ca` replaces the CA.
- Over HTTPS the session cookie is `Secure`. No HSTS: the HTTP page must stay usable for
  devices that do not trust the CA.
- The service reads the host name from `/etc/hostname`: with `ProtectHostname=yes` the
  process keeps the kernel name from its start, so a rename would otherwise not reach the
  certificate or the `Host` allowlist until a restart.

## Alternatives
- Self-signed server certificate without a CA: every address change breaks trust again.
- Keep the CA key in the root helper (ADR-0010) and let it sign: smaller impact if the web
  service is compromised, but the name constraints already limit a stolen key to local names
  and addresses, which that attacker can already reach. Can be revisited.
- User-provided certificates: possible later through the same directory.

## Consequences
- Each phone or computer must install the CA once. Until then, HTTPS shows a warning and
  HTTP still works.
- Clients that ignore name constraints would accept the CA for any name; current Firefox,
  Chrome, Safari and Android enforce them, but this has not been tested on devices here.
- `openssl` and `iproute2` are installed by the installer.

## Validation required
- On a Pi 4 with an iPhone and an Android phone: install the CA, open
  `https://<name>.local/`, no warning; rename the device and open the new name; change
  networks (new address) and reload after 5 minutes (P3 hardware checks in ROADMAP.md).
