# Install EmberOS on a PC with Debian 13 (experimental)

> **Experimental.** EmberOS is developed and tested on the Raspberry Pi 4. The PC path uses
> the same software, but it has **not been tested on real PC hardware yet**. If you try it,
> please share the result with the *Hardware report* issue template, including the output of
> `sudo emberos-diag`.

## How it works on a PC

EmberOS draws the video directly on the screen (DRM/KMS), like a TV appliance. That only
works when no desktop (GNOME, KDE, ...) owns the screen, so the PC must start to a text
console. The best fit is a spare PC or mini PC that is dedicated to the screen.

## You need

- A 64-bit x86 PC (x86-64) with HDMI or DisplayPort. Intel or AMD graphics with VA-API are
  the most likely to decode video in hardware; others fall back to the CPU.
- Debian 13 "trixie": <https://www.debian.org/download> (the small "netinst" image) and a USB
  stick to install it from (for example with Raspberry Pi Imager, balenaEtcher or `dd`).
- A network connection during installation.

## 1. Install Debian 13 without a desktop

1. Boot the PC from the Debian installer and follow it.
2. At **Software selection**, untick *Debian desktop environment* and every desktop
   (GNOME, KDE, ...), and tick **SSH server** and *standard system utilities*.
3. Finish the installation and reboot. You get a text login on the screen.

Already have Debian 13 with a desktop? Switch it to start in text mode (undo with
`graphical.target` in place of `multi-user.target`):

```sh
sudo systemctl set-default multi-user.target
sudo reboot
```

## 2. Install EmberOS

Log in on the PC (or with `ssh <user>@<pc-name>.local`) and run:

```sh
sudo apt-get update && sudo apt-get install -y git
git clone https://github.com/taltol15/emberos.git
cd emberos
sudo ./scripts/install/install.sh
sudo reboot
```

The installer says that the PC platform is experimental and asks for confirmation. It
installs mpv, FFmpeg, Python and the other packages, creates two locked system users, and
starts the player and the web page. *Appliance display mode* (it asks) hides the text login on
the screen; on a PC it does not change any boot files. With a keyboard, **Ctrl+Alt+F2** still
gives a login.

## 3. Use it

After the reboot the screen shows a scene and a caption with an address and a 6-digit code.
Open `http://<pc-name>.local` on a phone in the same network, enter the code and choose a
password. Everything else works as on the Pi: see [web-management.md](web-management.md).

Check the player and hardware decoding:

```sh
emberctl status          # "hwdec" shows vaapi when the GPU decodes the video
sudo emberos-diag        # full report, useful for a hardware report issue
```

## Differences from the Raspberry Pi

- Hardware decoding uses VA-API where available (the default `hwdec` list ends with
  `auto-safe`, which tries it); Pi-specific measurements (temperature and throttling with
  `vcgencmd`) are missing from the diagnostics.
- TV on/standby over HDMI-CEC usually does not work: most PC graphics cards have no CEC.
- The setup Wi-Fi network needs a Wi-Fi adapter that NetworkManager can use as an access
  point. A PC on Ethernet does not need it.
- Debian 13 only. Other distributions (Ubuntu, Fedora, ...) are not supported by the
  installer (`--force-os` tries anyway, at your own risk).

## Update and uninstall

```sh
cd ~/emberos && git pull && sudo ./scripts/install/install.sh    # update, keeps settings
sudo ./scripts/uninstall/uninstall.sh                             # remove, keeps settings
sudo ./scripts/uninstall/uninstall.sh --purge                     # remove everything
```
