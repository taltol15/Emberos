# Home Assistant

EmberOS can appear in [Home Assistant](https://www.home-assistant.io/) as a device with
its own controls. Home Assistant then also gives you control from outside the home
(through its own remote access) and lets you use the fire in automations, for example
"start the fireplace scene at sunset" or "stop the fire when everyone leaves".

EmberOS opens nothing to the internet for this. It connects to an MQTT broker on your home
network, the usual way Home Assistant talks to local devices.

## What you need
- Home Assistant with the **MQTT** integration and a broker. The simplest broker is the
  **Mosquitto broker** add-on (Settings → Add-ons). With Home Assistant Container or Core,
  run Mosquitto yourself.
- A user name and password for EmberOS on the broker. With the Mosquitto add-on, create a
  Home Assistant user (Settings → People → Users) for it, or add a login in the add-on's
  configuration.
- The broker must be on your home network (or a VPN such as Tailscale). EmberOS refuses
  addresses on the internet.

## Connect
1. Open the management page, **System → Home Assistant**.
2. Turn on **Connect to Home Assistant**, enter the broker address (for example
   `homeassistant.local` or `192.168.1.10`), port `1883`, the user name and password, and
   press **Save**.
3. After a few seconds the page says **Connected**. In Home Assistant, the device appears
   under **Settings → Devices & services → MQTT**, named after the EmberOS device.

## Controls
| Control | Type | What it does |
|---|---|---|
| Fire | switch | On plays the current scene, off stops it |
| Scene | select | Choose the scene (the list follows the scenes installed on the device) |
| Volume | number | 0 up to the device's maximum volume |
| Mute | switch | Sound off or on |
| Clock | select | On-screen clock: `off`, `always`, `interval` (other clock settings stay as set on the page) |
| Message | text | Personal message on the screen, up to 80 characters (empty: none) |
| TV screen | switch | Turns the TV on or puts it in standby over HDMI-CEC; only shown when CEC works |
| Status | sensor | `playing`, `paused`, `stopped`, `recovering`, ... |

When EmberOS is switched off or loses the network, the controls show as unavailable.
Turning the connection off on the page removes the device from Home Assistant.

## Weather on the screen
EmberOS does not fetch the weather itself (it makes no internet connections). Home
Assistant sends it:

1. Import the blueprint
   [`homeassistant/blueprints/automation/emberos_weather.yaml`](../../homeassistant/blueprints/automation/emberos_weather.yaml):
   Settings → Automations & scenes → Blueprints → Import blueprint, and paste the address
   of that file on GitHub (or copy the file to `config/blueprints/automation/emberos/`).
2. Create an automation from it: pick your weather entity (for example `weather.home`) and
   enter the device id shown on the EmberOS page under System → Home Assistant
   (for example `emberos_1a2b3c4d`).
3. On the EmberOS page, System → On-screen info, turn on **Show the weather**.

The automation sends the weather when it changes and every 30 minutes. EmberOS hides
weather older than 3 hours. Without the blueprint, any automation can publish to
`emberos/<id>/weather/set` a JSON object like
`{"condition": "rainy", "temperature": 14.3, "unit": "°C"}` (condition: a Home Assistant
weather condition such as `sunny`, `cloudy`, `rainy`, `snowy`).

Automation idea: set the **Message** text entity from an automation, for example
"Happy birthday!" on a date, or a reminder at a set time.

If the weather does not show: open the automation's **Traces** in Home Assistant to see
whether it ran; in Settings → Devices & services → MQTT → Configure, listen to
`emberos/#` and run the automation by hand to see the message; check that the device id
matches the page exactly. The last weather is kept across restarts of the device.
On the device, `journalctl -u emberos-web --since today | grep -iE "weather|alert"` shows
each weather and alert message that arrived, and any that was refused.

## Home Front Command alerts (Israel, assistance only)

> **Assistance only.** Alerts reach the TV through a community integration, Home
> Assistant, your network and the device, and any of them can fail or be late. Always
> follow the official Home Front Command alerts (app, sirens, radio). EmberOS has no
> connection to the Home Front Command.

EmberOS can show Home Front Command (Pikud HaOref) alerts for your area on the TV:

| Level | On the TV |
|---|---|
| Early warning (`pre_alert`) | Orange band at the top: alerts are expected soon |
| Alert (`alert`) | The whole screen red: go to the protected space. Optionally mutes the scene and turns the TV on (HDMI-CEC) |
| Event ended (`end`) | Green band for 10 minutes |

Set up:
1. Install the community integration **oref_alert** (HACS, `amitfin/oref_alert`) and choose
   your areas in it. It provides `sensor.oref_alert` (`ok` / `pre_alert` / `alert`) and
   `event.oref_alert` (`pre_alert` / `alert` / `end`).
2. Import the blueprint
   [`homeassistant/blueprints/automation/emberos_oref_alert.yaml`](../../homeassistant/blueprints/automation/emberos_oref_alert.yaml)
   and create an automation from it with those two entities and the EmberOS device id.
3. On the EmberOS page, System → Home Front Command alerts, turn on **Show alerts on the
   TV** and choose whether to mute the scene and turn the TV on. The test buttons show each
   level on the TV for 15 seconds.

How it behaves: the blueprint repeats the current state every 5 minutes. An alert or an
early warning that is not repeated disappears after 30 minutes, so a lost connection
cannot leave it on the screen. While alerts are turned off, EmberOS ignores them. The
alert is drawn even while playback is stopped (not yet checked on a Raspberry Pi).
Anyone who can publish to the device's topics on your broker could show a false alert:
set access rules on the broker if other people or devices use it.

## Control from outside the home
Use Home Assistant's own remote access (Home Assistant Cloud, or your own setup). Nothing
needs to be opened on your router for EmberOS.

## Details
- Topics: `emberos/<id>/state` (JSON with every value), `emberos/<id>/availability`,
  `emberos/<id>/<control>/set` for commands, and discovery under `homeassistant/`
  (the prefix can be changed with the API). `<id>` is a random id such as
  `emberos_1a2b3c4d`, shown in `GET /api/v1/homeassistant`.
- Commands are limited to the controls above, with checked values, at most two per second.
- The broker password is stored on the device for the web service only, is never shown
  again on the page and is not part of a settings backup.
- There is no TLS to the broker in this version; the broker is expected on your home
  network, as in a standard Home Assistant setup. See the threat model (T-16) and
  [ADR-0012](../adr/0012-mqtt-client.md).
