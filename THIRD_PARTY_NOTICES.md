# Third-party notices

The EmberOS source code in this repository is MIT licensed. EmberOS
**images** and installations additionally contain or depend on third-party
software that is distributed under its own license. This file lists the
components EmberOS adds directly; the complete per-package inventory of an
image is generated at build time (`*.packages.txt`, and an SBOM from Phase 4).

| Component | Role | License (upstream) | Source |
|---|---|---|---|
| Raspberry Pi OS Lite (Debian 13 "trixie") | Base operating system | Mixed: GPL-2.0, LGPL, BSD, MIT and others; some firmware binaries under Raspberry Pi/Broadcom redistributable licenses | https://www.raspberrypi.com/software/ , https://archive.raspberrypi.com/debian/ |
| Linux kernel (Raspberry Pi) | Kernel | GPL-2.0 | https://github.com/raspberrypi/linux |
| pi-gen | Image build tool (not shipped in the image) | BSD-3-Clause | https://github.com/RPi-Distro/pi-gen |
| mpv | Media player | GPL-2.0-or-later (Debian build) | https://mpv.io , Debian source package `mpv` |
| FFmpeg (libav*) | Decoding, scene generation | LGPL-2.1-or-later / GPL-2.0-or-later depending on build configuration (Debian build enables GPL parts) | https://ffmpeg.org , Debian source package `ffmpeg` |
| ALSA utilities | Audio | GPL-2.0 | Debian source package `alsa-utils` |
| Avahi | mDNS discovery | LGPL-2.1 | Debian source package `avahi` |
| Python 3 | Runtime | PSF-2.0 | Debian source package `python3.13` |

## Corresponding source

GPL/LGPL components in EmberOS images are unmodified Debian / Raspberry Pi OS
binary packages. Their corresponding source is available from the
Debian and Raspberry Pi archives under the same package name and version
(`apt-get source <package>=<version>`; versions are listed in the image's
`*.packages.txt`). Before the first public image release, the project will
additionally publish a written source offer or mirror the exact source
packages with the release (tracked in `docs/compliance/open-source-compliance.md`).

## Media

All media bundled today is generated procedurally by EmberOS and released
under CC0-1.0. See `media/manifests/media-licenses.json`.
