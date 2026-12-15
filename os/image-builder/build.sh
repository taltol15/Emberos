#!/usr/bin/env bash
# Build the EmberOS Raspberry Pi 4 image with a pinned pi-gen revision.
#
# Requirements: Docker (privileged containers), git, python3, ffmpeg, xz.
# Native arm64 hosts are fastest; x86-64 hosts need qemu-user-static/binfmt.
# Output: build/image/deploy/emberos-rpi4-arm64-v<version>.img.xz (+ .sha256,
#         build metadata and package manifest).
set -euo pipefail

PIGEN_REPO="https://github.com/RPi-Distro/pi-gen"
# Branch 'arm64' (Raspberry Pi OS Trixie, 64-bit) as of 2026-12-15.
PIGEN_COMMIT="ac7da68984dee90bee0e581a3dd2af067ec824bd"

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
WORK="${WORK:-$REPO/build/image}"
VERSION="$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' "$REPO/src/emberos/__init__.py")"
GIT_COMMIT="$(git -C "$REPO" rev-parse HEAD 2>/dev/null || echo unknown)"
GIT_DIRTY="$(git -C "$REPO" status --porcelain 2>/dev/null | head -c1 | wc -c)"

log() { printf '[image-builder] %s\n' "$*"; }

mkdir -p "$WORK"
PIGEN="$WORK/pi-gen"
if [ ! -d "$PIGEN/.git" ]; then
  git init -q "$PIGEN"
fi
git -C "$PIGEN" fetch -q --depth 1 "$PIGEN_REPO" "$PIGEN_COMMIT"
git -C "$PIGEN" checkout -q --force FETCH_HEAD
git -C "$PIGEN" clean -qfdx -e work -e deploy
ACTUAL="$(git -C "$PIGEN" rev-parse HEAD)"
[ "$ACTUAL" = "$PIGEN_COMMIT" ] || { echo "pi-gen revision mismatch: $ACTUAL" >&2; exit 1; }
log "pi-gen $PIGEN_COMMIT"

# Stage EmberOS sources (only what the device needs) + prebuilt scenes.
STAGE="$PIGEN/stage-emberos"
rm -rf "$STAGE"
cp -a "$HERE/stage-emberos" "$STAGE"
SRC="$STAGE/00-emberos/files/emberos-src"
mkdir -p "$SRC/scripts" "$SRC/media"
cp -a "$REPO/src" "$REPO/os" "$SRC/"
cp -a "$REPO/scripts/install" "$REPO/scripts/uninstall" "$SRC/scripts/"
cp "$REPO/LICENSE" "$REPO/THIRD_PARTY_NOTICES.md" "$SRC/"
rm -rf "$SRC/os/image-builder"
find "$SRC" -name '__pycache__' -prune -exec rm -rf {} +
SCENES="${PREBUILT_SCENES:-$WORK/scenes}"
if [ ! -f "$SCENES/emberos-fallback/scene.json" ]; then
  log "generating built-in scenes"
  PYTHONPATH="$REPO/src" python3 -m emberos.tools.gen_scenes --out "$SCENES"
fi
cp -a "$SCENES" "$SRC/media/prebuilt-scenes"

touch "$PIGEN/stage2/SKIP_IMAGES"
sed "s/@EMBEROS_VERSION@/$VERSION/" "$HERE/config.template" > "$PIGEN/config"

log "building image (this takes a long time)"
(cd "$PIGEN" && ${PIGEN_BUILDER:-./build-docker.sh})

DEPLOY="$WORK/deploy"
mkdir -p "$DEPLOY"
# shellcheck disable=SC2012
IMG="$(ls -t "$PIGEN"/deploy/*emberos-rpi4-arm64*.img.xz | head -n1)"
OUT="$DEPLOY/emberos-rpi4-arm64-v$VERSION.img.xz"
cp "$IMG" "$OUT"
# shellcheck disable=SC2012
INFO="$(ls -t "$PIGEN"/deploy/*.info 2>/dev/null | head -n1 || true)"
[ -n "$INFO" ] && cp "$INFO" "$DEPLOY/emberos-rpi4-arm64-v$VERSION.packages.txt"
(cd "$DEPLOY" && sha256sum "$(basename "$OUT")" > "$(basename "$OUT").sha256")
cat > "$DEPLOY/emberos-rpi4-arm64-v$VERSION.build.json" <<JSON
{
  "emberos_version": "$VERSION",
  "emberos_git_commit": "$GIT_COMMIT",
  "emberos_git_dirty": $([ "$GIT_DIRTY" = 0 ] && echo false || echo true),
  "pi_gen_repository": "$PIGEN_REPO",
  "pi_gen_commit": "$PIGEN_COMMIT",
  "base": "Raspberry Pi OS Lite (Trixie, arm64)",
  "built_at": "$(date -u +%Y-%m-%dT%H:%M:%SZ)",
  "builder_arch": "$(uname -m)",
  "hardware_validated": false
}
JSON
log "done: $OUT"
