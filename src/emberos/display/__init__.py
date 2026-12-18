"""Display detection via the DRM/KMS sysfs interface.

Only reads ``/sys/class/drm``; it never changes display state. Display power
control over HDMI-CEC lives in :mod:`emberos.display.cec`.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

_CONNECTOR_RE = re.compile(r"^card(\d+)-(.+)$")


@dataclass(frozen=True)
class Connector:
    card: int
    name: str  # e.g. "HDMI-A-1"
    status: str  # "connected" | "disconnected" | "unknown"
    modes: tuple[str, ...]
    edid_sha256: str | None

    @property
    def connected(self) -> bool:
        return self.status == "connected"

    @property
    def device(self) -> str:
        return f"/dev/dri/card{self.card}"


def _read(path: Path) -> str | None:
    try:
        return path.read_text("ascii", errors="replace").strip()
    except OSError:
        return None


def list_connectors(sysfs_drm: Path) -> list[Connector]:
    result: list[Connector] = []
    try:
        entries = sorted(sysfs_drm.iterdir())
    except OSError:
        return result
    for entry in entries:
        m = _CONNECTOR_RE.match(entry.name)
        if not m or not (entry / "status").exists():
            continue
        edid_hash = None
        try:
            edid = (entry / "edid").read_bytes()
            if edid:
                edid_hash = hashlib.sha256(edid).hexdigest()
        except OSError:
            pass
        modes = tuple((_read(entry / "modes") or "").split())
        result.append(
            Connector(
                card=int(m.group(1)),
                name=m.group(2),
                status=_read(entry / "status") or "unknown",
                modes=modes,
                edid_sha256=edid_hash,
            )
        )
    return result


def select_output(
    connectors: list[Connector], drm_device: str = "auto", drm_connector: str = "auto"
) -> Connector | None:
    """Pick the connector to drive. Prefers HDMI-A-1, then any connected one."""
    candidates = [c for c in connectors if c.connected]
    if drm_device != "auto":
        candidates = [c for c in candidates if c.device == drm_device]
    if drm_connector != "auto":
        candidates = [c for c in candidates if c.name == drm_connector]
    if not candidates:
        return None
    candidates.sort(key=lambda c: (not c.name.startswith("HDMI"), c.name, c.card))
    return candidates[0]


def display_signature(connectors: list[Connector]) -> tuple[tuple[str, str, str | None], ...]:
    """Value that changes when a display is plugged, unplugged or replaced."""
    return tuple((f"card{c.card}-{c.name}", c.status, c.edid_sha256) for c in connectors)


def hdmi_alsa_device(connector: Connector | None, cards_file: Path) -> str | None:
    """Map an HDMI connector to its vc4 HDMI ALSA card (Raspberry Pi 4/5).

    HDMI-A-1 -> vc4hdmi0, HDMI-A-2 -> vc4hdmi1. Returns an mpv
    ``--audio-device`` value or None when no matching card exists.
    Provisional: must be validated on hardware (H-06).
    """
    if connector is None or not connector.name.startswith("HDMI-A-"):
        return None
    try:
        index = int(connector.name.rsplit("-", 1)[1]) - 1
    except ValueError:
        return None
    wanted = f"vc4hdmi{index}"
    text = _read(cards_file) or ""
    if re.search(rf"\[{wanted}\s*\]", text):
        return f"alsa/hdmi:CARD={wanted},DEV=0"
    return None
