from pathlib import Path

from emberos.display import Connector, display_signature, hdmi_alsa_device, list_connectors, select_output


def make_conn(sysfs: Path, name: str, status: str, edid: bytes = b"", modes: str = "") -> None:
    d = sysfs / name
    d.mkdir(parents=True)
    (d / "status").write_text(status + "\n")
    (d / "edid").write_bytes(edid)
    (d / "modes").write_text(modes)


def test_detects_and_selects_hdmi(tmp_path: Path) -> None:
    make_conn(tmp_path, "card1-HDMI-A-1", "connected", b"edid1", "1920x1080\n1280x720\n")
    make_conn(tmp_path, "card1-HDMI-A-2", "disconnected")
    make_conn(tmp_path, "card0-Composite-1", "connected")
    (tmp_path / "card0").mkdir()  # not a connector
    conns = list_connectors(tmp_path)
    assert len(conns) == 3
    out = select_output(conns)
    assert out is not None and out.name == "HDMI-A-1" and out.device == "/dev/dri/card1"
    assert out.modes == ("1920x1080", "1280x720")


def test_no_display(tmp_path: Path) -> None:
    make_conn(tmp_path, "card1-HDMI-A-1", "disconnected")
    assert select_output(list_connectors(tmp_path)) is None
    assert list_connectors(tmp_path / "missing") == []


def test_signature_changes_on_hotplug_and_display_swap(tmp_path: Path) -> None:
    make_conn(tmp_path, "card1-HDMI-A-1", "connected", b"tv-a")
    s1 = display_signature(list_connectors(tmp_path))
    (tmp_path / "card1-HDMI-A-1" / "edid").write_bytes(b"tv-b")
    s2 = display_signature(list_connectors(tmp_path))
    assert s1 != s2


def test_explicit_connector_filter(tmp_path: Path) -> None:
    make_conn(tmp_path, "card1-HDMI-A-1", "connected")
    make_conn(tmp_path, "card1-HDMI-A-2", "connected")
    conns = list_connectors(tmp_path)
    out = select_output(conns, drm_connector="HDMI-A-2")
    assert out is not None and out.name == "HDMI-A-2"
    assert select_output(conns, drm_device="/dev/dri/card7") is None


def test_hdmi_alsa_mapping(tmp_path: Path) -> None:
    make_conn(tmp_path / "drm", "card1-HDMI-A-2", "connected")
    cards = tmp_path / "cards"
    cards.write_text(" 0 [vc4hdmi0      ]: vc4-hdmi - vc4-hdmi-0\n 1 [vc4hdmi1      ]: vc4-hdmi - vc4-hdmi-1\n")
    out = select_output(list_connectors(tmp_path / "drm"))
    assert hdmi_alsa_device(out, cards) == "alsa/hdmi:CARD=vc4hdmi1,DEV=0"
    assert hdmi_alsa_device(None, cards) is None
    assert hdmi_alsa_device(out, tmp_path / "nope") is None


def test_cec_device_mapping(tmp_path: Path) -> None:
    from emberos.display.cec import cec_device_for

    def conn(name: str) -> Connector:
        return Connector(card=1, name=name, status="connected", modes=(), edid_sha256=None)

    assert cec_device_for(conn("HDMI-A-1"), tmp_path) is None
    (tmp_path / "cec0").touch()
    (tmp_path / "cec1").touch()
    assert cec_device_for(conn("HDMI-A-1"), tmp_path) == tmp_path / "cec0"
    assert cec_device_for(conn("HDMI-A-2"), tmp_path) == tmp_path / "cec1"
    assert cec_device_for(None, tmp_path) == tmp_path / "cec0"


def _fake_cec_ctl(tmp_path: Path, monkeypatch: object, phys: str, tx: str) -> None:
    """A cec-ctl stand-in that prints the given physical address and transmit status."""
    bindir = tmp_path / "bin"
    bindir.mkdir(parents=True)
    script = bindir / "cec-ctl"
    script.write_text(
        "#!/bin/sh\n"
        'case "$*" in\n'
        f'  *--playback*) echo "Physical Address           : {phys}" ;;\n'
        f'  *) printf "Transmit from Playback Device 1 to TV (4 to 0):\\nSTANDBY (0x36)\\n\\t{tx}\\n" ;;\n'
        "esac\n"
    )
    script.chmod(0o755)
    import os

    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")  # type: ignore[attr-defined]


async def test_cec_reports_delivery_honestly(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from emberos.display import cec

    cap = cec.CecCapability(True, "/dev/cec0", "")
    _fake_cec_ctl(tmp_path / "a", monkeypatch, "1.0.0.0", "Sequence: 1 Tx Timestamp: 1.0s\\n\\tTx, OK")
    ok, _, reason = await cec.set_power(cap, on=False)
    assert ok and reason is None


async def test_cec_nack_is_not_success(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from emberos.display import cec

    cap = cec.CecCapability(True, "/dev/cec0", "")
    _fake_cec_ctl(tmp_path / "b", monkeypatch, "1.0.0.0", "Tx, Not Acknowledged (4), Max Retries")
    ok, _, reason = await cec.set_power(cap, on=False)
    assert not ok and reason == "no_ack"


async def test_cec_monitor_without_address(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from emberos.display import cec

    cap = cec.CecCapability(True, "/dev/cec0", "")
    _fake_cec_ctl(tmp_path / "c", monkeypatch, "f.f.f.f", "Tx, OK")
    ok, _, reason = await cec.set_power(cap, on=True)
    assert not ok and reason == "no_cec_display"
    ok, _, reason = await cec.set_power(cec.CecCapability(False, None, "no device"), on=True)
    assert not ok and reason == "unsupported"
