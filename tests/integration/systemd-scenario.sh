#!/bin/bash
# Inner part of systemd-container-test.sh; runs inside the container as root.
set -euo pipefail
# Docker bind-mounts /etc/hostname and /etc/hosts; replace them with plain files so
# hostnamed and the helper can rename over them as on a real system.
for f in /etc/hostname /etc/hosts; do
  cp "$f" "$f.copy"; umount "$f" 2>/dev/null || true; mv -f "$f.copy" "$f"
done
mkdir -p /shim /boot/firmware
# shellcheck disable=SC2016
printf '#!/bin/sh\nif [ "$1" = -m ]; then echo aarch64; else exec /usr/bin/uname "$@"; fi\n' > /shim/uname
chmod +x /shim/uname
cp -r /src /root/src && rm -rf /root/src/media/prebuilt-scenes
PATH=/shim:$PATH /root/src/scripts/install/install.sh --image-build --no-appliance-display >/root/install.log 2>&1
systemctl daemon-reload
systemctl start emberos-helper.socket emberos-web
for _ in $(seq 1 30); do [ -f /run/emberos-web/pairing-code ] && break; sleep 1; done
[ "$(stat -c '%a %U' /run/emberos-web/pairing-code)" = "600 emberos-web" ]
# HTTPS with the device CA (ADR-0011), created by the sandboxed service itself
T=/var/lib/emberos-web/tls
for _ in $(seq 1 30); do [ -f $T/server.crt ] && break; sleep 1; done
[ "$(stat -c '%a %U' $T)" = "700 emberos-web" ]
[ "$(stat -c '%a %U' $T/ca.key)" = "600 emberos-web" ]
[ "$(stat -c '%a %U' $T/server.key)" = "600 emberos-web" ]
curl -sf http://127.0.0.1/ca.crt | cmp - $T/ca.crt
curl -sf --cacert $T/ca.crt https://localhost/api/v1/auth/state >/dev/null
emberos-webctl ca-fingerprint | grep -q "$(openssl x509 -in $T/ca.crt -noout -fingerprint -sha256 | cut -d= -f2)"

ffmpeg -v error -y -f lavfi -i "testsrc2=s=1280x720:r=30:d=6" -f lavfi -i "sine=f=300:d=6" \
  -c:v libx264 -preset ultrafast -pix_fmt yuv420p -c:a aac -shortest /root/clip.mp4
B=http://127.0.0.1/api/v1; J=/root/jar
CODE="$(tr -d ' ' </run/emberos-web/pairing-code)"
CSRF="$(curl -sf -c $J -H 'Content-Type: application/json' \
  -d "{\"code\":\"$CODE\",\"password\":\"ember-fire-42\"}" $B/auth/setup \
  | python3 -c 'import sys,json; print(json.load(sys.stdin)["csrf"])')"
curl -sf -b $J -H "X-CSRF-Token: $CSRF" \
  -F 'meta={"name":"Sandbox fire","duration":4,"crossfade":1};type=application/json' \
  -F 'video=@/root/clip.mp4;type=video/mp4' $B/uploads >/dev/null
STATE=""
for _ in $(seq 1 180); do
  STATE="$(curl -sf -b $J $B/jobs | python3 -c 'import sys,json; j=json.load(sys.stdin)["jobs"][0]; print(j["state"], j["error"])')"
  case "$STATE" in done*|failed*|cancelled*) break ;; esac
  sleep 1
done
echo "import: $STATE"
[ "${STATE%% *}" = "done" ]
D=/var/lib/emberos/scenes/sandbox-fire
[ "$(stat -c '%U %G' $D)" = "emberos-web emberos" ]
[ -g $D ]                                   # setgid inherited from the library
[ "$(stat -c %a $D/video.mp4)" = 660 ]      # player (group emberos) can read
runuser -u emberos -- test -r $D/video.mp4
# scene package round trip inside the sandbox
curl -sf -b $J -o /root/pkg.emberscene $B/scenes/sandbox-fire/package
curl -sf -b $J -H "X-CSRF-Token: $CSRF" -X DELETE $B/scenes/sandbox-fire >/dev/null
[ ! -e $D ]
curl -sf -b $J -H "X-CSRF-Token: $CSRF" -F 'package=@/root/pkg.emberscene' $B/packages >/dev/null
[ "$(curl -s -o /dev/null -w '%{http_code}' -b $J -H "X-CSRF-Token: $CSRF" \
  -F 'package=@/root/pkg.emberscene' $B/packages)" = 409 ]
