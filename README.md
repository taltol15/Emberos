# EmberOS

**Turn any screen into an atmosphere.**

EmberOS turns a Raspberry Pi 4 and a TV into a fireplace (or rain, or any looping scene).
It boots straight into full-screen video with sound, and it can be controlled from any phone
on your home network. No cloud, no account, no ads, no telemetry.

[עברית](README.he.md)

> **Status: early preview (0.3, pre-alpha).** Tested by the author on one Raspberry Pi 4
> Model B: playback (1080p30 H.264, hardware decoding) and the web page work. Newer features
> (device settings, Wi-Fi setup, HTTPS, scene files, backup, clock) pass automated tests and the
> author's own use, but have not been through the full hardware test list
> ([ROADMAP.md](ROADMAP.md)). There is no ready-made SD card image yet: you install EmberOS
> on top of Raspberry Pi OS (about 15 minutes). Expect rough edges and please report them.

## Features

- **Native playback**: mpv straight on the display (DRM/KMS), no browser and no desktop.
  Hardware H.264 decoding on the Pi 4, seamless loops, crossfaded loop seams.
- **Watchdog**: checks that video really advances, recovers from crashes, frozen playback and
  HDMI hot-plug, and falls back to a safe scene.
- **Web page for your phone** (English and Hebrew): scenes, play/pause, volume, picture fit,
  TV on/standby over HDMI-CEC (if the TV supports it), weekly schedule.
- **Your own videos**: upload a clip from the phone; the device converts it into a seamless loop.
- **Device settings**: name, time zone, Wi-Fi, restart and shutdown from the page.
- **Clock, weather and a personal message on the screen** (optional): always, or for a few
  seconds every few minutes; English or Hebrew; fade and move effects that also protect
  OLED and plasma screens from burn-in. Weather comes from Home Assistant.
- **First start without a network**: a temporary setup Wi-Fi network, with its password shown
  on the TV.
- **Home Assistant** (optional): the device appears in Home Assistant by itself (MQTT), for
  automations and control from outside the home through Home Assistant.
- **Home Front Command alerts** (Israel, optional, assistance only): early warning, alert
  and "event ended" on the TV, through Home Assistant.
- **HTTPS** with a certificate unique to each device.
- **Share scenes** as `.emberscene` files; settings backup and restore; storage view.
- **Private by design**: works only on the local network, no default password (first setup
  uses a code shown on the TV), SSH off unless you enable it, no outside connections.

## What you need

| | Raspberry Pi (recommended) | Regular PC (experimental) |
|---|---|---|
| Hardware | Raspberry Pi 4 Model B, 2 GB or more | 64-bit (x86-64) PC or mini PC that can be dedicated to the screen |
| Operating system | Raspberry Pi OS **Lite** 64-bit (Trixie) | Debian 13 "trixie", **without a desktop** |
| Also | 5.1 V / 3 A USB-C power supply, microSD card 16 GB+ (A1/A2), micro-HDMI to HDMI cable | HDMI or DisplayPort screen |
| Tested | Yes, on one board | **Not tested on real hardware yet** |

## Downloads

- **Raspberry Pi Imager** (writes the operating system to the SD card):
  <https://www.raspberrypi.com/software/>
- **Raspberry Pi OS Lite 64-bit**, if you prefer to download it yourself:
  <https://www.raspberrypi.com/software/operating-systems/>
- **Debian 13** for a PC (choose the small "netinst" installer):
  <https://www.debian.org/download>
