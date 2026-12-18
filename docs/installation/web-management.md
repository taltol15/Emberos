# Web management page

EmberOS includes a management page for phones and computers on the same home network.
It is available in English and Hebrew.

## First setup
1. Install or update EmberOS (`sudo ./scripts/install/install.sh`).
2. While no password is set, the TV shows a small caption in the bottom corner with the
   address and a 6-digit code, for example `EmberOS setup: open http://emberos.local - code 123 456`.
3. Open that address on a phone or computer on the same network, enter the code and choose
   an admin password (at least 8 characters). There is no default password.

If `<hostname>.local` does not open (some Android versions and Windows setups do not resolve
`.local` names), use the IP address shown on the TV.

Without access to the TV: `sudo emberos-webctl pairing-code` prints the code over SSH.

## Forgotten password
On the device: `sudo emberos-webctl reset-password`. It removes the password, logs everyone
out, and shows a new setup code on the TV.

## What it can do
- **Now**: play/pause/stop, volume, mute, picture fit, TV on/standby (HDMI-CEC, when the
  TV supports it), choose and delete scenes, and download any scene as a `.emberscene` file.
- **Add video**: upload a video (and optionally a separate audio track). The device converts
  it into a seamless loop (the same conversion as `emberos-import`). This takes several
  minutes on a Raspberry Pi 4; the page can be closed meanwhile. Upload only material you
  have the right to use.
- **Add a scene file**: add a `.emberscene` file downloaded from another EmberOS device. It is
  checked before it is added (see docs/architecture/scene-format.md).
- **Schedule**: weekly rules, e.g. TV standby every night 23:00-07:00, or a specific scene
  and volume in the evening. The rule listed last wins when rules overlap. A manual change
  stays until the next rule starts or ends. When a stop/standby window ends, playback resumes.
- **System**: device status, password change, language, recent activity; device name, time
  zone, restart and shutdown, Wi-Fi (through `emberos-helper`, ADR-0010); settings backup and
  restore (the file never holds the password or Wi-Fi passwords).

## Security notes
- The page uses plain HTTP: use it only on your home network. Do not forward port 80 on your
  router. The service drops connections from public IP addresses regardless.
- No accounts, no cloud, no telemetry. The page loads nothing from the internet.
- Settings: `[web]` in `/etc/emberos/emberos.toml` (`port`, `bind`, `max_upload_mib`,
  `min_free_mib`, `session_days`, `extra_hosts`).
