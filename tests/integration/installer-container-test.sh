#!/bin/bash
# Installer/uninstaller test inside a Debian Trixie container (CI).
# NOT a hardware test: uname is shimmed to aarch64 (then the real x86-64 path), systemd is not running,
# and /boot/firmware is fake. It verifies idempotency, file layout, the
# appliance-mode backup/restore logic and uninstall/purge behaviour.
#
#   docker run --rm -v "$PWD:/src:ro" debian:trixie bash /src/tests/integration/installer-container-test.sh
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq >/dev/null
apt-get install -y -qq --no-install-recommends mpv ffmpeg python3 python3-aiohttp systemd passwd >/dev/null
mkdir -p /shim
# shellcheck disable=SC2016
printf '#!/bin/sh\nif [ "$1" = -m ]; then echo aarch64; else exec /usr/bin/uname "$@"; fi\n' > /shim/uname
chmod +x /shim/uname
ORIG_PATH=$PATH
export PATH=/shim:$PATH
mkdir -p /boot/firmware
ORIG_CMDLINE="console=tty1 root=PARTUUID=x rootwait"
echo "$ORIG_CMDLINE" > /boot/firmware/cmdline.txt
echo "dtoverlay=vc4-kms-v3d" > /boot/firmware/config.txt
cp -r /src /tmp/src
rm -rf /tmp/src/media/prebuilt-scenes

fail() { echo "FAIL: $*" >&2; exit 1; }

/tmp/src/scripts/install/install.sh --image-build --appliance-display
/tmp/src/scripts/install/install.sh --image-build --appliance-display   # idempotent
for id in emberos-fallback synthetic-fireplace loop-test-1080p30; do
  [ -f "/opt/emberos/scenes/$id/scene.json" ] || fail "scene $id missing"
done
[ "$(readlink /opt/emberos/current)" = "releases/$(PYTHONPATH=/tmp/src/src python3 -c 'import emberos; print(emberos.__version__)')" ] || fail "current link"
id emberos | grep -q video || fail "emberos not in video group"
[ "$(stat -c %a /var/lib/emberos)" = 750 ] || fail "state dir mode"
[ -L /etc/systemd/system/multi-user.target.wants/emberos-player.service ] || fail "service not enabled"
[ -L /etc/systemd/system/multi-user.target.wants/emberos-web.service ] || fail "web service not enabled"
id emberos-web | grep -q '(emberos)' || fail "emberos-web not in group emberos"
id emberos-web | grep -Eq '(video|render|audio)' && fail "emberos-web must not get device groups"
[ "$(stat -c '%a %U %G' /var/lib/emberos/scenes)" = "2770 emberos emberos" ] || fail "scene library mode"
[ -x /usr/local/bin/emberos-webctl ] || fail "emberos-webctl missing"
systemd-analyze verify /etc/systemd/system/emberos-web.service || fail "web unit file invalid"
systemd-analyze verify /etc/systemd/system/emberos-helper.socket /etc/systemd/system/emberos-helper.service \
  || fail "helper units invalid"
[ -L /etc/systemd/system/sockets.target.wants/emberos-helper.socket ] || fail "helper socket not enabled"
grep -q '^SocketGroup=emberos-web' /etc/systemd/system/emberos-helper.socket || fail "helper socket group"
grep -q '^IPAddressDeny=any' /etc/systemd/system/emberos-web.service || fail "web unit must deny non-local IPs"
grep -q "vt.global_cursor_default=0" /boot/firmware/cmdline.txt || fail "cmdline not updated"
[ "$(grep -o 'quiet' /boot/firmware/cmdline.txt | wc -l)" = 1 ] || fail "cmdline tokens duplicated"
[ "$(grep -c '^disable_splash=1' /boot/firmware/config.txt)" = 1 ] || fail "config.txt duplicated"
emberos-diag --json >/dev/null || fail "emberos-diag"
systemd-analyze verify /etc/systemd/system/emberos-player.service || fail "unit file invalid"
grep -Eq '^(DeviceAllow|DevicePolicy|PrivateDevices|ProtectClock)=' /etc/systemd/system/emberos-player.service \
  && fail "unit must not restrict device access (needs /dev/dri, /dev/snd, /dev/video*)"
emberctl status && fail "emberctl should fail without service"
# The web service starts, serves the setup state and shows no default password.
PYTHONPATH=/opt/emberos/current/lib python3 -m emberos.web.app &
WEB_PID=$!
ok=0
for _ in $(seq 1 30); do
  if python3 - <<'PY' 2>/dev/null
import json, urllib.request
r = json.load(urllib.request.urlopen("http://127.0.0.1/api/v1/auth/state", timeout=2))
assert r["setup_required"] is True and r["authenticated"] is False, r
PY
  then ok=1; break; fi
  sleep 1
done
[ "$ok" = 1 ] || fail "web service did not answer"
[ "$(stat -c %a /run/emberos-web/pairing-code)" = 600 ] || fail "pairing code file mode"
emberos-webctl pairing-code | grep -Eq '[0-9]{3} [0-9]{3}' || fail "webctl pairing-code"
python3 - <<'PY' || fail "foreign Host header accepted"
import urllib.error, urllib.request
req = urllib.request.Request("http://127.0.0.1/api/v1/auth/state", headers={"Host": "evil.example"})
try:
    urllib.request.urlopen(req, timeout=2)
except urllib.error.HTTPError as e:
    raise SystemExit(0 if e.code == 421 else 1)
raise SystemExit(1)
PY
kill "$WEB_PID"; wait "$WEB_PID" || true

echo "custom = true" >> /etc/emberos/emberos.toml

/tmp/src/scripts/install/install.sh --image-build --appliance-display   # upgrade keeps config
grep -q "custom = true" /etc/emberos/emberos.toml || fail "config overwritten"

/tmp/src/scripts/uninstall/uninstall.sh --yes
[ "$(cat /boot/firmware/cmdline.txt)" = "$ORIG_CMDLINE" ] || fail "cmdline not restored"
[ ! -e /opt/emberos ] || fail "/opt/emberos left behind"
[ -f /etc/emberos/emberos.toml ] || fail "config removed without --purge"
/tmp/src/scripts/uninstall/uninstall.sh --yes --purge
! id emberos 2>/dev/null || fail "user not removed"
! id emberos-web 2>/dev/null || fail "web user not removed"
[ ! -e /var/lib/emberos-web ] || fail "web state not purged"
[ ! -e /var/lib/emberos ] || fail "state not purged"

# experimental x86-64 PC path: the real (unshimmed) architecture of the CI runner
if [ "$(PATH=$ORIG_PATH uname -m)" = x86_64 ]; then
  rm -rf /boot/firmware
  PATH=$ORIG_PATH /tmp/src/scripts/install/install.sh --image-build --appliance-display > /tmp/pc.log 2>&1 \
    || { cat /tmp/pc.log; fail "x86-64 install"; }
  grep -q "EXPERIMENTAL" /tmp/pc.log || fail "x86-64 install did not say experimental"
  grep -q "platform: pc" /tmp/pc.log || fail "platform not reported"
  [ -L /etc/systemd/system/multi-user.target.wants/emberos-player.service ] || fail "pc: service not enabled"
  PATH=$ORIG_PATH /tmp/src/scripts/uninstall/uninstall.sh --yes --purge >/dev/null
fi
echo "installer container test: PASS"
