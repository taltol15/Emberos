"""Configuration loading and validation.

The configuration file is ``/etc/emberos/emberos.toml``. It is owned by root
and read-only for the player service. An invalid or missing configuration
must never prevent playback: every invalid value is reported and replaced by
its safe default.
"""

from __future__ import annotations

import ipaddress
import logging
import re
import tomllib
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

VIDEO_FITS = ("fit", "fill", "stretch")
SCENE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")
_HWDEC_RE = re.compile(r"^[a-z0-9-]+(,[a-z0-9-]+)*$")
_DRM_MODE_RE = re.compile(r"^(preferred|highest|\d{3,4}x\d{3,4}(@\d{2,3}(\.\d+)?)?)$")
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_.:,=/+-]{1,128}$")

# mpv options that must never be set from configuration because they would
# change the security boundary (load code, move the IPC socket, read other
# configuration files) or break supervision.
_FORBIDDEN_MPV_OPTIONS = frozenset(
    {
        "script",
        "scripts",
        "scripts-append",
        "load-scripts",
        "include",
        "config",
        "config-dir",
        "input-ipc-server",
        "input-ipc-client",
        "input-conf",
        "use-filedir-conf",
        "profile",
        "idle",
        "log-file",
        "dump-stats",
        "stream-record",
        "record-file",
        "screenshot-directory",
        "watch-later-directory",
        "save-position-on-quit",
        "ytdl",
        "ytdl-raw-options",
        "script-opts",
        "lavfi-complex",
        "af",
        "vf",
        "glsl-shaders",
        "glsl-shader",
    }
)
_MPV_OPTION_RE = re.compile(r"^--([a-z0-9][a-z0-9-]*)(=[A-Za-z0-9_.:,/+@-]{0,128})?$")


_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
_HOSTNAME_RE = re.compile(rf"^(?=.{{1,253}}$){_LABEL}(?:\.{_LABEL})*$")


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class PlayerConfig:
    backend: str = "mpv"
    mpv_binary: str = "mpv"
    vo: str = "gpu"
    gpu_context: str = "drm"
    # Ordered candidate list, measured on a Raspberry Pi 4 (docs/benchmarks/results):
    # zero-copy v4l2m2m for H.264, drm (v4l2-request) for HEVC, then copy/auto fallbacks.
    hwdec: str = "v4l2m2m,drm,v4l2m2m-copy,auto-safe"
    # mpv built-in render profile for vo=gpu/gpu-next. "fast" removed the VO frame
    # drops measured with the default renderer on a Raspberry Pi 4; "none" disables it.
    render_profile: str = "fast"
    drm_device: str = "auto"
    drm_connector: str = "auto"
    drm_mode: str = "preferred"
    audio_device: str = "auto"
    video_fit: str = "fit"
    demuxer_max_mib: int = 64
    extra_args: tuple[str, ...] = ()


@dataclass(frozen=True)
class ScenesConfig:
    default: str = "synthetic-fireplace"
    fallback: str = "emberos-fallback"


@dataclass(frozen=True)
class HealthConfig:
    check_interval: float = 2.0
    startup_grace: float = 15.0
    freeze_timeout: float = 12.0
    ipc_timeout: float = 5.0
    max_failures: int = 4
    failure_window: float = 180.0
    backoff_initial: float = 1.0
    backoff_max: float = 60.0
    stable_after: float = 30.0
    fallback_retry_after: float = 900.0
    require_display: bool = True


@dataclass(frozen=True)
class AudioConfig:
    default_volume: int = 60
    max_volume: int = 100


@dataclass(frozen=True)
class WebConfig:
    # "all" = every interface (the systemd unit still only accepts private/link-local
    # client addresses), "localhost", or one IP address.
    bind: str = "all"
    port: int = 80
    # HTTPS with the device's own certificate authority (ADR-0011); 0 turns it off.
    https_port: int = 443
    # Send browsers that open the http:// address to https:// (only once the CA is installed
    # on every device that uses the page).
    redirect_http: bool = False
    # Open a setup Wi-Fi network when the device has been offline this long (seconds).
    setup_wifi: bool = True
    setup_wifi_after: int = 90
    max_upload_mib: int = 4096
    min_free_mib: int = 1024
    session_days: int = 14
    # Extra host names the UI may be reached under (DNS-rebinding allowlist).
    extra_hosts: tuple[str, ...] = ()


@dataclass(frozen=True)
class Config:
    player: PlayerConfig = field(default_factory=PlayerConfig)
    scenes: ScenesConfig = field(default_factory=ScenesConfig)
    health: HealthConfig = field(default_factory=HealthConfig)
    audio: AudioConfig = field(default_factory=AudioConfig)
    web: WebConfig = field(default_factory=WebConfig)
    errors: tuple[str, ...] = ()


def validate_mpv_extra_args(args: list[Any]) -> tuple[list[str], list[str]]:
    """Return (accepted, errors) for user supplied extra mpv options."""
    accepted: list[str] = []
    errors: list[str] = []
    for arg in args:
        if not isinstance(arg, str):
            errors.append(f"player.extra_args: non-string entry {arg!r} ignored")
            continue
        m = _MPV_OPTION_RE.match(arg)
        if not m:
            errors.append(f"player.extra_args: malformed option {arg!r} ignored")
            continue
        name = m.group(1)
        base = name[3:] if name.startswith("no-") else name
        if base in _FORBIDDEN_MPV_OPTIONS:
            errors.append(f"player.extra_args: option --{name} is not allowed")
            continue
        accepted.append(arg)
    return accepted, errors


