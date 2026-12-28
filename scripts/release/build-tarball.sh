#!/usr/bin/env bash
# Build the installer tarball for "install on existing Raspberry Pi OS".
# Output: dist/emberos-<version>.tar.gz and .sha256
#   --with-scenes DIR   bundle prebuilt scenes (saves generation time on the Pi)
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
VERSION="$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' "$REPO/src/emberos/__init__.py")"
SCENES=""
while [ $# -gt 0 ]; do
  case "$1" in
    --with-scenes) SCENES="$2"; shift ;;
    *) echo "unknown option $1" >&2; exit 1 ;;
  esac
  shift
done
NAME="emberos-$VERSION"
DIST="$REPO/dist"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/$NAME/scripts" "$TMP/$NAME/media" "$DIST"
cp -a "$REPO/src" "$REPO/os" "$TMP/$NAME/"
cp -a "$REPO/scripts/install" "$REPO/scripts/uninstall" "$REPO/scripts/diagnostics" "$TMP/$NAME/scripts/"
cp "$REPO/LICENSE" "$REPO/THIRD_PARTY_NOTICES.md" "$REPO/README.md" "$REPO/CHANGELOG.md" "$TMP/$NAME/"
cp -a "$REPO/docs/installation" "$TMP/$NAME/docs-installation"
cp -a "$REPO/homeassistant" "$TMP/$NAME/homeassistant"
rm -rf "$TMP/$NAME/os/image-builder"
find "$TMP" -name '__pycache__' -prune -exec rm -rf {} +
if [ -n "$SCENES" ]; then
  cp -a "$SCENES" "$TMP/$NAME/media/prebuilt-scenes"
fi
# Reproducible-ish archive: fixed owner, sorted entries, fixed mtime.
EPOCH="$(git -C "$REPO" log -1 --format=%ct 2>/dev/null || echo 0)"
tar --sort=name --owner=0 --group=0 --numeric-owner --mtime="@$EPOCH" \
  -C "$TMP" -czf "$DIST/$NAME.tar.gz" "$NAME"
(cd "$DIST" && sha256sum "$NAME.tar.gz" > "$NAME.tar.gz.sha256")
echo "$DIST/$NAME.tar.gz"
cat "$DIST/$NAME.tar.gz.sha256"
