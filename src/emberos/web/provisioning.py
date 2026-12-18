"""First-boot Wi-Fi setup (ADR-0010, threat T-15).

When the device has had no network connection for ``offline_after`` seconds and it has a
Wi-Fi adapter, the web service asks the helper to open a setup network
(``EmberOS-Setup-NNNN``, WPA2 with a fresh random password). The TV shows the network name,
the password and the address of this page (http://10.42.0.1). The owner joins it with a
phone, picks the home Wi-Fi on the System page, and the device switches over.

The setup network closes as soon as the device is online (Wi-Fi or Ethernet).

- A device without any saved Wi-Fi network (first start): it opens after ``offline_after``
  seconds and closes after ``max_open`` seconds; it then stays closed until the web service
  restarts (normally: the device is restarted), so it is never left open unattended.
- A device that knows a Wi-Fi network (router outage, or the device moved house): it opens
  only after ``known_offline_after`` seconds and closes after ``known_max_open`` seconds, so
  the radio goes back to retrying the saved networks; it may open again after the next
  offline period, each time with a new password.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger("emberos.web.setup")

HOTSPOT_CON = "emberos-setup"
Call = Callable[[str, dict[str, Any] | None], Awaitable[Any]]


class HelperFailed(Exception):
    pass


@dataclass
class SetupNetwork:
    call: Call
    enabled: bool = True
    offline_after: float = 90.0
    max_open: float = 1800.0
    known_offline_after: float = 900.0
    known_max_open: float = 600.0
    clock: Callable[[], float] = time.monotonic
    active: dict[str, Any] | None = None
    started: float = 0.0
    expired: bool = False
    offline_since: float | None = None
    networks: list[dict[str, Any]] = field(default_factory=list)
    switching_to: str | None = None
    last_event: str | None = None
    known: bool = False  # the device has a saved Wi-Fi network

    async def _status(self) -> dict[str, Any] | None:
        try:
            status = await self.call("wifi_status", None)
        except HelperFailed:
            return None
        return status if isinstance(status, dict) else None

    @staticmethod
    def online(status: dict[str, Any]) -> bool:
        return any(
            str(d.get("state", "")).startswith("connected") and d.get("connection") != HOTSPOT_CON
            for d in status.get("devices", [])
            if isinstance(d, dict)
        )

    async def stop(self, reason: str) -> None:
        if self.active is None:
            return
        try:
            await self.call("hotspot_stop", None)
        except HelperFailed as exc:
            log.warning("could not close the setup network: %s", exc)
        log.info("setup network closed (%s)", reason)
        self.active = None
        self.last_event = reason

    async def step(self) -> float:
        """One check; returns the number of seconds until the next one."""
        if not self.enabled:
            return 3600.0
        now = self.clock()
        status = await self._status()
        if status is None or not status.get("available"):
            self.offline_since = None
            return 300.0  # no helper, no NetworkManager or no Wi-Fi adapter
        if self.online(status):
            self.offline_since = None
            self.switching_to = None
            if self.active is not None:
                await self.stop("connected")
            return 30.0
        await self._offline(now, status)
        return 300.0 if self.expired and self.active is None else 10.0

    async def _offline(self, now: float, status: dict[str, Any]) -> None:
        if self.active is not None:
            if now - self.started >= (self.known_max_open if self.known else self.max_open):
                if not self.known:
                    self.expired = True
                self.offline_since = now
                await self.stop("timeout")
            elif not status.get("hotspot") and self.switching_to is None:
                # lost (e.g. a failed switch): reopen with a new password
                self.active = None
            return
        if self.switching_to is not None:
            # the device is trying the chosen network; give it time before reopening
            if self.offline_since is None or now - self.offline_since < self.offline_after:
                self.offline_since = self.offline_since or now
                return
            self.switching_to = None
            self.last_event = "switch_failed"
        if self.expired:
            return
        if self.offline_since is None:
            self.offline_since = now
            return
        known = int(status.get("saved_wifi") or 0) > 0
        if now - self.offline_since < (self.known_offline_after if known else self.offline_after):
            return
        try:
            nets = await self.call("wifi_scan", None)
            if isinstance(nets, list):
                self.networks = nets  # the radio cannot scan well while it is an access point
        except HelperFailed:
            pass
        try:
            info = await self.call("hotspot_start", None)
        except HelperFailed as exc:
            log.warning("could not open the setup network: %s", exc)
            self.offline_since = now  # try again later
            return
        if isinstance(info, dict) and {"ssid", "password", "address"} <= set(info):
            self.active = {k: str(info[k]) for k in ("ssid", "password", "address")}
            self.known = known
            self.started = now
            self.last_event = "opened"
            log.info("no network: setup network %s opened", self.active["ssid"])

    def switching(self, ssid: str) -> None:
        """The owner chose a network; the helper closes the setup network and joins it."""
        self.active = None
        self.switching_to = ssid
        self.offline_since = self.clock()

    def overlay(self) -> str | None:
        if self.active is None:
            return None
        a = self.active
        return f"Wi-Fi setup: join {a['ssid']}  password {a['password']}  then open http://{a['address']}"

    def public(self) -> dict[str, Any]:
        return {
            "active": self.active is not None,
            "ssid": self.active["ssid"] if self.active else None,
            "switching_to": self.switching_to,
            "expired": self.expired,
            "last_event": self.last_event,
        }
