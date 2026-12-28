#!/usr/bin/env bash
# EmberOS installer for an existing Raspberry Pi OS Lite (64-bit, Trixie), or
# experimentally for an x86-64 PC with Debian 13 "trixie" and no desktop.
#
# Safe to run repeatedly. Preserves /etc/emberos and /var/lib/emberos.
# Usage: sudo ./scripts/install/install.sh [options]
#   --yes                  do not ask for confirmation
#   --appliance-display    hide boot text/console on the screen (default: ask)
#   --no-appliance-display leave boot text and the tty1 login prompt alone
#   --no-apt               do not install packages (image builds)
#   --no-start             do not start the service now (image builds)
#   --image-build          implies --yes --no-apt --no-start, skips hardware checks
#   --force-os             continue on an untested OS release
set -euo pipefail

PROG=emberos-install
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PREFIX=/opt/emberos
APT_PACKAGES=(mpv ffmpeg python3 python3-aiohttp alsa-utils avahi-daemon v4l-utils openssl iproute2 fonts-dejavu-core)
MIN_FREE_MB=1500

YES=0; APPLIANCE=ask; DO_APT=1; DO_START=1; IMAGE_BUILD=0; FORCE_OS=0

log()  { printf '\033[1;33m[%s]\033[0m %s\n' "$PROG" "$*"; }
warn() { printf '\033[1;31m[%s] WARNING:\033[0m %s\n' "$PROG" "$*" >&2; }
die()  { printf '\033[1;31m[%s] ERROR:\033[0m %s\n' "$PROG" "$*" >&2; exit 1; }

while [ $# -gt 0 ]; do
  case "$1" in
    --yes) YES=1 ;;
    --appliance-display) APPLIANCE=yes ;;
    --no-appliance-display) APPLIANCE=no ;;
    --no-apt) DO_APT=0 ;;
    --no-start) DO_START=0 ;;
    --image-build) IMAGE_BUILD=1; YES=1; DO_APT=0; DO_START=0 ;;
    --force-os) FORCE_OS=1 ;;
    -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
    *) die "unknown option: $1" ;;
  esac
  shift
done

confirm() {
  [ "$YES" = 1 ] && return 0
  local reply
  read -r -p "$1 [y/N] " reply
  [[ "$reply" =~ ^[Yy]$ ]]
}

# ---------------------------------------------------------------- checks
[ "$(id -u)" = 0 ] || die "run as root (sudo $0)"
[ -f "$SRC_DIR/src/emberos/__init__.py" ] || die "EmberOS sources not found in $SRC_DIR"
EMBEROS_VERSION="$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' "$SRC_DIR/src/emberos/__init__.py")"
[[ "$EMBEROS_VERSION" =~ ^[0-9A-Za-z.+-]+$ ]] || die "cannot determine version"

ARCH="$(uname -m)"
case "$ARCH" in
  aarch64) PLATFORM=pi ;;
  x86_64)
    # Experimental: a PC with Debian 13 and no desktop (docs/installation/install-on-debian-pc.md).
    PLATFORM=pc
    warn "x86-64 PC support is EXPERIMENTAL and has not been tested on real hardware yet"
    ;;
  *) die "unsupported architecture $ARCH (EmberOS runs on 64-bit ARM Raspberry Pi OS, or experimentally on x86-64 Debian 13)" ;;
esac

# shellcheck disable=SC1091
. /etc/os-release
if [ "${ID:-}" != debian ] || [ "${VERSION_CODENAME:-}" != trixie ]; then
  if [ "$FORCE_OS" = 1 ]; then
    warn "untested OS '${PRETTY_NAME:-unknown}' (expected Raspberry Pi OS Lite 64-bit or Debian 13 'trixie'); continuing (--force-os)"
  else
    die "unsupported OS '${PRETTY_NAME:-unknown}'. EmberOS requires Raspberry Pi OS Lite 64-bit (Trixie) or, experimentally on a PC, Debian 13 'trixie'. Use --force-os to try anyway."
  fi
fi
if [ "$PLATFORM" = pi ]; then
  [ -f /etc/rpi-issue ] || warn "/etc/rpi-issue missing: this does not look like Raspberry Pi OS"
fi

