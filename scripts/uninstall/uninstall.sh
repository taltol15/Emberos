#!/usr/bin/env bash
# Remove EmberOS from a Raspberry Pi OS installation.
# Usage: sudo ./uninstall.sh [--yes] [--purge]
#   default : removes the application, service and built-in scenes; keeps
#             /etc/emberos and /var/lib/emberos (settings, user scenes, backups)
#   --purge : also deletes /etc/emberos, /var/lib/emberos and the emberos user
set -euo pipefail
PROG=emberos-uninstall
YES=0; PURGE=0
log() { printf '[%s] %s\n' "$PROG" "$*"; }
die() { printf '[%s] ERROR: %s\n' "$PROG" "$*" >&2; exit 1; }
while [ $# -gt 0 ]; do
  case "$1" in
    --yes) YES=1 ;;
    --purge) PURGE=1 ;;
    -h|--help) sed -n '2,7p' "$0"; exit 0 ;;
    *) die "unknown option: $1" ;;
  esac
  shift
done
[ "$(id -u)" = 0 ] || die "run as root"
if [ "$YES" = 0 ]; then
  msg="Remove EmberOS"; [ "$PURGE" = 1 ] && msg="$msg AND delete all EmberOS settings, user scenes and backups"
  read -r -p "$msg? [y/N] " r; [[ "$r" =~ ^[Yy]$ ]] || die "aborted"
fi

systemctl disable --now emberos-web.service emberos-player.service emberos-helper.socket >/dev/null 2>&1 || true
systemctl stop emberos-helper.service >/dev/null 2>&1 || true
rm -f /etc/systemd/system/emberos-player.service /etc/systemd/system/emberos-web.service \
  /etc/systemd/system/emberos-helper.socket /etc/systemd/system/emberos-helper.service
rm -f /etc/avahi/services/emberos-web.service /etc/NetworkManager/conf.d/50-emberos-wifi.conf
systemctl daemon-reload 2>/dev/null || true

if [ -f /etc/emberos/appliance-display ]; then
  BACKUP="$(cat /etc/emberos/appliance-display)"
  case "$BACKUP" in /var/lib/emberos/backups/*) ;; *) die "unexpected backup path in marker" ;; esac
  for f in cmdline.txt config.txt; do
    if [ -f "$BACKUP/$f" ]; then cp -p "$BACKUP/$f" "/boot/firmware/$f"; log "restored /boot/firmware/$f"; fi
  done
  systemctl unmask getty@tty1.service >/dev/null 2>&1 || true
  rm -f /etc/systemd/journald.conf.d/50-emberos.conf /etc/emberos/appliance-display
fi

rm -f /usr/local/bin/emberctl /usr/local/bin/emberos-diag /usr/local/bin/emberos-bench /usr/local/bin/emberos-import /usr/local/bin/emberos-webctl
rm -rf /opt/emberos
log "application removed"

if [ "$PURGE" = 1 ]; then
  rm -rf /etc/emberos /var/lib/emberos /var/lib/emberos-web
  id emberos-web >/dev/null 2>&1 && userdel emberos-web
  getent group emberos-web >/dev/null && groupdel emberos-web
  id emberos >/dev/null 2>&1 && userdel emberos
  getent group emberos >/dev/null && groupdel emberos
  log "settings, data and user removed"
else
  log "kept /etc/emberos and /var/lib/emberos (use --purge to delete)"
fi
log "packages (mpv, ffmpeg, ...) were left installed; remove them with apt if no longer needed"
