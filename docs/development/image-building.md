# Building the image

```sh
os/image-builder/build.sh        # needs Docker (privileged), git, python3, ffmpeg
```
- pi-gen revision is pinned in `build.sh` (`PIGEN_COMMIT`) and verified after checkout.
- On x86-64 hosts install `qemu-user-static` + binfmt support; native arm64 is much faster.
- CI: `.github/workflows/image.yml` (manual dispatch, `ubuntu-24.04-arm`), uploads a workflow
  artifact only - never a release.
- Outputs in `build/image/deploy/`: `.img.xz`, `.sha256`, `.build.json`, `.packages.txt`.

Updating pi-gen: pick a new commit on the `arm64` branch, update `PIGEN_COMMIT`,
rebuild, and re-run IMG-01..04 on hardware before release.
