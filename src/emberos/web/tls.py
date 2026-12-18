"""Per-device local certificate authority and server certificate (ADR-0011).

On first start the web service creates, with the ``openssl`` command:

- a CA key and certificate, unique to this device, with name constraints that limit it to
  ``.local`` names, ``localhost`` and private, link-local and loopback addresses. Even if
  the CA key leaked, a browser that trusts the CA would not accept a certificate it signed
  for any public name or address;
- a server certificate for ``<hostname>.local``, ``localhost`` and the device's current
  local addresses, renewed when they change or 30 days before it expires.

Nothing here is shipped in the image: every device generates its own keys. Keys are files
of mode 0600 owned by ``emberos-web``; no passphrase (the service must start unattended).
"""

from __future__ import annotations

import contextlib
import hashlib
import ipaddress
import json
import logging
import os
import re
import secrets
import socket
import ssl
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

log = logging.getLogger(__name__)

CA_DAYS = 3650
SERVER_DAYS = 397
RENEW_BEFORE = 30 * 86400
_HOST_RE = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")

# Name constraints of the CA: only these names and networks can ever be certified.
PERMITTED_NETWORKS = (
    "10.0.0.0/8",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "169.254.0.0/16",
    "100.64.0.0/10",
    "127.0.0.0/8",
    "fc00::/7",
    "fe80::/10",
    "::1/128",
)
PERMITTED_NAMES = ("local", "localhost")

Run = Callable[[list[str]], None]


def _run(argv: list[str]) -> None:
    subprocess.run(argv, check=True, capture_output=True, timeout=60)


def current_hostname(etc: Path = Path("/etc/hostname")) -> str:
    """The configured host name. Read from the file: the service runs with ProtectHostname=yes,
    so the kernel host name it sees is the one from when it started."""
    with contextlib.suppress(OSError, UnicodeDecodeError):
        name = etc.read_text(encoding="ascii").strip().lower()
        if _HOST_RE.match(name):
            return name
    return socket.gethostname().lower()


_NETWORKS = [ipaddress.ip_network(n) for n in PERMITTED_NETWORKS]


def _permitted(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return any(ip.version == n.version and ip in n for n in _NETWORKS)


def local_addresses() -> list[str]:
    """Local addresses the server certificate should cover (from `ip -j addr`)."""
    out: set[str] = {"127.0.0.1", "::1"}
    with contextlib.suppress(OSError, subprocess.SubprocessError, ValueError):
        res = subprocess.run(["ip", "-j", "addr", "show"], check=True, capture_output=True, timeout=10, text=True)
        for iface in json.loads(res.stdout):
            for a in iface.get("addr_info", []):
                with contextlib.suppress(ValueError, TypeError):
                    ip = ipaddress.ip_address(str(a.get("local", "")).split("%")[0])
                    if _permitted(ip) and not (ip.version == 6 and ip.is_link_local):
                        out.add(str(ip))
    return sorted(out, key=lambda s: (":" in s, s))


def _netmask_form(net: str) -> str:
    n = ipaddress.ip_network(net)
    return f"{n.network_address}/{n.netmask}"


def _ca_config(hostname: str) -> str:
    if not _HOST_RE.match(hostname):
        hostname = "device"
    tag = secrets.token_hex(3)
    permitted = [f"permitted;DNS:{n}" for n in PERMITTED_NAMES]
    permitted += [f"permitted;IP:{_netmask_form(n)}" for n in PERMITTED_NETWORKS]
    return f"""[req]
distinguished_name = dn
prompt = no
x509_extensions = ext
[dn]
O = EmberOS device
CN = EmberOS local CA {hostname} {tag}
[ext]
basicConstraints = critical, CA:TRUE, pathlen:0
keyUsage = critical, keyCertSign, cRLSign
subjectKeyIdentifier = hash
nameConstraints = critical, {", ".join(permitted)}
"""


def _server_config(hostname: str, addresses: list[str]) -> str:
    if not _HOST_RE.match(hostname):
        raise ValueError(f"invalid host name for a certificate: {hostname!r}")
    for a in addresses:
        ipaddress.ip_address(a)
    sans = [f"DNS:{hostname}.local", "DNS:localhost"] + [f"IP:{a}" for a in addresses]
    return f"""[req]
distinguished_name = dn
prompt = no
x509_extensions = ext
[dn]
CN = {hostname}.local
[ext]
basicConstraints = critical, CA:FALSE
keyUsage = critical, digitalSignature
extendedKeyUsage = serverAuth
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid
subjectAltName = {", ".join(sans)}
"""


def fingerprint(cert_pem: str) -> str:
    digest = hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert_pem)).hexdigest().upper()
    return ":".join(digest[i : i + 2] for i in range(0, len(digest), 2))


