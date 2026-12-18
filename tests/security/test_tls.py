"""Per-device CA (ADR-0011): unique keys, name constraints, renewal, private key modes."""

from __future__ import annotations

import shutil
import ssl
import stat
import subprocess
from pathlib import Path

import pytest

from emberos.web import tls

pytestmark = pytest.mark.skipif(shutil.which("openssl") is None, reason="openssl not installed")


def _mgr(d: Path, host: list[str], addrs: list[list[str]], clock: list[float] | None = None) -> tls.TlsManager:
    c = clock or [1_000_000.0]
    return tls.TlsManager(d, hostname=lambda: host[0], addresses=lambda: addrs[0], clock=lambda: c[0])


def _openssl(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["openssl", *args], capture_output=True, text=True)


def test_issue_verify_and_modes(tmp_path: Path) -> None:
    d = tmp_path / "tls"
    m = _mgr(d, ["living-room"], [["127.0.0.1", "192.168.1.20"]])
    assert m.refresh() is True
    assert stat.S_IMODE(d.stat().st_mode) == 0o700
    for key in (m.ca_key, m.server_key):
        assert stat.S_IMODE(key.stat().st_mode) == 0o600
    assert not list(d.glob(".*"))  # no temporary config or key files left behind
    v = _openssl("verify", "-CAfile", str(m.ca_cert), str(m.server_cert))
    assert v.returncode == 0, v.stderr
    san = _openssl("x509", "-in", str(m.server_cert), "-noout", "-ext", "subjectAltName").stdout
    assert "DNS:living-room.local" in san and "192.168.1.20" in san
    text = _openssl("x509", "-in", str(m.ca_cert), "-noout", "-text").stdout
    assert "Name Constraints: critical" in text and "pathlen:0" in text
    info = m.info()
    assert info["names"] == ["living-room.local", "127.0.0.1", "192.168.1.20"]
    assert isinstance(info["fingerprint"], str) and len(info["fingerprint"]) == 95
    # a real TLS context can load the chain
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.load_cert_chain(m.server_cert, m.server_key)


def test_ca_cannot_certify_public_names(tmp_path: Path) -> None:
    """Even with the CA key, a certificate for a public name or address fails verification."""
    m = _mgr(tmp_path / "tls", ["dev"], [["127.0.0.1"]])
    m.refresh()
    for bad_host, bad_ip in (("example", "127.0.0.1"), ("dev", "8.8.8.8")):
        evil = tmp_path / f"evil-{bad_host}"
        evil.mkdir()
        cfg = evil / "c.cnf"
        name = "www.example.com" if bad_host == "example" else "dev.local"
        cfg.write_text(
            "[req]\ndistinguished_name=dn\nprompt=no\nx509_extensions=ext\n[dn]\nCN=x\n[ext]\n"
            f"basicConstraints=CA:FALSE\nextendedKeyUsage=serverAuth\nsubjectAltName=DNS:{name},IP:{bad_ip}\n"
        )
        key = evil / "k.pem"
        gen = _openssl("genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", str(key))
        assert gen.returncode == 0
        crt = evil / "c.pem"
        r = _openssl("req", "-x509", "-new", "-config", str(cfg), "-key", str(key), "-CA", str(m.ca_cert),
                     "-CAkey", str(m.ca_key), "-days", "30", "-out", str(crt))  # fmt: skip
        assert r.returncode == 0, r.stderr
        v = _openssl("verify", "-CAfile", str(m.ca_cert), str(crt))
        assert v.returncode != 0 and "subtree" in (v.stdout + v.stderr).lower(), v.stdout + v.stderr


def test_reissue_on_change_and_expiry_keeps_ca(tmp_path: Path) -> None:
    host, addrs, clock = ["dev"], [["127.0.0.1"]], [1_000_000.0]
    m = _mgr(tmp_path / "tls", host, addrs, clock)
    m.refresh()
    ca = m.ca_cert.read_bytes()
    first = m.server_cert.read_bytes()
    assert m.refresh() is False
    addrs[0] = ["127.0.0.1", "10.0.0.5"]
    assert m.refresh() is True
    host[0] = "kitchen"
    assert m.refresh() is True and "kitchen.local" in m.info()["names"]  # type: ignore[operator]
    clock[0] += (tls.SERVER_DAYS - 20) * 86400
    assert m.refresh() is True
    assert m.ca_cert.read_bytes() == ca and m.server_cert.read_bytes() != first
    # a restart reads the saved state instead of re-issuing
    m2 = _mgr(tmp_path / "tls", host, addrs, clock)
    assert m2.refresh() is False or m2.context is not None
    assert m2.server_cert.read_bytes() == m.server_cert.read_bytes()


def test_each_device_gets_its_own_ca(tmp_path: Path) -> None:
    a = _mgr(tmp_path / "a", ["dev"], [["127.0.0.1"]])
    b = _mgr(tmp_path / "b", ["dev"], [["127.0.0.1"]])
    a.refresh()
    b.refresh()
    assert a.ca_fingerprint() != b.ca_fingerprint()
    assert a.ca_key.read_bytes() != b.ca_key.read_bytes()


def test_bad_hostname_is_refused(tmp_path: Path) -> None:
    m = _mgr(tmp_path / "tls", ["bad name\nCN=evil"], [["127.0.0.1"]])
    with pytest.raises(ValueError):
        m.refresh()
    assert "evil" not in m.ca_cert.read_text() and "evil" not in tls._ca_config("x\nCN=evil")
    with pytest.raises(ValueError):
        tls._server_config("dev", ["1.2.3.4\nsubjectAltName=DNS:evil.com"])


def test_current_hostname_reads_file(tmp_path: Path) -> None:
    f = tmp_path / "hostname"
    f.write_text("Kitchen-TV\n")
    assert tls.current_hostname(f) == "kitchen-tv"
    f.write_text("../../bad name\n")
    assert tls.current_hostname(f) != "../../bad name"
