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
| TV screen | switch | Turns the TV on or puts it in standby over HDMI-CEC; only shown when CEC works |
| Status | sensor | `playing`, `paused`, `stopped`, `recovering`, ... |

When EmberOS is switched off or loses the network, the controls show as unavailable.
Turning the connection off on the page removes the device from Home Assistant.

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
