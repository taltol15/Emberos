"""First-boot Wi-Fi setup (ADR-0010, threat T-15).

When the device has had no network connection for ``offline_after`` seconds and it has a
Wi-Fi adapter, the web service asks the helper to open a setup network
(``EmberOS-Setup-NNNN``, WPA2 with a fresh random password). The TV shows the network name,
the password and the address of this page (http://10.42.0.1). The owner joins it with a
phone, picks the home Wi-Fi on the System page, and the device switches over.

The setup network closes as soon as the device is online (Wi-Fi or Ethernet).

After the owner picks a network, the TV says that the device is joining it, then either that
it is connected (with the address of this page) or, if joining failed (usually a wrong
password), the setup network opens again at once with the same name and password and the TV
says what went wrong, so the phone can rejoin and try again.

- A device without any saved Wi-Fi network (first start): it opens after ``offline_after``
  seconds and closes after ``max_open`` seconds; it then stays closed until the web service
  restarts (normally: the device is restarted), so it is never left open unattended.
- A device that knows a Wi-Fi network (router outage, or the device moved house): it opens
  only after ``known_offline_after`` seconds and closes after ``known_max_open`` seconds, so
  the radio goes back to retrying the saved networks; it may open again after the next
  offline period, each time with a new password.
- While a saved network can be seen in a scan, the trouble is the connection, not a new
  home: NetworkManager keeps retrying it, and taking the radio for the setup network would
  only keep the device offline longer. The setup network then opens only after
  ``visible_offline_after`` seconds (for example after the router's password was changed).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger("emberos.web.setup")

HOTSPOT_CON = "emberos-setup"
VISIBLE_RESCAN = 120.0  # while a saved network is in range, look again this often
NOTICE_SECONDS = 180.0  # "connected" message on the TV
SWITCH_NOTICE_SECONDS = 120.0  # "joining ..." message, if no result comes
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
    visible_offline_after: float = 3600.0
    clock: Callable[[], float] = time.monotonic
    active: dict[str, Any] | None = None
    started: float = 0.0
    expired: bool = False
    offline_since: float | None = None
    networks: list[dict[str, Any]] = field(default_factory=list)
    switching_to: str | None = None
    last_event: str | None = None
    known: bool = False  # the device has a saved Wi-Fi network
    failed: dict[str, Any] | None = None  # last failed switch: ssid, wrong_password
    notice: str | None = None  # short message for the TV while switching or after success
    notice_until: float = 0.0
    previous: dict[str, str] | None = None  # the setup network to reopen after a failed switch
    saved_visible: bool = False  # a saved network was seen in the last scan while offline
    _next_scan: float = 0.0
    _wake: asyncio.Event = field(default_factory=asyncio.Event, repr=False)

    def wake(self) -> None:
        self._wake.set()

    async def sleep(self, delay: float) -> None:
        """Wait until the next check, or until something asks for one sooner."""
        try:
            await asyncio.wait_for(self._wake.wait(), timeout=delay)
        except TimeoutError:
            pass
        self._wake.clear()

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
            self.failed = None
            self.previous = None
            self.saved_visible = False
            if self.switching_to is not None and not (self.notice or "").startswith("Wi-Fi connected"):
                self.notice, self.notice_until = f"Wi-Fi connected: {self.switching_to}", now + NOTICE_SECONDS
            self.switching_to = None
            if self.active is not None:
                await self.stop("connected")
            return 30.0
        await self._offline(now, status)
        if self.switching_to is not None:
            return 5.0
        return 300.0 if self.expired and self.active is None else 10.0

    async def _saved_visible(self) -> bool:
        try:
            saved = await self.call("wifi_saved", None)
        except HelperFailed:
            return False
        if not isinstance(saved, list):
            return False
        seen = {str(n.get("ssid")) for n in self.networks if isinstance(n, dict) and n.get("ssid")}
        return any(isinstance(x, str) and x in seen for x in saved)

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
            # no result from the helper and still offline: treat it as a failed switch
            self.failed = {"ssid": self.switching_to, "wrong_password": False}
            self.switching_to = None
            self.last_event = "switch_failed"
            self.notice = None
            self.offline_since = now - max(self.offline_after, self.known_offline_after)
        if self.expired:
            return
        if self.offline_since is None:
            self.offline_since = now
            return
        known = int(status.get("saved_wifi") or 0) > 0
        offline_for = now - self.offline_since
        if offline_for < (self.known_offline_after if known else self.offline_after):
            return
        if known and self.saved_visible and offline_for < self.visible_offline_after and now < self._next_scan:
            return
        try:
            nets = await self.call("wifi_scan", None)
            if isinstance(nets, list):
                self.networks = nets  # the radio cannot scan well while it is an access point
        except HelperFailed:
            pass
        if known and self.failed is None:  # after a failed switch the owner is waiting: open now
            visible = await self._saved_visible()
            if visible and not self.saved_visible:
                log.info("offline, but a saved Wi-Fi network is in range: not opening the setup network yet")
            self.saved_visible = visible
            if visible and offline_for < self.visible_offline_after:
                self._next_scan = now + VISIBLE_RESCAN
                return
        try:
            info = await self.call("hotspot_start", self.previous)
        except HelperFailed as exc:
            log.warning("could not open the setup network: %s", exc)
            self.offline_since = now  # try again later
            return
        if isinstance(info, dict) and {"ssid", "password", "address"} <= set(info):
            self.active = {k: str(info[k]) for k in ("ssid", "password", "address")}
            self.previous = None
            self.known = known
            self.started = now
            self.last_event = "opened"
            log.info("no network: setup network %s opened", self.active["ssid"])

    def switching(self, ssid: str) -> None:
        """The owner chose a network; the helper closes the setup network and joins it."""
        if self.active is not None:
            self.previous = {"ssid": self.active["ssid"], "password": self.active["password"]}
        self.active = None
        self.failed = None
        self.switching_to = ssid
        self.offline_since = self.clock()
        self.notice, self.notice_until = f"Wi-Fi: joining {ssid}...", self.clock() + SWITCH_NOTICE_SECONDS

    def switch_done(self, ok: bool, *, wrong_password: bool = False, address: str | None = None) -> None:
        """Result of the helper's attempt to join the chosen network."""
        ssid = self.switching_to
        if ssid is None:
            return
        now = self.clock()
        if ok:
            self.last_event = "switched"
            text = f"Wi-Fi connected: {ssid}"
            if address:
                text += f"  open {address}"
            self.notice, self.notice_until = text, now + NOTICE_SECONDS
            return
        # reopen the setup network at the next check, with the same name and password
        log.info("could not join %s; reopening the setup network", ssid)
        self.switching_to = None
        self.last_event = "switch_failed"
        self.failed = {"ssid": ssid, "wrong_password": wrong_password}
        self.notice = None
        self.expired = False
        self.offline_since = now - max(self.offline_after, self.known_offline_after)

    def overlay(self) -> str | None:
        if self.active is None:
            if self.notice and self.clock() < self.notice_until:
                return self.notice
            self.notice = None
            return None
        a = self.active
        text = f"Wi-Fi setup: join {a['ssid']}  password {a['password']}  then open http://{a['address']}"
        if self.failed:
            why = "wrong password?" if self.failed.get("wrong_password") else "try again"
            text = f"Could not join {self.failed['ssid']} ({why})\n" + text
        return text

    def public(self) -> dict[str, Any]:
        return {
            "active": self.active is not None,
            "ssid": self.active["ssid"] if self.active else None,
            "switching_to": self.switching_to,
            "expired": self.expired,
            "last_event": self.last_event,
            "failed_ssid": self.failed["ssid"] if self.failed else None,
            "failed_wrong_password": bool(self.failed and self.failed.get("wrong_password")),
        }
