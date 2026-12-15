#!/bin/bash
# Installer/uninstaller test inside a Debian Trixie container (CI).
# NOT a hardware test: uname is shimmed to aarch64, systemd is not running,
# and /boot/firmware is fake. It verifies idempotency, file layout, the
# appliance-mode backup/restore logic and uninstall/purge behaviour.
#
#   docker run --rm -v "$PWD:/src:ro" debian:trixie bash /src/tests/integration/installer-container-test.sh
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq >/dev/null
apt-get install -y -qq --no-install-recommends mpv ffmpeg python3 systemd passwd >/dev/null
mkdir -p /shim
# shellcheck disable=SC2016
printf '#!/bin/sh\nif [ "$1" = -m ]; then echo aarch64; else exec /usr/bin/uname "$@"; fi\n' > /shim/uname
chmod +x /shim/uname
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
grep -q "vt.global_cursor_default=0" /boot/firmware/cmdline.txt || fail "cmdline not updated"
[ "$(grep -o 'quiet' /boot/firmware/cmdline.txt | wc -l)" = 1 ] || fail "cmdline tokens duplicated"
[ "$(grep -c '^disable_splash=1' /boot/firmware/config.txt)" = 1 ] || fail "config.txt duplicated"
emberos-diag --json >/dev/null || fail "emberos-diag"
systemd-analyze verify /etc/systemd/system/emberos-player.service || fail "unit file invalid"
grep -Eq '^(DeviceAllow|DevicePolicy|PrivateDevices|ProtectClock)=' /etc/systemd/system/emberos-player.service \
  && fail "unit must not restrict device access (needs /dev/dri, /dev/snd, /dev/video*)"
emberctl status && fail "emberctl should fail without service"
echo "custom = true" >> /etc/emberos/emberos.toml

/tmp/src/scripts/install/install.sh --image-build --appliance-display   # upgrade keeps config
grep -q "custom = true" /etc/emberos/emberos.toml || fail "config overwritten"

/tmp/src/scripts/uninstall/uninstall.sh --yes
[ "$(cat /boot/firmware/cmdline.txt)" = "$ORIG_CMDLINE" ] || fail "cmdline not restored"
[ ! -e /opt/emberos ] || fail "/opt/emberos left behind"
[ -f /etc/emberos/emberos.toml ] || fail "config removed without --purge"
/tmp/src/scripts/uninstall/uninstall.sh --yes --purge
! id emberos 2>/dev/null || fail "user not removed"
[ ! -e /var/lib/emberos ] || fail "state not purged"
echo "installer container test: PASS"
