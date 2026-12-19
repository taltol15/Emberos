# Install EmberOS on Raspberry Pi OS Lite

This is the recommended way to install EmberOS. It keeps SSH access for updates and
diagnostics. (A PC instead? See [install-on-debian-pc.md](install-on-debian-pc.md).)

## You need
- Raspberry Pi 4 Model B (2 GB+; validation target: 4 GB)
- Official (or equivalent) 5.1 V / 3 A USB-C power supply
- microSD card ≥ 16 GB (A1/A2 class recommended)
- HDMI display connected to the HDMI port **next to the USB-C power port** (HDMI0 / `HDMI-A-1`)
- A computer with [Raspberry Pi Imager](https://www.raspberrypi.com/software/)
- Network (Ethernet recommended for the first test)

## 1. Flash Raspberry Pi OS Lite 64-bit
1. Raspberry Pi Imager → *Device*: Raspberry Pi 4 → *OS*: Raspberry Pi OS (other) →
   **Raspberry Pi OS Lite (64-bit)** (Debian Trixie based).
2. *Customisation*: hostname `emberos`, create your user with a strong password,
   Wi-Fi (if needed), locale/timezone, **enable SSH** (password or public key).
3. Write, insert the card, connect HDMI + network, power on. Wait ~2 minutes.

## 2. Copy EmberOS to the Pi
Clone the repository on the Pi:
```sh
ssh <user>@emberos.local
sudo apt-get update && sudo apt-get install -y git
git clone https://github.com/taltol15/emberos.git && cd emberos
```
Or, without git on the Pi, build a tarball on your computer and copy it:
```sh
# on your computer, in the repository
scripts/release/build-tarball.sh            # -> dist/emberos-<ver>.tar.gz (+ .sha256)
scp dist/emberos-*.tar.gz* <user>@emberos.local:
# on the Pi
sha256sum -c emberos-*.tar.gz.sha256 && tar xzf emberos-*.tar.gz && cd emberos-*/
```

## 3. Install
```sh
sudo ./scripts/install/install.sh
```
The installer checks architecture, OS release and free space, shows a summary
and asks for confirmation. It installs mpv, FFmpeg, Python, aiohttp, avahi, openssl and a
few tools, creates the locked `emberos` and `emberos-web` system users, installs to
`/opt/emberos`, generates the built-in scenes (several minutes on a Pi 4), and installs and
starts the player, the web page and the root helper socket.

*Appliance display mode* (asked during install): adds `quiet loglevel=3
logo.nologo vt.global_cursor_default=0 consoleblank=0` to
`/boot/firmware/cmdline.txt`, `disable_splash=1` to `config.txt`, masks the
tty1 login prompt and caps journald. Originals are backed up to
`/var/lib/emberos/backups/original-boot-*` and restored by the uninstaller.
With a keyboard, **Ctrl+Alt+F2** still gives a local login on tty2.

Reboot once afterwards: `sudo reboot`.

## 4. Use
```sh
emberctl status                  # state, scene, decoder, drops, warnings
emberctl scenes                  # installed scenes
emberctl scene loop-test-1080p30
emberctl volume 50 ; emberctl mute toggle
emberctl pause ; emberctl play ; emberctl stop
emberctl fit fill                # fit | fill | stretch
sudo emberos-diag > diag.txt     # diagnostic report
journalctl -u emberos-player -e  # logs
```
The same controls, plus uploads and a schedule, are available from a phone:
see [web-management.md](web-management.md).

Non-root users need to be in group `emberos` for `emberctl`
(`sudo usermod -aG emberos $USER`, then log in again), or use `sudo`.

After the reboot, open `http://emberos.local` on your phone and enter the code shown on
the TV to set the page password.

## 5. Add your own video by hand (the web page is easier)
```sh
sudo mkdir -p /var/lib/emberos/scenes/my-fire
sudo cp fire.mp4 /var/lib/emberos/scenes/my-fire/video.mp4
sudo tee /var/lib/emberos/scenes/my-fire/scene.json >/dev/null <<'JSON'
{"format":"emberos.scene","format_version":1,"id":"my-fire","name":"My fire",
 "category":"fireplace","media":{"video":{"path":"video.mp4"}},
 "license":{"spdx":"LicenseRef-private","creator":"me"}}
JSON
sudo chown -R emberos:emberos /var/lib/emberos/scenes/my-fire
emberctl scene my-fire
```
To make it the default at boot, set `default = "my-fire"` under `[scenes]` in
`/etc/emberos/emberos.toml` and `sudo systemctl restart emberos-player`.

## 6. Configuration
`/etc/emberos/emberos.toml` (commented example installed on first run).
Invalid values are reported by `emberctl status` (warning `config_errors`) and
`emberos-diag`, and replaced by defaults.

## 7. Update / uninstall
- Update: `cd ~/emberos && git pull && sudo ./scripts/install/install.sh` (config, password
  and scenes are kept).
  Previous releases stay in `/opt/emberos/releases/` until the next install of the same version.
- Uninstall: `sudo ./scripts/uninstall/uninstall.sh` (keeps settings) or `--purge`.

## 8. Recovery
- Nothing on screen: `ssh` in → `emberctl status`, `journalctl -u emberos-player -b`.
- Remove the SD card and edit `cmdline.txt`/`config.txt` on the boot partition from any computer
  to undo display settings (originals are in `/var/lib/emberos/backups/` on the root partition).
- Disable autostart: `sudo systemctl disable --now emberos-player`.