curl -sf -b $J -H "X-CSRF-Token: $CSRF" -F 'package=@/root/pkg.emberscene' "$B/packages?replace=1" >/dev/null
[ -g $D ] && [ "$(stat -c %a $D/video.mp4)" = 660 ]
runuser -u emberos -- test -r $D/video.mp4
[ -z "$(ls -A /var/lib/emberos-web/uploads)" ]
curl -sf -b $J -H "X-CSRF-Token: $CSRF" -X DELETE $B/scenes/sandbox-fire >/dev/null
[ ! -e $D ]
# storage: leftovers of an interrupted import are listed and removed inside the sandbox
runuser -u emberos-web -- mkdir /var/lib/emberos/scenes/.stale.import
runuser -u emberos-web -- sh -c 'head -c 1000 /dev/zero > /var/lib/emberos/scenes/.stale.import/part.mp4'
curl -sf -b $J $B/storage | python3 -c 'import sys,json; d=json.load(sys.stdin); assert d["leftover_count"] >= 1, d'
curl -sf -b $J -H "X-CSRF-Token: $CSRF" -X POST $B/storage/cleanup >/dev/null
[ ! -e /var/lib/emberos/scenes/.stale.import ]
# privileged helper through the web API (socket activation, peer check, validation)
DEV="$(curl -sf -b $J $B/device)"
echo "device: $DEV"
echo "$DEV" | python3 -c 'import sys,json; d=json.load(sys.stdin); assert d["available"], d'
curl -sf -b $J -H "X-CSRF-Token: $CSRF" -H 'Content-Type: application/json' -X PUT \
  -d '{"timezone":"Asia/Jerusalem"}' $B/device/timezone >/dev/null
[ "$(readlink /etc/localtime)" = "/usr/share/zoneinfo/Asia/Jerusalem" ] || readlink /etc/localtime | grep -q 'Asia/Jerusalem'
[ "$(curl -s -o /dev/null -w '%{http_code}' -b $J -H "X-CSRF-Token: $CSRF" -H 'Content-Type: application/json' \
  -X PUT -d '{"timezone":"../../../etc/shadow"}' $B/device/timezone)" = 400 ]
curl -sf -b $J -H "X-CSRF-Token: $CSRF" -H 'Content-Type: application/json' -X PUT \
  -d '{"hostname":"ember-test"}' $B/device/hostname >/dev/null
[ "$(hostname)" = ember-test ]
grep -q '^127.0.1.1[[:space:]]ember-test$' /etc/hosts
# the new name is accepted at once (ProtectHostname=yes would otherwise keep the old one)
[ "$(curl -s -o /dev/null -w '%{http_code}' -H 'Host: ember-test.local' $B/auth/state)" = 200 ]
OK=""
for _ in $(seq 1 20); do
  if curl -sf --cacert $T/ca.crt --resolve ember-test.local:443:127.0.0.1 \
      https://ember-test.local/api/v1/auth/state >/dev/null; then OK=yes; break; fi
  sleep 1
done
[ "$OK" = yes ]
# other users cannot use the helper socket
if runuser -u emberos -- python3 -c 'import socket; s=socket.socket(socket.AF_UNIX); s.connect("/run/emberos-helper.sock")' 2>/dev/null; then
  echo "emberos user reached the helper socket"; exit 1
fi
# a session from setup works; a missing CSRF token does not
[ "$(curl -s -o /dev/null -w '%{http_code}' -b $J -X POST $B/player/stop)" = 403 ]
