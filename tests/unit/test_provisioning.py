"""First-boot setup network: opens only when offline, closes when online or after the time-out."""

from __future__ import annotations

from typing import Any

from emberos.web.provisioning import HelperFailed, SetupNetwork


def _status(hotspot: bool, *devices: tuple[str, str, str]) -> dict[str, Any]:
    return {
        "available": True,
        "hotspot": hotspot,
        "devices": [{"type": t, "state": st, "connection": c} for t, st, c in devices],
    }


WIFI_DOWN = _status(False, ("wifi", "disconnected", ""))
HOTSPOT = _status(True, ("wifi", "connected", "emberos-setup"))
WIFI_UP = _status(False, ("wifi", "connected", "Home"))

ETH_UP = {
    "available": True,
    "hotspot": True,
    "devices": [
        {"type": "wifi", "state": "connected", "connection": "emberos-setup"},
        {"type": "ethernet", "state": "connected", "connection": "Wired"},
    ],
}


class FakeHelper:
    def __init__(self) -> None:
        self.status: dict[str, Any] = WIFI_DOWN
        self.calls: list[str] = []
        self.args: dict[str, Any] = {}
        self.fail_start = False
        self.saved: list[str] = []

    async def __call__(self, cmd: str, args: dict[str, Any] | None) -> Any:
        self.calls.append(cmd)
        self.args[cmd] = args
        if cmd == "wifi_status":
            return self.status
        if cmd == "wifi_scan":
            return [{"ssid": "Home", "signal": 70, "secure": True, "in_use": False}]
        if cmd == "hotspot_start":
            if self.fail_start:
                raise HelperFailed("no radio")
            self.status = HOTSPOT
            if args:
                return {**args, "address": "10.42.0.1"}
            n = self.calls.count("hotspot_start")
            if n == 1:
                return {"ssid": "EmberOS-Setup-0042", "password": "abcdefghjk", "address": "10.42.0.1"}
            return {"ssid": f"EmberOS-Setup-005{n}", "password": f"mnpqrstuv{n}", "address": "10.42.0.1"}
        if cmd == "hotspot_stop":
            return {"stopped": True}
        if cmd == "wifi_saved":
            return self.saved
        raise AssertionError(cmd)


def make() -> tuple[SetupNetwork, FakeHelper, list[float]]:
    helper = FakeHelper()
    clock = [0.0]
    return SetupNetwork(helper, offline_after=90, max_open=1800, clock=lambda: clock[0]), helper, clock


async def test_opens_after_offline_delay_and_closes_when_online() -> None:
    net, helper, clock = make()
    assert await net.step() == 10.0 and net.active is None
    clock[0] = 60
    await net.step()
    assert net.active is None
    clock[0] = 95
    await net.step()
    assert net.active is not None and net.active["ssid"] == "EmberOS-Setup-0042"
    assert net.networks and net.networks[0]["ssid"] == "Home"  # scanned before the radio became the AP
    text = net.overlay()
    assert text is not None and "abcdefghjk" in text and "http://10.42.0.1" in text and len(text) < 120
    helper.status = ETH_UP  # cable plugged in: online although the AP is still up
    clock[0] = 100
    assert await net.step() == 30.0
    assert net.active is None and "hotspot_stop" in helper.calls and net.overlay() is None


async def test_never_opens_while_online_or_without_wifi() -> None:
    net, helper, clock = make()
    helper.status = WIFI_UP
    for t in range(0, 1000, 10):
        clock[0] = t
        await net.step()
    assert net.active is None and "hotspot_start" not in helper.calls
    helper.status = {"available": False, "devices": []}
    assert await net.step() == 300.0
    net2, helper2, _ = make()
    net2.enabled = False
    assert await net2.step() == 3600.0 and helper2.calls == []


async def test_timeout_closes_and_does_not_reopen() -> None:
    net, helper, clock = make()
    await net.step()
    clock[0] = 100
    await net.step()
    assert net.active is not None
    clock[0] = 100 + 1800
    await net.step()
    assert net.active is None and net.expired and net.last_event == "timeout"
    helper.status = WIFI_DOWN
    for t in range(2000, 20000, 300):
        clock[0] = t
        assert await net.step() == 300.0
    assert helper.calls.count("hotspot_start") == 1


async def test_switch_then_reopen_if_the_new_network_fails() -> None:
    """No answer from the helper: after offline_after the same setup network opens again."""
    net, helper, clock = make()
    await net.step()
    clock[0] = 100
    await net.step()
    first = dict(net.active or {})
    net.switching("Home")
    assert net.active is None and net.overlay() == "Wi-Fi: joining Home..."
    helper.status = {**WIFI_DOWN, "saved_wifi": 1}  # the device now knows a network
    clock[0] = 150
    assert await net.step() == 5.0
    assert net.active is None  # waiting for the switch
    clock[0] = 200
    await net.step()
    assert net.active is not None and net.last_event == "opened"
    assert net.active["password"] == first["password"]  # same network: the phone rejoins it
    assert helper.args["hotspot_start"] == {"ssid": first["ssid"], "password": first["password"]}
    text = net.overlay() or ""
    assert text.startswith("Could not join Home") and first["password"] in text
    assert helper.calls.count("hotspot_start") == 2


