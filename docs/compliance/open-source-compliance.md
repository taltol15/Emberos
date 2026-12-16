# Open-source compliance plan

| Item | Where | Status |
|---|---|---|
| Project license (MIT, approved by the owner on 2026-12-16) | `LICENSE` | Done |
| Third-party notices | `THIRD_PARTY_NOTICES.md` | Initial |
| Image package inventory | `*.packages.txt` from pi-gen | Build script |
| SBOM (SPDX/CycloneDX) for image and tarball | CI (e.g. syft, pinned) | Phase 4 |
| Corresponding source for GPL/LGPL binaries | Debian/RPi archives + written offer or mirrored source packages per release | Phase 4, before first public image |
| Media license manifest | `media/manifests/media-licenses.json` + per-scene `license` | Done for built-in synthetic scenes |
| License scanning of the repo / Python deps | CI (e.g. reuse lint / pip-licenses) | Phase 4 |
| Contribution terms | `CONTRIBUTING.md` | Done |
| Security policy, code of conduct | `SECURITY.md`, `CODE_OF_CONDUCT.md` | Done |
| Trademark/affiliation statements | README | Done |
| Naming conflict review | `docs/architecture/naming.md` | Open - owner decision |

Rules: the image is described as "contains software under multiple licenses",
never as MIT-only. Release artifacts include LICENSE, THIRD_PARTY_NOTICES and
the package list.
