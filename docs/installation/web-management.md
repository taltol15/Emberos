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
- **Clock on the screen** (System page): off, always, or for a few seconds every few
  minutes (aligned to the clock: every 15 minutes means :00, :15, :30, :45). Date on or off,
  24- or 12-hour time, English or Hebrew date, corner, size and opacity. Changes show on the TV
  at once. In "always" mode the clock moves by a few pixels every minute against burn-in. The
  clock is drawn above the scene by the player (no re-encoding) and is hidden while playback
  is stopped. Also `emberctl clock [off|always|interval] [--every MIN] [--for SEC]`.
  Besides the time and date it can show the weather (sent by Home Assistant, see
  [home-assistant.md](home-assistant.md); hidden when older than 3 hours) and a personal
  message of up to 80 characters. Effects: none, fade (fades in and out), or fade and move
  (comes back in the next corner each time it appears, or every few minutes in "always").
- **System**: device status, password change, language, recent activity; device name, time
  zone, restart and shutdown, Wi-Fi (through `emberos-helper`, ADR-0010); settings backup and
  restore (the file never holds the password or Wi-Fi passwords).

## First start without a network
If the device has been offline for 90 seconds and has Wi-Fi, it opens a setup network
`EmberOS-Setup-NNNN` with a new random WPA2 password and shows both on the TV, with the
address `http://10.42.0.1`. Join it with a phone, open the address, set the page password
(the code is also on the TV), then pick your home Wi-Fi on the System page. The device
switches to it, and the TV shows "Wi-Fi: joining ..." and then "Wi-Fi connected: ... open
http://<name>.local" for three minutes; reconnect the phone to your Wi-Fi and open that
address. If joining fails (usually a wrong password), the TV says so and the same setup
network, with the same password, opens again right away: rejoin it and try again. A profile
that failed is not kept, so NetworkManager does not keep retrying a wrong password.

The setup network closes as soon as the device is online (Wi-Fi or Ethernet) and after 30
minutes at the latest; after that time-out it opens again only after a restart.

A device that already knows a Wi-Fi network (for example during a router outage, or after
moving house) waits 15 minutes before it opens the setup network and closes it after 10
minutes, so it can go back to trying the saved network; it may open it again later, each
time with a new password. While a saved network is in range (the router is there but the
connection keeps failing) it waits up to an hour instead, so a flaky connection is not made
worse by the setup network taking the radio. The installer also turns off Wi-Fi power saving
(`/etc/NetworkManager/conf.d/50-emberos-wifi.conf`), a common cause of a Raspberry Pi's
Wi-Fi dropping every few minutes. Turn the setup network off with `setup_wifi = false` in `[web]`;
`setup_wifi_after` sets the first-start delay (seconds).

Not yet tested on hardware: whether the Pi's Wi-Fi needs a country setting before it can
act as an access point on a fresh image.

## Encrypted connection (HTTPS)
Each device creates its own certificate authority on first start (ADR-0011). To use
`https://<name>.local/` without browser warnings, install the device certificate once on each
phone or computer: System page > Security > Download certificate, then install it as a
trusted certificate (the page lists the steps for iPhone and Android). Compare the
fingerprint shown there with `sudo emberos-webctl ca-fingerprint` if you want to be sure the
file came from your device. The certificate is only valid for `.local` names and home
network addresses. `sudo emberos-webctl new-ca` replaces it (install the new one again).

The plain `http://` page stays available. Once every phone uses HTTPS, set
`redirect_http = true` in the `[web]` section of `/etc/emberos/emberos.toml`.

## Security notes
- `http://` is not encrypted: use it only on your home network, or switch to HTTPS (above).
  Do not forward ports 80 or 443 on your router. The service drops connections from public IP
  addresses regardless.
- No accounts, no cloud, no telemetry. The page loads nothing from the internet.
- Settings: `[web]` in `/etc/emberos/emberos.toml` (`port`, `https_port`,
  `redirect_http`, `setup_wifi`, `setup_wifi_after`, `bind`, `max_upload_mib`, `min_free_mib`, `session_days`, `extra_hosts`).
