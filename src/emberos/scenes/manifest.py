"""Scene manifest format, version 1.

A scene is a directory containing ``scene.json`` and its media files. The
manifest is data only. See docs/architecture/scene-format.md.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from ..config import SCENE_ID_RE

MANIFEST_NAME = "scene.json"
FORMAT = "emberos.scene"
FORMAT_VERSION = 1
MAX_MANIFEST_BYTES = 64 * 1024

CATEGORIES = (
    "fireplace",
    "rain",
    "snow",
    "winter-cabin",
    "ocean",
    "aquarium",
    "forest",
    "waterfall",
    "mountain",
    "space",
    "abstract",
    "test",
    "user",
)

VIDEO_EXTS = frozenset({".mp4", ".mkv", ".mov", ".m4v", ".webm"})
AUDIO_EXTS = frozenset({".m4a", ".aac", ".flac", ".ogg", ".opus", ".wav", ".mp3"})
IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".webp"})

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_LANG_RE = re.compile(r"^[a-z]{2}(-[A-Z]{2})?$")
_TAG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
_SPDX_RE = re.compile(r"^[A-Za-z0-9.+-]{1,64}$|^LicenseRef-[A-Za-z0-9.-]{1,64}$")
_PATH_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}(/[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}){0,3}$")


class ManifestError(ValueError):
    pass


@dataclass(frozen=True)
class MediaFile:
    path: str
    sha256: str | None = None
    codec: str | None = None
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    duration: float | None = None


@dataclass(frozen=True)
class License:
    spdx: str
    creator: str
    source_url: str | None = None
    attribution: str | None = None


@dataclass(frozen=True)
class Scene:
    id: str
    name: str
    description: str
    category: str
    video: MediaFile
    license: License
    directory: Path
    audio: MediaFile | None = None
    preview: str | None = None
    video_audio: bool = True
    default_volume: int | None = None
    loop: bool = True
    synthetic: bool = False
    tags: tuple[str, ...] = ()
    translations: dict[str, dict[str, str]] = field(default_factory=dict)

    @property
    def video_path(self) -> Path:
        return self.directory / self.video.path

    @property
    def audio_path(self) -> Path | None:
        return self.directory / self.audio.path if self.audio else None

    def summary(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "category": self.category,
            "synthetic": self.synthetic,
            "license": self.license.spdx,
            "creator": self.license.creator,
        }


def _str(d: dict[str, Any], key: str, *, required: bool = True, max_len: int = 200) -> str | None:
    v = d.get(key)
    if v is None:
        if required:
            raise ManifestError(f"missing required field '{key}'")
        return None
    if not isinstance(v, str) or not v.strip() or len(v) > max_len:
        raise ManifestError(f"field '{key}' must be a non-empty string of at most {max_len} chars")
    if any(ord(c) < 32 for c in v):
        raise ManifestError(f"field '{key}' contains control characters")
    return v


def validate_relpath(rel: Any, allowed_exts: frozenset[str], what: str) -> str:
    """Validate a manifest-relative media path (no traversal, no absolute)."""
    if not isinstance(rel, str) or not _PATH_RE.match(rel):
        raise ManifestError(f"{what}: invalid path {rel!r}")
    p = PurePosixPath(rel)
    if p.is_absolute() or any(part in ("..", ".") for part in p.parts):
        raise ManifestError(f"{what}: path traversal is not allowed: {rel!r}")
    if p.suffix.lower() not in allowed_exts:
        raise ManifestError(f"{what}: file type {p.suffix!r} is not allowed")
    return rel


def ensure_inside(directory: Path, rel: str, what: str) -> Path:
    """Resolve rel inside directory, rejecting symlinks that escape it."""
    base = directory.resolve()
    target = (directory / rel).resolve()
    if base != target and base not in target.parents:
        raise ManifestError(f"{what}: resolves outside the scene directory")
    return target


def _num(d: dict[str, Any], key: str, kind: type, lo: float, hi: float) -> Any:
    v = d.get(key)
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ManifestError(f"'{key}' must be a number")
    if kind is int and not isinstance(v, int):
        raise ManifestError(f"'{key}' must be an integer")
    if not lo <= v <= hi:
        raise ManifestError(f"'{key}' out of range")
    return kind(v)


def _media(d: Any, exts: frozenset[str], what: str) -> MediaFile:
    if not isinstance(d, dict):
        raise ManifestError(f"{what} must be an object")
    sha = d.get("sha256")
    if sha is not None and (not isinstance(sha, str) or not _SHA256_RE.match(sha)):
        raise ManifestError(f"{what}.sha256 must be 64 lowercase hex characters")
    codec = d.get("codec")
    if codec is not None and (not isinstance(codec, str) or not re.match(r"^[a-z0-9_]{1,16}$", codec)):
        raise ManifestError(f"{what}.codec invalid")
    return MediaFile(
        path=validate_relpath(d.get("path"), exts, f"{what}.path"),
        sha256=sha,
        codec=codec,
        width=_num(d, "width", int, 16, 8192),
        height=_num(d, "height", int, 16, 8192),
        fps=_num(d, "fps", float, 1, 240),
        duration=_num(d, "duration", float, 0.1, 86400),
    )


def parse_manifest(raw: Any, directory: Path) -> Scene:
    if not isinstance(raw, dict):
        raise ManifestError("manifest must be a JSON object")
    if raw.get("format") != FORMAT:
        raise ManifestError(f"'format' must be {FORMAT!r}")
    if raw.get("format_version") != FORMAT_VERSION:
        raise ManifestError(f"unsupported format_version {raw.get('format_version')!r}")
    scene_id = raw.get("id")
    if not isinstance(scene_id, str) or not SCENE_ID_RE.match(scene_id):
        raise ManifestError(f"invalid scene id {scene_id!r}")
    category = raw.get("category")
    if category not in CATEGORIES:
        raise ManifestError(f"unknown category {category!r}")

    media = raw.get("media")
    if not isinstance(media, dict):
        raise ManifestError("missing 'media' object")
    video = _media(media.get("video"), VIDEO_EXTS, "media.video")
    audio = _media(media["audio"], AUDIO_EXTS, "media.audio") if media.get("audio") is not None else None
    preview = media.get("preview")
    if preview is not None:
        preview = validate_relpath(preview, IMAGE_EXTS, "media.preview")

    playback = raw.get("playback", {})
    if not isinstance(playback, dict):
        raise ManifestError("'playback' must be an object")
    video_audio = playback.get("video_audio", True)
    loop = playback.get("loop", True)
    if not isinstance(video_audio, bool) or not isinstance(loop, bool):
        raise ManifestError("playback.video_audio and playback.loop must be booleans")
    default_volume = _num(playback, "default_volume", int, 0, 100)

    lic = raw.get("license")
    if not isinstance(lic, dict):
        raise ManifestError("missing 'license' object")
    spdx = _str(lic, "spdx", max_len=80)
    assert spdx is not None
    if not _SPDX_RE.match(spdx):
        raise ManifestError("license.spdx must be an SPDX identifier or LicenseRef-*")
    source_url = _str(lic, "source_url", required=False, max_len=500)
    if source_url is not None and not re.match(r"^https?://[^\s]+$", source_url):
        raise ManifestError("license.source_url must be an http(s) URL")
    license_ = License(
        spdx=spdx,
        creator=_str(lic, "creator") or "",
        source_url=source_url,
        attribution=_str(lic, "attribution", required=False, max_len=1000),
    )

    tags = raw.get("tags", [])
    if not isinstance(tags, list) or len(tags) > 16 or not all(isinstance(t, str) and _TAG_RE.match(t) for t in tags):
        raise ManifestError("'tags' must be a list of at most 16 short lowercase tags")

    translations: dict[str, dict[str, str]] = {}
    tr = raw.get("translations", {})
    if not isinstance(tr, dict) or len(tr) > 32:
        raise ManifestError("'translations' must be an object")
    for lang, entry in tr.items():
        if not _LANG_RE.match(lang) or not isinstance(entry, dict):
            raise ManifestError(f"invalid translation entry {lang!r}")
        translations[lang] = {
            k: v for k in ("name", "description") if (v := _str(entry, k, required=False, max_len=1000)) is not None
        }

    synthetic = raw.get("synthetic", False)
    if not isinstance(synthetic, bool):
        raise ManifestError("'synthetic' must be a boolean")

    return Scene(
        id=scene_id,
        name=_str(raw, "name", max_len=80) or "",
        description=_str(raw, "description", required=False, max_len=1000) or "",
        category=category,
        video=video,
        audio=audio,
        preview=preview,
        video_audio=video_audio,
        loop=loop,
        default_volume=default_volume,
        license=license_,
        directory=directory,
        synthetic=synthetic,
        tags=tuple(tags),
        translations=translations,
    )


def load_scene(directory: Path, *, check_files: bool = True) -> Scene:
    """Load and validate the scene stored in ``directory``."""
    mpath = directory / MANIFEST_NAME
    if mpath.is_symlink():
        raise ManifestError("scene.json must not be a symlink")
    try:
        with mpath.open("rb") as fh:
            data = fh.read(MAX_MANIFEST_BYTES + 1)
    except OSError as exc:
        raise ManifestError(f"cannot read manifest: {exc}") from exc
    if len(data) > MAX_MANIFEST_BYTES:
        raise ManifestError("manifest is too large")
    try:
        raw = json.loads(data)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ManifestError(f"manifest is not valid JSON: {exc}") from exc
    scene = parse_manifest(raw, directory)
    if check_files:
        for what, rel in (
            ("media.video", scene.video.path),
            ("media.audio", scene.audio.path if scene.audio else None),
            ("media.preview", scene.preview),
        ):
            if rel is None:
                continue
            target = ensure_inside(directory, rel, what)
            if not target.is_file():
                raise ManifestError(f"{what}: file {rel!r} is missing")
    return scene


def sha256_file(path: Path, chunk: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while block := fh.read(chunk):
            h.update(block)
    return h.hexdigest()


def verify_checksums(scene: Scene) -> list[str]:
    """Return a list of checksum problems (empty when all declared sums match)."""
    problems = []
    for mf in (scene.video, scene.audio):
        if mf is None or mf.sha256 is None:
            continue
        actual = sha256_file(ensure_inside(scene.directory, mf.path, "media"))
        if actual != mf.sha256:
            problems.append(f"{mf.path}: checksum mismatch")
    return problems
