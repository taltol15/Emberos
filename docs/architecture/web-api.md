# Web API (`/api/v1`)

Served by `emberos-web.service` on port 80 of the local network. JSON in and out
(`Content-Type: application/json` is required for request bodies). Errors look like
`{"error": {"code": "...", "message": "..."}}`.

Authentication: a session cookie (`emberos_session`, HttpOnly, SameSite=Strict) and, for every
`POST`/`PUT`/`DELETE`, the session's CSRF token in the `X-CSRF-Token` header. The token is
returned by `auth/setup`, `auth/login` and `auth/state`. Requests whose `Host` is not an IP
address, the device hostname, `<hostname>.local`, `localhost` or a name in `[web] extra_hosts`
get `421`.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/auth/state` | no | `setup_required`, `authenticated`, `csrf`, `version` |
| POST | `/auth/setup` | no | `{code, password}`: first setup with the code shown on the TV |
| POST | `/auth/login` | no | `{password}` |
| POST | `/auth/logout` | yes | end this session |
| POST | `/auth/password` | yes | `{current, new}`: change password, ends other sessions |
| GET | `/status` | yes | player status, schedule state, running import jobs |
| POST | `/player/{play,pause,stop,restart}` | yes | playback control |
| PUT | `/player/volume` `/player/mute` `/player/fit` | yes | `{volume: 0-100}`, `{muted: true/false/"toggle"}`, `{fit: "fit"/"fill"/"stretch"}` |
| PUT | `/player/clock` | yes | on-screen clock, full or partial: `{mode: "off"/"always"/"interval", interval_minutes: 1-720, duration_seconds: 3-600 (shorter than the interval), show_date, hour24, language: "en"/"he", position: "top-left"/"top-right"/"bottom-left"/"bottom-right", size: "small"/"medium"/"large", opacity: 20-100, show_time, show_weather, message: up to 80 characters, effect: "none"/"fade"/"move", move_minutes: 1-720}`; unknown keys are refused; returns the full settings as `value`. Current settings: `player.clock` in `/status` |
| PUT | `/player/alerts` | yes | Home Front Command alert settings (assistance only), full or partial: `{enabled, mute, tv_on, language: "he"/"en"}`; returns them as `value`. Current settings and level: `player.alerts` and `player.alert` in `/status` |
| POST | `/player/alert-test` | yes | `{level: "pre_alert"/"alert"/"end"}`: shows that level on the TV for 15 seconds, even while alerts are turned off |
| GET | `/homeassistant` | yes | Home Assistant bridge: `{enabled, host, port, username, password_set, discovery_prefix, node_id, status: {connected, error, since}}`; the broker password is never returned |
| PUT | `/homeassistant` | yes | change it, full or partial: `{enabled, host (name or IP, local network), port 1-65535, username, password (left out: keep the saved one; "": clear it), discovery_prefix}`; unknown keys are refused |
| POST | `/display/{on,standby}` | yes | TV power through HDMI-CEC; returns `{supported, sent, message}` |
| GET | `/scenes` | yes | scene library (built-in and user) and invalid scenes |
| GET | `/scenes/{id}/preview` | yes | preview image |
| POST | `/scenes/{id}/activate` | yes | play this scene |
| DELETE | `/scenes/{id}` | yes | delete a user scene (built-in scenes: 403) |
| GET | `/scenes/{id}/package` | yes | download the scene as a `.emberscene` file |
| POST | `/packages` | yes | multipart: `package` (`.emberscene`); `?replace=1` replaces a user scene with the same ID. Errors: `exists` 409, `builtin_scene` 403, `bad_package`, `unsupported_video`, `unsupported_file` 400 |
| POST | `/uploads` | yes | multipart: `meta` (JSON), `video`, optional `audio`; returns `202` and an import job |
| GET | `/jobs` | yes | import jobs with stage and progress |
| POST | `/jobs/{id}/cancel` | yes | cancel a queued or running import |
| GET/PUT | `/schedule` | yes | `{enabled, rules[]}`; see `src/emberos/web/scheduler.py` for rule semantics |
| GET | `/system` | yes | version, address, temperature, throttling, memory, storage, recent activity |
| GET | `/settings/backup` | yes | settings file (JSON download): schedule, player settings, device name and time zone; no password, sessions or Wi-Fi passwords |
| POST | `/settings/restore` | yes | body: a settings file. `?device=1` also applies the device name and time zone. Returns `{applied, skipped:[{item, reason}]}`; an invalid file is `400 invalid_backup` and changes nothing |
| GET | `/storage` | yes | free and total space, user scenes by size, leftovers of interrupted uploads |
| POST | `/storage/cleanup` | yes | remove the leftovers (`409 busy` while an upload or import runs) |
| GET | `/tls` | yes | HTTPS status: port, CA fingerprint, names in the certificate, expiry |
| GET | `/ca.crt` (not under `/api/v1`) | no | the device CA certificate; served over HTTP too (ADR-0011) |
| GET | `/device` | yes | hostname, time zone, network devices (through emberos-helper); `available: false` without the helper |
| GET | `/device/timezones` | yes | list of time zones |
| POST | `/device/{reboot,poweroff}` | yes | scheduled 3 s later; at most one per minute (`409 busy`) |
| PUT | `/device/hostname` `/device/timezone` | yes | `{hostname}`, `{timezone}` |
| GET | `/wifi/scan` | yes | nearby networks: `ssid`, `signal`, `secure`, `in_use` |
| POST | `/wifi/connect` `/wifi/forget` | yes | `{ssid, password}`, `{ssid}`; result `{connected, message}`. From the setup network: `202 {switching, ssid, address}` and the switch happens in the background; `/wifi/scan` then returns the list taken before the setup network opened (`cached: true`) |

Upload `meta` fields: `name` (required), `start`, `duration` (2-1800 s), `crossfade`
(0-10 s, at most a third of `duration`), `audio_gain`, `no_audio`, `license` (SPDX id),
`creator`, `source_url`, `attribution`, `category`, `play`.