# The player draws directly on the screen (DRM/KMS); a running desktop owns the screen.
if [ "$IMAGE_BUILD" = 0 ] && { [ "$(systemctl get-default 2>/dev/null)" = graphical.target ] \
    || systemctl is-enabled display-manager.service >/dev/null 2>&1; }; then
  warn "a graphical desktop starts on this system. EmberOS needs the screen for itself and will not"
  warn "show anything while the desktop runs. To boot to the console instead (undo: graphical.target):"
  warn "  sudo systemctl set-default multi-user.target && sudo reboot"
fi

if [ "$IMAGE_BUILD" = 0 ] && [ "$PLATFORM" = pi ]; then
  MODEL="$(tr -d '\0' </proc/device-tree/model 2>/dev/null || echo unknown)"
  case "$MODEL" in
    *"Raspberry Pi 4"*) log "hardware: $MODEL" ;;
    *) warn "hardware '$MODEL' is not yet validated (only Raspberry Pi 4 is a validation target)" ;;
  esac
fi

python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' \
  || die "python3 >= 3.11 required"

FREE_MB="$(df -Pm / | awk 'NR==2 {print $4}')"
[ "${FREE_MB:-0}" -ge "$MIN_FREE_MB" ] || die "need at least ${MIN_FREE_MB} MB free on / (have ${FREE_MB} MB)"

if [ "$APPLIANCE" = ask ]; then
  if [ "$YES" = 1 ]; then APPLIANCE=yes
  elif confirm "Enable appliance display mode (hide boot messages, cursor and the tty1 login prompt)?"; then APPLIANCE=yes
  else APPLIANCE=no; fi
fi

cat <<SUMMARY
EmberOS $EMBEROS_VERSION will:
  * install packages: ${APT_PACKAGES[*]} $([ "$DO_APT" = 1 ] || echo '(skipped)')
  * create system users 'emberos' (player) and 'emberos-web' (management page), no login, no password
  * install the application to $PREFIX/releases/$EMBEROS_VERSION
  * install built-in scenes to $PREFIX/scenes
  * install and enable emberos-player.service, emberos-web.service and the
    emberos-helper socket (root helper with a fixed list of actions: restart,
    shut down, device name, time zone, Wi-Fi)
    (management page on port 80 of the local network; first-time setup needs
    the code shown on the TV, there is no default password)
  * keep existing /etc/emberos and /var/lib/emberos
  * platform: $PLATFORM$([ "$PLATFORM" = pc ] && echo ' (experimental)')
  * appliance display mode: $APPLIANCE (backups of changed boot files go to /var/lib/emberos/backups)
SUMMARY
confirm "Continue?" || die "aborted by user"

# ---------------------------------------------------------------- packages
if [ "$DO_APT" = 1 ]; then
  log "installing packages"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -q
  apt-get install -y -q --no-install-recommends "${APT_PACKAGES[@]}"
fi
command -v mpv >/dev/null || die "mpv is not installed"

# ---------------------------------------------------------------- user
getent group emberos >/dev/null || groupadd --system emberos
if ! id emberos >/dev/null 2>&1; then
  useradd --system --gid emberos --home-dir /var/lib/emberos --no-create-home \
    --shell /usr/sbin/nologin --comment "EmberOS player" emberos
fi
for g in video render audio; do
  getent group "$g" >/dev/null && usermod -aG "$g" emberos
done
passwd -l emberos >/dev/null 2>&1 || true
getent group emberos-web >/dev/null || groupadd --system emberos-web
if ! id emberos-web >/dev/null 2>&1; then
  useradd --system --gid emberos-web --groups emberos --home-dir /var/lib/emberos-web --no-create-home \
    --shell /usr/sbin/nologin --comment "EmberOS web management" emberos-web
fi
usermod -aG emberos emberos-web
passwd -l emberos-web >/dev/null 2>&1 || true

# ---------------------------------------------------------------- files
install -d -m 0755 "$PREFIX" "$PREFIX/releases" "$PREFIX/scenes" /etc/emberos
install -d -m 0750 -o emberos -g emberos /var/lib/emberos
# The user scene library is shared: the player reads it, the web service adds
# and removes scenes. setgid keeps new files in group emberos.
install -d -m 2770 -o emberos -g emberos /var/lib/emberos/scenes
chmod 2770 /var/lib/emberos/scenes
find /var/lib/emberos/scenes -mindepth 1 -type d -exec chmod g+rwxs {} + 2>/dev/null || true
find /var/lib/emberos/scenes -mindepth 1 -type f -exec chmod g+rw {} + 2>/dev/null || true
chgrp -R emberos /var/lib/emberos/scenes
install -d -m 0700 /var/lib/emberos/backups