- **EmberOS** itself: this repository, or the installer tarball from
  [Releases](https://github.com/taltol15/emberos/releases) (latest: 0.3.0, preview).
  A ready-made SD card image is planned but not available yet.

## Install on a Raspberry Pi 4

1. In **Raspberry Pi Imager** choose *Raspberry Pi 4*, then *Raspberry Pi OS (other)* >
   **Raspberry Pi OS Lite (64-bit)**. In the settings, set a host name (for example `emberos`),
   your user name and a strong password, your Wi-Fi if needed, and **enable SSH**.
2. Put the card in the Pi, connect the TV to the micro-HDMI port **next to the USB-C power
   port**, connect power and wait about two minutes.
3. From a computer, connect with `ssh <your-user>@emberos.local` and run:

   ```sh
   sudo apt-get update && sudo apt-get install -y git
   git clone https://github.com/taltol15/emberos.git
   cd emberos
   sudo ./scripts/install/install.sh
   sudo reboot
   ```
4. After the reboot the TV shows a scene and a small caption with an address and a 6-digit
   code. Open `http://emberos.local` on your phone (same Wi-Fi), enter the code and choose a
   password.

Full guide: [docs/installation/install-on-raspberry-pi-os.md](docs/installation/install-on-raspberry-pi-os.md)

## Install on a regular PC (experimental)

EmberOS draws directly on the screen, so the PC must start **without a desktop**. Use a
spare PC or mini PC: install Debian 13 and, in the "Software selection" step, untick the
desktop environment and tick "SSH server". Then:

```sh
sudo apt-get update && sudo apt-get install -y git
git clone https://github.com/taltol15/emberos.git
cd emberos
sudo ./scripts/install/install.sh
sudo reboot
```

Full guide, including how to switch an existing Debian desktop to console mode:
[docs/installation/install-on-debian-pc.md](docs/installation/install-on-debian-pc.md)

## Update

```sh
cd ~/emberos
git pull
sudo ./scripts/install/install.sh
```

Your settings, password and scenes are kept.

## Videos

EmberOS ships only synthetic test scenes, because we do not redistribute videos without the
rights to do so. Add your own from the web page (*Add video*); the device converts them into
a seamless loop. Use videos you filmed yourself or whose license allows it. Stock sites
have their own licenses, so read them before you use a clip.

## Documentation

| Topic | Document |
|---|---|
| Web page (setup, HTTPS, Wi-Fi setup, backup) | [docs/installation/web-management.md](docs/installation/web-management.md) |
| Home Assistant | [docs/installation/home-assistant.md](docs/installation/home-assistant.md) |
| Install on Raspberry Pi OS | [docs/installation/install-on-raspberry-pi-os.md](docs/installation/install-on-raspberry-pi-os.md) |
| Install on a PC (experimental) | [docs/installation/install-on-debian-pc.md](docs/installation/install-on-debian-pc.md) |
| Architecture | [docs/architecture/architecture.md](docs/architecture/architecture.md) |
| Decisions (ADRs) | [docs/adr/](docs/adr/) |
| Threat model | [docs/security/threat-model.md](docs/security/threat-model.md) |
| Scene format | [docs/architecture/scene-format.md](docs/architecture/scene-format.md) |
| Web API | [docs/architecture/web-api.md](docs/architecture/web-api.md) |
| Hardware test plan and results | [docs/benchmarks/](docs/benchmarks/) |
| Development | [docs/development/getting-started.md](docs/development/getting-started.md) |
| Roadmap | [ROADMAP.md](ROADMAP.md) |
| Changes | [CHANGELOG.md](CHANGELOG.md) |

## Supported hardware

| Hardware | Status |
|---|---|
| Raspberry Pi 4 Model B | Tested on one board (rev 1.5): 1080p30 H.264 with hardware decoding |
| Raspberry Pi 5, Pi 3, others | Not tested |
| x86-64 PC with Debian 13 | Experimental, not tested on hardware |

4K H.264 is not supported on the Pi 4 (its hardware decoder stops at 1080p). Reports from
other hardware are welcome; use the *Hardware report* issue template.

## Contributing and security

Bug reports, hardware reports and pull requests are welcome: see
[CONTRIBUTING.md](CONTRIBUTING.md). Please report security problems privately as described in
[SECURITY.md](SECURITY.md), not in a public issue.

## License

EmberOS code is MIT licensed (see [LICENSE](LICENSE)). It runs on Raspberry Pi OS / Debian
and uses mpv, FFmpeg, aiohttp and other components under their own licenses (see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)).

EmberOS is an independent project and is not affiliated with or endorsed by Raspberry Pi Ltd,
Debian or any other company. "Raspberry Pi" is a trademark of Raspberry Pi Ltd.
