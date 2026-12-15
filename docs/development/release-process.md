# Release process

Releases require **explicit owner approval**. Nothing is published automatically.

1. All CI green on the release commit; CHANGELOG updated; version bumped in `src/emberos/__init__.py`.
2. Build tarball (`scripts/release/build-tarball.sh --with-scenes ...`) and image (`os/image-builder/build.sh`).
3. Hardware validation on the exact artifacts: hardware test plan (Phase 1 set + IMG-01..04 + H-14/H-15
   for stable releases). Reports committed to `docs/benchmarks/results/`.
4. Compliance: THIRD_PARTY_NOTICES, package list, SBOM (Phase 4), media license manifest, source offer.
5. Owner signs off; tag `vX.Y.Z`; a protected release workflow (Phase 4, environment with required
   reviewer, signing key only available there) attaches artifacts + checksums + signatures.
6. Release notes list: validated hardware, known issues, measured results (links), unvalidated features.

Channels: `dev` (workflow artifacts), `rc` (pre-release, hardware-validated Phase 1 set), `stable`.
