#!/usr/bin/env bash
# EmberOS Phase 1 guided hardware validation (run ON the Raspberry Pi).
#
#   sudo ./hardware-validation.sh [--bench] [--out DIR]
#
# Automatic checks are measured; visual/audio checks ask the operator.
# Every test ends as PASS, FAIL, SKIPPED, BLOCKED or NOT RUN. Nothing that
# was not executed is ever reported as PASS.
set -uo pipefail

OUT="${HOME:-/root}"
RUN_BENCH=0
while [ $# -gt 0 ]; do
  case "$1" in
    --bench) RUN_BENCH=1 ;;
    --out) OUT="$2"; shift ;;
    -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
    *) echo "unknown option $1" >&2; exit 1 ;;
  esac
  shift
done
[ "$(id -u)" = 0 ] || { echo "run with sudo" >&2; exit 1; }
command -v emberctl >/dev/null || { echo "EmberOS is not installed" >&2; exit 1; }

STAMP="$(date +%Y%m%d-%H%M%S)"
REPORT="$OUT/emberos-hw-report-$STAMP.md"
declare -A RESULT NOTE
ORDER=(H-01 H-02 H-03 H-04 H-05 H-06 H-07 H-08 H-09 H-10 H-11 H-12 H-13 H-14 H-15)
declare -A TITLE=(
  [H-01]="Player service active after boot"
  [H-02]="Cold boot to ambient scene (time measured by operator)"
  [H-03]="H.264 1080p30 hardware decoding active"
  [H-04]="Full-screen output, no console text / cursor / login prompt"
  [H-05]="HDMI audio audible (crackle + loop-test beep)"
  [H-06]="Loop boundary: no black flash"
  [H-07]="Loop boundary: no audible gap / click"
  [H-08]="Recovery after player crash (SIGKILL)"
  [H-09]="Recovery after frozen player (SIGSTOP)"
  [H-10]="HDMI unplug / replug recovery"
  [H-11]="Volume and scene persist across service restart"
  [H-12]="No under-voltage / throttling during the session"
  [H-13]="Playback benchmark (emberos-bench, 1080p30)"
  [H-14]="Power interruption recovery"
  [H-15]="72-hour stability"
)
for t in "${ORDER[@]}"; do RESULT[$t]="NOT RUN"; NOTE[$t]=""; done

say()  { printf '\n\033[1;33m== %s\033[0m\n' "$*"; }
set_result() { RESULT[$1]="$2"; NOTE[$1]="${3:-}"; printf '   -> %s: %s %s\n' "$1" "$2" "${3:-}"; }
ask() {  # $1 test id, $2 question
  local r
  while true; do
    read -r -p "   $2 [y=PASS / n=FAIL / s=SKIP / b=BLOCKED] " r
    case "$r" in
      y|Y) set_result "$1" PASS; break ;;
      n|N) read -r -p "   describe the problem: " d; set_result "$1" FAIL "$d"; break ;;
      s|S) set_result "$1" SKIPPED; break ;;
      b|B) read -r -p "   what blocked the test: " d; set_result "$1" BLOCKED "$d"; break ;;
    esac
  done
}
status_field() {  # python expression on the status dict "s"
  emberctl --json status 2>/dev/null | python3 -c "import json,sys; s=json.load(sys.stdin); print($1)" 2>/dev/null
}
wait_playing() {  # $1 timeout seconds
  local i
  for ((i = 0; i < $1; i++)); do
    [ "$(status_field 's["state"]')" = playing ] && return 0
    sleep 1
  done
  return 1
}
mpv_pid() { pgrep -u emberos -x mpv | head -n1; }

say "EmberOS hardware validation - report: $REPORT"
emberos-diag --json --output "$OUT/emberos-diag-$STAMP.json" >/dev/null 2>&1 || true

say "H-01 ${TITLE[H-01]}"
if systemctl is-active --quiet emberos-player.service; then set_result H-01 PASS; else set_result H-01 FAIL "$(systemctl is-active emberos-player.service)"; fi

say "H-02 ${TITLE[H-02]}"
echo "   Before this script: power off, wait 10 s, power on, and time with a stopwatch until the fire appears."
read -r -p "   Seconds measured (empty = not measured): " BOOT_S
if [ -n "$BOOT_S" ]; then
  ask H-02 "Did the scene start automatically, without any interaction (measured ${BOOT_S}s)?"
  NOTE[H-02]="${BOOT_S}s ${NOTE[H-02]}"
fi

emberctl scene synthetic-fireplace >/dev/null 2>&1
wait_playing 20 || true
sleep 3
say "H-03 ${TITLE[H-03]}"
HW="$(status_field 's["player"]["hwdec"]')"
CODEC="$(status_field 's["player"]["video_codec"]')"
if [ "$(status_field 's["state"]')" != playing ]; then
  set_result H-03 BLOCKED "player not playing"
elif [ -n "$HW" ] && [ "$HW" != "no" ] && [ "$HW" != "None" ]; then
  set_result H-03 PASS "hwdec=$HW codec=$CODEC"
else
  set_result H-03 FAIL "software decoding (hwdec=$HW codec=$CODEC)"
fi

say "H-04 ${TITLE[H-04]}"
ask H-04 "Look at the screen: is the fire full-screen with no text, cursor or login prompt visible?"

