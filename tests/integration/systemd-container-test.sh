#!/bin/bash
# Runs emberos-web.service and emberos-helper under a real systemd (PID 1) in a Debian Trixie container,
# so the unit's sandbox (RestrictSUIDSGID, IPAddressAllow, capabilities, users) applies.
# Then: first setup with the pairing code, upload, background import, delete.
# NOT a hardware test: no display, no player, shimmed architecture.
#
#   bash tests/integration/systemd-container-test.sh      (needs docker)
set -euo pipefail
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
NAME="emberos-systemd-test-$$"
fail() { echo "FAIL: $*" >&2; docker exec "$NAME" journalctl -u emberos-web -u emberos-helper --no-pager -n 60 >&2 || true; exit 1; }
cleanup() { docker rm -f "$NAME" >/dev/null 2>&1 || true; }
trap cleanup EXIT

# Not --privileged: without CAP_SYS_TIME nothing in the container can change the host clock
# (systemd-timedated passes the time zone to the kernel, which shifts the clock once when
# allowed). CAP_SYS_ADMIN is needed for systemd as PID 1 and for hostnamed.
docker run -d --name "$NAME" --cap-add SYS_ADMIN --cap-drop SYS_TIME \
  --security-opt seccomp=unconfined --security-opt apparmor=unconfined \
  --tmpfs /run --tmpfs /run/lock --cgroupns=host -v /sys/fs/cgroup:/sys/fs/cgroup:rw \
  -v "$SRC:/src:ro" debian:trixie bash -c '
    apt-get update -qq &&
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
      systemd systemd-sysv dbus mpv ffmpeg python3 python3-aiohttp passwd curl ca-certificates >/dev/null &&
    touch /ready && exec /lib/systemd/systemd' >/dev/null
for _ in $(seq 1 300); do docker exec "$NAME" test -f /ready 2>/dev/null && break; sleep 2; done
docker exec "$NAME" test -f /ready || fail "container setup"
sleep 5

docker exec "$NAME" bash ${DEBUG:+-x} /src/tests/integration/systemd-scenario.sh </dev/null || fail "systemd scenario"
echo "systemd container test: PASS"
