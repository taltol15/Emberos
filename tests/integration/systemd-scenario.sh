#!/bin/bash
# Inner part of systemd-container-test.sh; runs inside the container as root.
set -euo pipefail
mkdir -p /shim /boot/firmware
# shellcheck disable=SC2016
printf '#!/bin/sh\nif [ "$1" = -m ]; then echo aarch64; else exec /usr/bin/uname "$@"; fi\n' > /shim/uname
chmod +x /shim/uname
cp -r /src /root/src && rm -rf /root/src/media/prebuilt-scenes
PATH=/shim:$PATH /root/src/scripts/install/install.sh --image-build --no-appliance-display >/root/install.log 2>&1
systemctl daemon-reload
systemctl start emberos-web
for _ in $(seq 1 30); do [ -f /run/emberos-web/pairing-code ] && break; sleep 1; done
[ "$(stat -c '%a %U' /run/emberos-web/pairing-code)" = "600 emberos-web" ]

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
curl -sf -b $J -H "X-CSRF-Token: $CSRF" -X DELETE $B/scenes/sandbox-fire >/dev/null
[ ! -e $D ]
# a session from setup works; a missing CSRF token does not
[ "$(curl -s -o /dev/null -w '%{http_code}' -b $J -X POST $B/player/stop)" = 403 ]
