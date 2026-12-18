"""HDMI-CEC display power control through ``cec-ctl`` (package v4l-utils).

Capability is reported honestly: a CEC device node and cec-ctl being present
only means EmberOS *can send* CEC messages. Whether the TV obeys them is
unknown until tried (many TVs need CEC enabled in their menu; some ignore
standby requests). Results of the last attempt are reported as sent, not as
"the TV is off".
"""

from __future__ import annotations

import asyncio
import shutil
from dataclasses import dataclass
from pathlib import Path

from . import Connector

CEC_TIMEOUT = 8.0


@dataclass(frozen=True)
class CecCapability:
    available: bool
    device: str | None
    reason: str


def cec_device_for(connector: Connector | None, dev_dir: Path = Path("/dev")) -> Path | None:
    """HDMI-A-1 -> /dev/cec0, HDMI-A-2 -> /dev/cec1 (Raspberry Pi 4); falls back to cec0."""
    candidates: list[Path] = []
    if connector is not None and connector.name.startswith("HDMI-A-"):
        try:
            candidates.append(dev_dir / f"cec{int(connector.name.rsplit('-', 1)[1]) - 1}")
        except ValueError:
            pass
    candidates.append(dev_dir / "cec0")
    for c in candidates:
        if c.exists():
            return c
    return None


def capability(connector: Connector | None, dev_dir: Path = Path("/dev")) -> CecCapability:
    if shutil.which("cec-ctl") is None:
        return CecCapability(False, None, "cec-ctl not installed (package v4l-utils)")
    dev = cec_device_for(connector, dev_dir)
    if dev is None:
        return CecCapability(False, None, "no CEC device node (/dev/cec*)")
    return CecCapability(True, str(dev), "CEC messages can be sent; TV support is not verified")


async def _cec(device: str, *args: str) -> tuple[bool, str]:
    try:
        proc = await asyncio.create_subprocess_exec(
            "cec-ctl",
            "-d",
            device,
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
    except OSError as exc:
        return False, str(exc)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=CEC_TIMEOUT)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        return False, "cec-ctl timed out"
    text = out.decode(errors="replace").strip()
    return proc.returncode == 0, text[-300:]


def tx_failure(output: str) -> str | None:
    """Reason code when cec-ctl's output shows the message was not delivered.

    cec-ctl exits 0 even when the display does not acknowledge a message, so the
    transmit status in its output decides.
    """
    low = output.lower()
    if "not acknowledged" in low or "tx, nack" in low or "max retries" in low:
        return "no_ack"
    if "tx, error" in low or "arbitration lost" in low or "timeout" in low:
        return "tx_error"
    return None


async def set_power(cap: CecCapability, on: bool) -> tuple[bool, str, str | None]:
    """Ask the TV (logical address 0) to wake up or go to standby.

    Returns (delivered, detail, reason code when not delivered). "Delivered" means
    the display acknowledged the message, not that it changed state.
    """
    if not cap.available or cap.device is None:
        return False, cap.reason, "unsupported"
    ok, msg = await _cec(cap.device, "--playback", "--osd-name", "EmberOS")
    if not ok:
        return False, f"CEC setup failed: {msg}", "setup_failed"
    if "f.f.f.f" in msg.lower():
        # no CEC physical address in the display's EDID: typical for computer monitors
        return False, "the display reports no HDMI-CEC address", "no_cec_display"
    args = ("--to", "0", "--image-view-on") if on else ("--to", "0", "--standby")
    ok, msg = await _cec(cap.device, *args)
    if not ok:
        return False, msg, "tx_error"
    reason = tx_failure(msg)
    return reason is None, msg, reason