def _check(section: str, key: str, value: Any, default: Any, errors: list[str]) -> Any:
    """Validate a single value against the type of its default and rules."""
    name = f"{section}.{key}"
    expected = type(default)
    if expected is float and isinstance(value, int) and not isinstance(value, bool):
        value = float(value)
    if expected is tuple:
        if not isinstance(value, list):
            errors.append(f"{name}: expected a list")
            return default
        if name == "web.extra_hosts":
            hosts = [h.lower() for h in value if isinstance(h, str) and _HOSTNAME_RE.match(h)]
            if len(hosts) != len(value) or len(hosts) > 16:
                errors.append(f"{name}: invalid host names ignored")
            return tuple(hosts[:16])
        accepted, errs = validate_mpv_extra_args(value)
        errors.extend(errs)
        return tuple(accepted)
    if not isinstance(value, expected) or (expected is not bool and isinstance(value, bool)):
        errors.append(f"{name}: expected {expected.__name__}, got {type(value).__name__}")
        return default

    rules: dict[str, Any] = {
        "player.backend": lambda v: v in ("mpv", "fake"),
        "player.mpv_binary": lambda v: re.match(r"^(/[A-Za-z0-9_./-]+|mpv)$", v),
        "player.vo": lambda v: v in ("gpu", "gpu-next", "drm", "null"),
        "player.gpu_context": lambda v: v in ("drm", "auto"),
        "player.render_profile": lambda v: v in ("fast", "none"),
        "player.hwdec": lambda v: _HWDEC_RE.match(v),
        "player.drm_device": lambda v: v == "auto" or re.match(r"^/dev/dri/card\d{1,2}$", v),
        "player.drm_connector": lambda v: v == "auto" or re.match(r"^[A-Za-z0-9-]{1,32}$", v),
        "player.drm_mode": lambda v: _DRM_MODE_RE.match(v),
        "player.audio_device": lambda v: v in ("auto", "null") or _TOKEN_RE.match(v),
        "player.video_fit": lambda v: v in VIDEO_FITS,
        "player.demuxer_max_mib": lambda v: 8 <= v <= 512,
        "scenes.default": lambda v: SCENE_ID_RE.match(v),
        "scenes.fallback": lambda v: SCENE_ID_RE.match(v),
        "audio.default_volume": lambda v: 0 <= v <= 100,
        "audio.max_volume": lambda v: 1 <= v <= 100,
        "web.bind": lambda v: v in ("all", "localhost") or _is_ip(v),
        "web.port": lambda v: 1 <= v <= 65535,
        "web.https_port": lambda v: 0 <= v <= 65535,
        "web.setup_wifi_after": lambda v: 30 <= v <= 3600,
        "web.max_upload_mib": lambda v: 16 <= v <= 65536,
        "web.min_free_mib": lambda v: 100 <= v <= 65536,
        "web.session_days": lambda v: 1 <= v <= 365,
    }
    rule = rules.get(name)
    if rule is not None and not rule(value):
        errors.append(f"{name}: invalid value {value!r}")
        return default
    if isinstance(value, float) and not (0 < value <= 86400):
        errors.append(f"{name}: out of range {value!r}")
        return default
    if section == "health" and isinstance(value, int) and not isinstance(value, bool):
        if not 1 <= value <= 100:
            errors.append(f"{name}: out of range {value!r}")
            return default
    return value


def _section(raw: dict[str, Any], name: str, default: Any, errors: list[str]) -> Any:
    data = raw.get(name, {})
    if not isinstance(data, dict):
        errors.append(f"{name}: expected a table")
        return default
    known = {f.name for f in fields(default)}
    for key in data:
        if key not in known:
            errors.append(f"{name}.{key}: unknown key ignored")
    values = {key: _check(name, key, data[key], getattr(default, key), errors) for key in known if key in data}
    return replace(default, **values)


def parse_config(raw: dict[str, Any]) -> Config:
    errors: list[str] = []
    for key in raw:
        if key not in ("player", "scenes", "health", "audio", "web"):
            errors.append(f"{key}: unknown section ignored")
    cfg = Config(
        player=_section(raw, "player", PlayerConfig(), errors),
        scenes=_section(raw, "scenes", ScenesConfig(), errors),
        health=_section(raw, "health", HealthConfig(), errors),
        audio=_section(raw, "audio", AudioConfig(), errors),
        web=_section(raw, "web", WebConfig(), errors),
    )
    return replace(cfg, errors=tuple(errors))


def load_config(path: Path) -> Config:
    """Load configuration; never raises for content problems."""
    try:
        with path.open("rb") as fh:
            raw = tomllib.load(fh)
    except FileNotFoundError:
        log.info("no configuration file at %s, using defaults", path)
        return Config()
    except (OSError, tomllib.TOMLDecodeError) as exc:
        log.error("cannot read configuration %s: %s; using defaults", path, exc)
        return Config(errors=(f"unreadable configuration: {exc}",))
    cfg = parse_config(raw)
    for err in cfg.errors:
        log.warning("config: %s", err)
    return cfg