async def test_failed_switch_with_a_saved_network_reopens_at_once() -> None:
    """The reported bug: a wrong password left the device offline for 15 minutes."""
    net, helper, clock = make()
    await net.step()
    clock[0] = 100
    await net.step()
    first = dict(net.active or {})
    net.switching("Home")
    helper.status = {**WIFI_DOWN, "saved_wifi": 1}
    clock[0] = 140
    net.switch_done(False, wrong_password=True)
    assert net.overlay() is None
    await net.step()
    assert net.active is not None and net.active["ssid"] == first["ssid"]
    assert net.public()["failed_ssid"] == "Home" and net.public()["failed_wrong_password"]
    assert "(wrong password?)" in (net.overlay() or "")
    # the second try works
    net.switching("Home")
    net.switch_done(True, address="http://emberos.local")
    assert net.overlay() == "Wi-Fi connected: Home  open http://emberos.local"
    helper.status = WIFI_UP
    clock[0] = 150
    await net.step()
    assert net.active is None and net.failed is None and net.previous is None
    clock[0] = 140 + 179  # the message was set when the helper answered (t=140)
    assert net.overlay() is not None
    clock[0] = 140 + 181
    assert net.overlay() is None
    for t in range(400, 3000, 30):  # stays closed while online
        clock[0] = t
        await net.step()
    assert helper.calls.count("hotspot_start") == 2


async def test_switch_succeeds() -> None:
    net, helper, clock = make()
    await net.step()
    clock[0] = 100
    await net.step()
    net.switching("Home")
    helper.status = WIFI_UP
    clock[0] = 120
    await net.step()
    assert net.active is None and net.switching_to is None
    assert net.overlay() == "Wi-Fi connected: Home"
    assert helper.calls.count("hotspot_start") == 1


async def test_failed_start_retries_later() -> None:
    net, helper, clock = make()
    helper.fail_start = True
    await net.step()
    clock[0] = 100
    await net.step()
    assert net.active is None
    clock[0] = 150
    await net.step()
    assert helper.calls.count("hotspot_start") == 1
    helper.fail_start = False
    clock[0] = 200
    await net.step()
    assert net.active is not None


async def test_known_network_waits_longer_and_gives_the_radio_back() -> None:
    """A router outage must not hand the radio to the setup network for long."""
    net, helper, clock = make()
    helper.status = {**WIFI_DOWN, "saved_wifi": 1}
    await net.step()
    clock[0] = 600  # 10 minutes offline: still waiting for the home network
    await net.step()
    assert net.active is None and "hotspot_start" not in helper.calls
    clock[0] = 905
    await net.step()
    assert net.active is not None and net.known
    helper.status = {**HOTSPOT, "saved_wifi": 1}
    clock[0] = 905 + 600
    await net.step()
    assert net.active is None and not net.expired  # closed so the device retries its network
    helper.status = {**WIFI_DOWN, "saved_wifi": 1}
    clock[0] = 905 + 600 + 600
    await net.step()
    assert net.active is None
    clock[0] = 905 + 600 + 905
    await net.step()
    assert net.active is not None and helper.calls.count("hotspot_start") == 2


def test_connected_externally_counts_as_online() -> None:
    assert SetupNetwork.online(_status(False, ("wifi", "connected (externally)", "Home")))
    assert not SetupNetwork.online(_status(True, ("wifi", "connected", "emberos-setup")))
    assert not SetupNetwork.online(_status(False, ("ethernet", "connecting (getting IP configuration)", "Wired")))


async def test_saved_network_in_range_keeps_the_radio() -> None:
    """The reported case: flaky home Wi-Fi made the setup network take the radio every ~25 min."""
    net, helper, clock = make()
    helper.status = {**WIFI_DOWN, "saved_wifi": 1}
    helper.saved = ["Home"]  # FakeHelper's scan always sees "Home"
    for t in range(0, 3590, 10):
        clock[0] = t
        await net.step()
    assert net.active is None and "hotspot_start" not in helper.calls and net.saved_visible
    scans = helper.calls.count("wifi_scan")
    assert 20 <= scans <= 30  # looked again every two minutes, not every ten seconds
    clock[0] = 3600 + 10  # still failing after an hour (e.g. the router's password changed)
    await net.step()
    assert net.active is not None
    helper.status = WIFI_UP
    clock[0] = 3700
    await net.step()
    assert net.active is None and not net.saved_visible


async def test_saved_network_out_of_range_opens_after_the_known_delay() -> None:
    net, helper, clock = make()
    helper.status = {**WIFI_DOWN, "saved_wifi": 1}
    helper.saved = ["Old flat"]  # moved house: the saved network is not around
    for t in range(0, 920, 10):
        clock[0] = t
        await net.step()
    assert net.active is not None and not net.saved_visible
