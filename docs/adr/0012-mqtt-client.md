# ADR-0012: A small built-in MQTT client for the Home Assistant bridge

## Context
Owners asked to control EmberOS from Home Assistant, including from outside the home.
Building our own remote access would mean an internet-facing service or a cloud relay,
both against the project's rules (local only, no cloud, no accounts). Home Assistant
already offers remote access, and its usual way to add a device that is not a cloud
product is MQTT with discovery: the device announces its controls on the owner's broker
and Home Assistant shows them.

The web service runs on asyncio (aiohttp from Debian, ADR-0009). The common Python MQTT
library (paho-mqtt) is thread based and its Debian and Ubuntu versions have different
APIs (1.6 and 2.x).

## Decision
- The Home Assistant bridge runs inside the web service, off by default, and connects only
  to a broker the owner names, and only if it resolves to a local or VPN address (the
  service's systemd unit also allows only private addresses).
- It uses a small MQTT 3.1.1 client written on asyncio (`src/emberos/web/mqtt.py`):
  connect with user name, password and a last-will message, publish and subscribe at
  QoS 0, keep-alive. Packets from the broker are size-limited (256 KiB) and parsed
  defensively; anything unexpected closes the connection and the bridge reconnects.
- Commands from Home Assistant map to a fixed list of player actions with validated
  values (fire on/off, scene, volume, mute, clock mode, TV screen), rate-limited.
- No TLS to the broker in this version: the broker is on the home network, as in a
  standard Home Assistant setup.

## Consequences
- No new package to install; the client is tested against a real Mosquitto broker in CI.
- Only what the bridge needs is implemented (no QoS 1/2 publishing, no MQTT 5).
- Anyone who can publish to the device's command topics on the broker can control the
  fire, as with every MQTT device; broker access rules are the owner's to set.

## Validation required
- Connect to the Mosquitto add-on of a real Home Assistant installation and check that the
  device and its controls appear and work (ROADMAP check H-01 to H-03).