say "H-05/H-06/H-07 audio and loop boundary (loop-test-1080p30, 10 s loop)"
emberctl volume 70 >/dev/null 2>&1
emberctl mute off >/dev/null 2>&1
emberctl scene loop-test-1080p30 >/dev/null 2>&1
wait_playing 20 || true
echo "   Watch and listen for ~40 seconds (4 loop boundaries). A beep marks each loop start."
ask H-05 "Is audio audible through the TV/monitor (beep every 10 s)?"
ask H-06 "At the loop boundary, is the picture continuous (no black frame/flash, no visible stall)?"
ask H-07 "At the loop boundary, is the audio free of gaps, clicks or doubled beeps?"
emberctl scene synthetic-fireplace >/dev/null 2>&1
wait_playing 20 || true

say "H-08 ${TITLE[H-08]}"
BEFORE="$(status_field 's["health"]["total_restarts"]')"
PID="$(mpv_pid)"
if [ -z "$PID" ]; then set_result H-08 BLOCKED "no mpv process found"; else
  kill -KILL "$PID"
  sleep 3
  if wait_playing 30 && [ "$(status_field 's["health"]["total_restarts"]')" -gt "${BEFORE:-0}" ]; then
    set_result H-08 PASS "restarted, new pid $(mpv_pid)"
  else set_result H-08 FAIL "state=$(status_field 's["state"]')"; fi
fi

say "H-09 ${TITLE[H-09]}"
sleep 5
BEFORE="$(status_field 's["health"]["total_restarts"]')"
PID="$(mpv_pid)"
if [ -z "$PID" ]; then set_result H-09 BLOCKED "no mpv process found"; else
  kill -STOP "$PID"
  echo "   player frozen, waiting for detection (up to 40 s)..."
  ok=0
  for _ in $(seq 40); do
    sleep 1
    [ "$(status_field 's["health"]["total_restarts"]')" -gt "${BEFORE:-0}" ] && { ok=1; break; }
  done
  kill -CONT "$PID" 2>/dev/null || true
  if [ "$ok" = 1 ] && wait_playing 30; then set_result H-09 PASS; else set_result H-09 FAIL; fi
fi

say "H-10 ${TITLE[H-10]}"
read -r -p "   Unplug the HDMI cable now, wait 10 s, plug it back in, wait 15 s, then press Enter (or type s to skip): " r
if [ "$r" = s ]; then set_result H-10 SKIPPED; else
  if wait_playing 30; then ask H-10 "Is the scene playing again on screen, with sound?"
  else set_result H-10 FAIL "state=$(status_field 's["state"]')"; fi
fi

say "H-11 ${TITLE[H-11]}"
emberctl volume 37 >/dev/null && emberctl scene loop-test-1080p30 >/dev/null
sleep 4
systemctl restart emberos-player.service
wait_playing 30 || true
V="$(status_field 's["user"]["volume"]')"; S="$(status_field 's["scene"]["id"]')"
if [ "$V" = 37 ] && [ "$S" = loop-test-1080p30 ]; then set_result H-11 PASS; else set_result H-11 FAIL "volume=$V scene=$S"; fi
emberctl volume 60 >/dev/null; emberctl scene synthetic-fireplace >/dev/null

say "H-12 ${TITLE[H-12]}"
T="$(vcgencmd get_throttled 2>/dev/null)"
case "$T" in
  "") set_result H-12 BLOCKED "vcgencmd unavailable" ;;
  *=0x0) set_result H-12 PASS "$T, temp $(vcgencmd measure_temp 2>/dev/null)" ;;
  *) set_result H-12 FAIL "$T (see docs/troubleshooting for bit meanings), temp $(vcgencmd measure_temp 2>/dev/null)" ;;
esac

say "H-13 ${TITLE[H-13]}"
if [ "$RUN_BENCH" = 1 ]; then
  systemctl stop emberos-player.service
  if emberos-bench --media /opt/emberos/scenes/synthetic-fireplace/video.mp4 --duration 120 \
       --out "$OUT" --power-supply "${EMBEROS_PSU:-NOT RECORDED}" --cooling "${EMBEROS_COOLING:-NOT RECORDED}" \
       --storage "${EMBEROS_STORAGE:-NOT RECORDED}"; then
    set_result H-13 PASS "results in $OUT/bench-*.md (review numbers manually)"
  else set_result H-13 FAIL "benchmark error"; fi
  systemctl start emberos-player.service
else
  set_result H-13 "NOT RUN" "re-run with --bench"
fi

say "H-14 / H-15"
echo "   H-14 (power cut) and H-15 (72 h) are separate procedures: docs/benchmarks/hardware-test-plan.md"

{
  echo "# EmberOS hardware validation report"
  echo
  echo "- Date: $(date -Iseconds)"
  echo "- EmberOS: $(emberctl --version 2>/dev/null)"
  echo "- Model: $(tr -d '\0' </proc/device-tree/model 2>/dev/null)"
  # shellcheck disable=SC1091
  echo "- OS: $(. /etc/os-release && echo "$PRETTY_NAME")  kernel $(uname -r)"
  echo "- Firmware: $(vcgencmd version 2>/dev/null | head -n1)"
  echo "- Diagnostics: emberos-diag-$STAMP.json"
  echo
  echo "| ID | Test | Result | Notes |"
  echo "|---|---|---|---|"
  for t in "${ORDER[@]}"; do echo "| $t | ${TITLE[$t]} | ${RESULT[$t]} | ${NOTE[$t]//|//} |"; done
} > "$REPORT"
say "Report written: $REPORT"
cat "$REPORT"