@dataclass
class TlsManager:
    directory: Path
    hostname: Callable[[], str] = current_hostname
    addresses: Callable[[], list[str]] = local_addresses
    run: Run = _run
    clock: Callable[[], float] = time.time
    context: ssl.SSLContext | None = None
    issued_for: tuple[str, tuple[str, ...]] | None = None
    not_after: float = 0.0
    errors: list[str] = field(default_factory=list)

    @property
    def ca_cert(self) -> Path:
        return self.directory / "ca.crt"

    @property
    def ca_key(self) -> Path:
        return self.directory / "ca.key"

    @property
    def server_cert(self) -> Path:
        return self.directory / "server.crt"

    @property
    def server_key(self) -> Path:
        return self.directory / "server.key"

    @property
    def state_file(self) -> Path:
        return self.directory / "server.json"

    def ca_pem(self) -> str:
        return self.ca_cert.read_text(encoding="ascii")

    def ca_fingerprint(self) -> str:
        return fingerprint(self.ca_pem())

    # -------------------------------------------------------------- generation

    def _genkey(self, path: Path) -> None:
        tmp = path.with_name(f".{path.name}.tmp")
        tmp.unlink(missing_ok=True)
        old = os.umask(0o077)
        try:
            curve = "ec_paramgen_curve:P-256"
            self.run(["openssl", "genpkey", "-algorithm", "EC", "-pkeyopt", curve, "-out", str(tmp)])
        finally:
            os.umask(old)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)

    def _write_config(self, text: str) -> Path:
        cfg = self.directory / f".openssl-{secrets.token_hex(4)}.cnf"
        cfg.write_text(text, encoding="ascii")
        return cfg

    def ensure_ca(self) -> None:
        if self.ca_cert.exists() and self.ca_key.exists():
            return
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._genkey(self.ca_key)
        cfg = self._write_config(_ca_config(self.hostname()))
        tmp = self.ca_cert.with_name(".ca.crt.tmp")
        try:
            self.run(["openssl", "req", "-x509", "-new", "-config", str(cfg), "-key", str(self.ca_key),
                      "-sha256", "-days", str(CA_DAYS), "-out", str(tmp)])  # fmt: skip
            os.chmod(tmp, 0o644)
            os.replace(tmp, self.ca_cert)
        finally:
            cfg.unlink(missing_ok=True)
            tmp.unlink(missing_ok=True)
        # a new CA invalidates any older server certificate
        self.server_cert.unlink(missing_ok=True)
        log.info("created the device certificate authority, SHA-256 %s", self.ca_fingerprint())

    def _wanted(self) -> tuple[str, tuple[str, ...]]:
        return self.hostname(), tuple(self.addresses())

    def _load_state(self) -> None:
        with contextlib.suppress(OSError, ValueError, TypeError, KeyError):
            raw = json.loads(self.state_file.read_text())
            self.issued_for = (str(raw["hostname"]), tuple(str(a) for a in raw["addresses"]))
            self.not_after = float(raw["not_after"])

    def issue_server(self, wanted: tuple[str, tuple[str, ...]]) -> None:
        hostname, addresses = wanted
        if not _HOST_RE.match(hostname):
            raise ValueError(f"invalid host name for a certificate: {hostname!r}")
        for a in addresses:
            ipaddress.ip_address(a)
        self._genkey(self.server_key)
        cfg = self._write_config(_server_config(hostname, list(addresses)))
        tmp = self.server_cert.with_name(".server.crt.tmp")
        try:
            self.run(["openssl", "req", "-x509", "-new", "-config", str(cfg), "-key", str(self.server_key),
                      "-CA", str(self.ca_cert), "-CAkey", str(self.ca_key),
                      "-sha256", "-days", str(SERVER_DAYS), "-out", str(tmp)])  # fmt: skip
            # the chain: server certificate, then the CA (clients that trust the CA need nothing else)
            tmp.write_text(tmp.read_text(encoding="ascii") + self.ca_pem(), encoding="ascii")
            os.chmod(tmp, 0o644)
            os.replace(tmp, self.server_cert)
        finally:
            cfg.unlink(missing_ok=True)
            tmp.unlink(missing_ok=True)
        self.issued_for = wanted
        self.not_after = self.clock() + SERVER_DAYS * 86400
        self.state_file.write_text(
            json.dumps({"hostname": hostname, "addresses": list(addresses), "not_after": self.not_after})
        )
        log.info("issued the server certificate for %s.local and %s", hostname, ", ".join(addresses))

    def refresh(self) -> bool:
        """Make sure the CA and a current server certificate exist; reload the TLS context
        when the certificate changed. Returns True when a new certificate was issued."""
        self.ensure_ca()
        if self.issued_for is None:
            self._load_state()
        wanted = self._wanted()
        changed = (
            not self.server_cert.exists()
            or not self.server_key.exists()
            or self.issued_for != wanted
            or self.not_after - self.clock() < RENEW_BEFORE
        )
        if changed:
            self.issue_server(wanted)
        if self.context is None:
            self.context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
            self.context.minimum_version = ssl.TLSVersion.TLSv1_2
            changed = True
        if changed:
            self.context.load_cert_chain(self.server_cert, self.server_key)
        return changed

    def info(self) -> dict[str, object]:
        hostname, addresses = self.issued_for or ("", ())
        return {
            "fingerprint": self.ca_fingerprint() if self.ca_cert.exists() else None,
            "names": [f"{hostname}.local", *addresses] if hostname else [],
            "expires": datetime.fromtimestamp(self.not_after, UTC).date().isoformat() if self.not_after else None,
        }
