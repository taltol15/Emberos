#!/bin/bash
# Runs emberos-web.service under a real systemd (PID 1) in a Debian Trixie container,
# so the unit's sandbox (RestrictSUIDSGID, IPAddressAllow, capabilities, users) applies.
# Then: first setup with the pairing code, upload, background import, delete.
# NOT a hardware test: no display, no player, shimmed architecture.
#
#   bash tests/integration/systemd-container-test.sh      (needs docker, privileged containers)
set -euo pipefail
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
NAME="emberos-systemd-test-$$"
fail() { echo "FAIL: $*" >&2; docker exec "$NAME" journalctl -u emberos-web --no-pager -n 40 >&2 || true; exit 1; }
cleanup() { docker rm -f "$NAME" >/dev/null 2>&1 || true; }
trap cleanup EXIT

docker run -d --name "$NAME" --privileged --cgroupns=host -v /sys/fs/cgroup:/sys/fs/cgroup:rw \
  -v "$SRC:/src:ro" debian:trixie bash -c '
    apt-get update -qq &&
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
      systemd systemd-sysv dbus mpv ffmpeg python3 python3-aiohttp passwd curl ca-certificates >/dev/null &&
    touch /ready && exec /lib/systemd/systemd' >/dev/null
for _ in $(seq 1 300); do docker exec "$NAME" test -f /ready 2>/dev/null && break; sleep 2; done
docker exec "$NAME" test -f /ready || fail "container setup"
sleep 5

docker exec "$NAME" bash /src/tests/integration/systemd-scenario.sh </dev/null || fail "systemd scenario"
echo "systemd container test: PASS"