REL="$PREFIX/releases/$EMBEROS_VERSION"
STAGE="$(mktemp -d "$PREFIX/releases/.stage-XXXXXX")"
trap 'rm -rf "$STAGE"' EXIT
install -d -m 0755 "$STAGE/lib" "$STAGE/share"
cp -r "$SRC_DIR/src/emberos" "$STAGE/lib/"
find "$STAGE/lib" -name '__pycache__' -prune -exec rm -rf {} +
cp "$SRC_DIR"/os/systemd/emberos-*.service "$SRC_DIR"/os/systemd/emberos-*.socket "$STAGE/share/"
cp "$SRC_DIR/os/avahi/emberos-web.service" "$STAGE/share/avahi-emberos-web.service"
cp "$SRC_DIR/os/provisioning/emberos.toml.example" "$STAGE/share/"
cp "$SRC_DIR/os/filesystem/journald-emberos.conf" "$STAGE/share/"
for f in LICENSE THIRD_PARTY_NOTICES.md; do
  [ -f "$SRC_DIR/$f" ] && cp "$SRC_DIR/$f" "$STAGE/share/"
done
echo "$EMBEROS_VERSION" > "$STAGE/VERSION"
python3 -m compileall -q "$STAGE/lib"
chown -R root:root "$STAGE"
chmod -R u=rwX,go=rX "$STAGE"
rm -rf "$REL.old"
[ -d "$REL" ] && mv "$REL" "$REL.old"
mv "$STAGE" "$REL"
trap - EXIT
rm -rf "$REL.old"
ln -sfn "releases/$EMBEROS_VERSION" "$PREFIX/current.new"
mv -T "$PREFIX/current.new" "$PREFIX/current"
log "application installed: $REL"

for tool in emberctl:cli emberos-diag:diagnostics emberos-bench:bench emberos-import:tools.import_scene emberos-webctl:web.webctl; do
  name="${tool%%:*}"; mod="${tool##*:}"
  cat > "/usr/local/bin/$name" <<WRAP
#!/bin/sh
# Installed by EmberOS
PYTHONPATH=$PREFIX/current/lib exec python3 -m emberos.$mod "\$@"
WRAP
  chmod 0755 "/usr/local/bin/$name"
done

if [ ! -f /etc/emberos/emberos.toml ]; then
  install -m 0644 "$SRC_DIR/os/provisioning/emberos.toml.example" /etc/emberos/emberos.toml
  log "created /etc/emberos/emberos.toml"
else
  log "keeping existing /etc/emberos/emberos.toml"
fi

