# Security policy

## Supported versions

EmberOS is pre-release. Only the latest commit of the default branch receives fixes.

## Reporting a vulnerability

Please **do not** open a public issue. Use GitHub's private vulnerability
reporting ("Security" tab -> "Report a vulnerability") on the project
repository. Include the affected version, a description, reproduction steps
and the impact you expect.

We aim to acknowledge reports within 7 days and to agree on a disclosure
timeline with you. We credit reporters unless they prefer otherwise.

## Scope

In scope: the EmberOS application, installer, image build definition, default
configuration and documentation. Vulnerabilities in upstream components
(Raspberry Pi OS, Debian packages, mpv, FFmpeg) should be reported upstream;
tell us too if EmberOS configuration makes them exploitable.

## Design

See [docs/security/threat-model.md](docs/security/threat-model.md).