# ---------------------------------------------------------------- scenes
install_scene_dir() {  # $1 = source scene dir
  local id; id="$(basename "$1")"
  local tmp="$PREFIX/scenes/.$id.new"
  rm -rf "$tmp"
  cp -r "$1" "$tmp"
  chown -R root:root "$tmp"; chmod -R u=rwX,go=rX "$tmp"
  rm -rf "$PREFIX/scenes/$id"
  mv "$tmp" "$PREFIX/scenes/$id"
}
if [ -d "$SRC_DIR/media/prebuilt-scenes" ]; then
  for d in "$SRC_DIR"/media/prebuilt-scenes/*/; do
    [ -f "$d/scene.json" ] && install_scene_dir "${d%/}"
  done
  log "installed prebuilt scenes"
fi
MISSING=0
for id in emberos-fallback synthetic-fireplace loop-test-1080p30; do
  [ -f "$PREFIX/scenes/$id/scene.json" ] || MISSING=1
done
if [ "$MISSING" = 1 ]; then
  command -v ffmpeg >/dev/null || die "ffmpeg is required to generate the built-in scenes"
  log "generating built-in synthetic scenes (this can take several minutes on a Raspberry Pi)"
  PYTHONPATH="$PREFIX/current/lib" python3 -m emberos.tools.gen_scenes --out "$PREFIX/scenes"
  chown -R root:root "$PREFIX/scenes"; chmod -R u=rwX,go=rX "$PREFIX/scenes"
fi

# ---------------------------------------------------------------- appliance display
if [ "$APPLIANCE" = yes ]; then
  CMDLINE=/boot/firmware/cmdline.txt
  CONFIG=/boot/firmware/config.txt
  # Back up the pristine boot files only the first time appliance mode is
  # enabled, so uninstall always restores the original files.
  if [ -f /etc/emberos/appliance-display ]; then
    BACKUP="$(cat /etc/emberos/appliance-display)"
  else
    BACKUP="/var/lib/emberos/backups/original-boot-$(date +%Y%m%d-%H%M%S)"
    install -d -m 0700 "$BACKUP"
    [ -f "$CMDLINE" ] && cp -p "$CMDLINE" "$BACKUP/cmdline.txt"
    [ -f "$CONFIG" ] && cp -p "$CONFIG" "$BACKUP/config.txt"
    echo "$BACKUP" > /etc/emberos/appliance-display
  fi
  if [ -f "$CMDLINE" ]; then
    line="$(head -n1 "$CMDLINE")"
    for tok in quiet loglevel=3 logo.nologo vt.global_cursor_default=0 consoleblank=0; do
      case " $line " in *" $tok "*) ;; *) line="$line $tok" ;; esac
    done
    printf '%s\n' "$line" > "$CMDLINE.new" && mv "$CMDLINE.new" "$CMDLINE"
  fi
  if [ -f "$CONFIG" ]; then
    if ! grep -q '^disable_splash=1' "$CONFIG"; then
      printf '\n[all]\n# EmberOS appliance display\ndisable_splash=1\n' >> "$CONFIG"
    fi
  fi
  systemctl mask getty@tty1.service >/dev/null 2>&1 || true
  install -d -m 0755 /etc/systemd/journald.conf.d
  install -m 0644 "$SRC_DIR/os/filesystem/journald-emberos.conf" /etc/systemd/journald.conf.d/50-emberos.conf
  log "appliance display mode enabled (backup: $BACKUP). Console: Ctrl+Alt+F2 with a keyboard."
fi

# ---------------------------------------------------------------- service
install -m 0644 "$SRC_DIR/os/systemd/emberos-player.service" /etc/systemd/system/emberos-player.service
install -m 0644 "$SRC_DIR/os/systemd/emberos-web.service" /etc/systemd/system/emberos-web.service
install -m 0644 "$SRC_DIR/os/systemd/emberos-helper.socket" /etc/systemd/system/emberos-helper.socket
install -m 0644 "$SRC_DIR/os/systemd/emberos-helper.service" /etc/systemd/system/emberos-helper.service
if [ -d /etc/avahi/services ]; then
  install -m 0644 "$SRC_DIR/os/avahi/emberos-web.service" /etc/avahi/services/emberos-web.service
fi
if [ -d /etc/NetworkManager ]; then
  install -d -m 0755 /etc/NetworkManager/conf.d
  install -m 0644 "$SRC_DIR/os/networkmanager/emberos-wifi.conf" /etc/NetworkManager/conf.d/50-emberos-wifi.conf
  # takes effect on the next Wi-Fi connection; switch it off now without dropping this session
  if [ "$IMAGE_BUILD" = 0 ] && command -v iw >/dev/null; then
    for dev in /sys/class/net/*/wireless; do
      [ -e "$dev" ] || continue
      iw dev "$(basename "$(dirname "$dev")")" set power_save off 2>/dev/null || true
    done
  fi
fi
if [ "$IMAGE_BUILD" = 0 ]; then systemctl daemon-reload; fi
systemctl enable emberos-player.service emberos-web.service emberos-helper.socket >/dev/null 2>&1
if [ "$DO_START" = 1 ]; then
  systemctl restart emberos-player.service
  sleep 4
  systemctl restart emberos-helper.socket
  systemctl stop emberos-helper.service 2>/dev/null || true   # picks up new code on next use
  systemctl restart emberos-web.service
  sleep 2
  systemctl --no-pager --lines=0 status emberos-player.service emberos-web.service || true
  /usr/local/bin/emberctl status || warn "player not answering yet; see: journalctl -u emberos-player -e"
  python3 -c 'import aiohttp' 2>/dev/null || warn "python3-aiohttp is missing; the management page cannot start"
  log "management page: http://$(hostname).local  (first visit: enter the code shown on the TV)"
fi

log "EmberOS $EMBEROS_VERSION installed."
[ "$APPLIANCE" = yes ] && log "reboot recommended to apply appliance display settings: sudo reboot"
exit 0
