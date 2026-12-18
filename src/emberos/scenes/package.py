"""Scene packages (``.emberscene``): a zip of one scene directory.

Export writes ``scene.json`` with SHA-256 checksums for every media file and
stores the media uncompressed (video does not compress further).

Import treats the package as hostile (threat model T-2):
- at most ``MAX_ENTRIES`` entries, total and per-file size limits, and a
  compression ratio limit (zip bombs);
- names must be plain relative paths that the manifest format allows; no
  absolute paths, ``..``, backslashes, directories-as-files, symlinks, device
  files or encrypted entries;
- only ``scene.json``, files the manifest references and an optional
  ``LICENSE.txt`` are accepted;
- the manifest is validated, every media file must carry a matching SHA-256,
  and built-in scene ids cannot be shadowed;
- extraction happens in a staging directory next to the library and is moved
  into place with a single rename.
"""

from __future__ import annotations

import contextlib
import json
import secrets
import shutil
import stat
import zipfile
from dataclasses import dataclass
from pathlib import Path

from .manifest import (
    _PATH_RE,
    AUDIO_EXTS,
    IMAGE_EXTS,
    MANIFEST_NAME,
    MAX_MANIFEST_BYTES,
    VIDEO_EXTS,
    ManifestError,
    Scene,
    load_scene,
    sha256_file,
    verify_checksums,
)

PACKAGE_EXT = ".emberscene"
MAX_ENTRIES = 16
MAX_RATIO = 50
EXTRA_FILES = frozenset({"LICENSE.txt"})
ALLOWED_EXTS = VIDEO_EXTS | AUDIO_EXTS | IMAGE_EXTS


class PackageError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ImportResult:
    scene_id: str
    name: str
    replaced: bool


def _referenced(scene: Scene) -> set[str]:
    files = {scene.video.path}
    if scene.audio:
        files.add(scene.audio.path)
    if scene.preview:
        files.add(scene.preview)
    return files


def export_scene(scene: Scene, out: Path) -> Path:
    """Write ``scene`` as a package to ``out`` (atomic)."""
    manifest = json.loads((scene.directory / MANIFEST_NAME).read_text("utf-8"))
    media = manifest.setdefault("media", {})
    for key, mf in (("video", scene.video), ("audio", scene.audio)):
        if mf is not None and isinstance(media.get(key), dict):
            media[key]["sha256"] = sha256_file(scene.directory / mf.path)
    tmp = out.with_name(out.name + ".part")
    try:
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_STORED) as zf:
            zf.writestr(
                zipfile.ZipInfo(MANIFEST_NAME, date_time=(2026, 1, 1, 0, 0, 0)),
                json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
                compress_type=zipfile.ZIP_DEFLATED,
            )
            for rel in sorted(_referenced(scene)):
                zf.write(scene.directory / rel, rel)
            lic = scene.directory / "LICENSE.txt"
            if lic.is_file() and not lic.is_symlink():
                zf.write(lic, "LICENSE.txt")
        tmp.replace(out)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return out


def _check_entries(zf: zipfile.ZipFile, max_total: int) -> list[zipfile.ZipInfo]:
    infos = zf.infolist()
    if not infos or len(infos) > MAX_ENTRIES:
        raise PackageError("bad_package", f"a package holds 1-{MAX_ENTRIES} files")
    total = 0
    seen: set[str] = set()
    files = []
    for info in infos:
        name = info.filename
        if info.is_dir():
            if not _PATH_RE.match(name.rstrip("/")):
                raise PackageError("bad_package", f"invalid directory name {name!r}")
            continue
        if "\\" in name or not (name == MANIFEST_NAME or name in EXTRA_FILES or _PATH_RE.match(name)):
            raise PackageError("bad_package", f"invalid file name {name!r}")
        if name in seen:
            raise PackageError("bad_package", f"duplicate entry {name!r}")
        seen.add(name)
        if info.flag_bits & 0x1:
            raise PackageError("bad_package", "encrypted packages are not supported")
        ftype = stat.S_IFMT((info.external_attr >> 16) & 0xFFFF)
        if ftype and ftype != stat.S_IFREG:  # many tools store permission bits only
            raise PackageError("bad_package", f"{name!r} is not a regular file")
        ext = Path(name).suffix.lower()
        if name != MANIFEST_NAME and name not in EXTRA_FILES and ext not in ALLOWED_EXTS:
            raise PackageError("bad_package", f"file type not allowed: {name!r}")
        if name == MANIFEST_NAME and info.file_size > MAX_MANIFEST_BYTES:
            raise PackageError("bad_package", "scene.json is too large")
        if name in EXTRA_FILES and info.file_size > 256 * 1024:
            raise PackageError("bad_package", f"{name} is too large")
        if info.compress_type != zipfile.ZIP_STORED and info.file_size > MAX_RATIO * max(info.compress_size, 1):
            raise PackageError("bad_package", f"{name!r} is compressed suspiciously well")
        total += info.file_size
        if total > max_total:
            raise PackageError("too_large", "package contents are larger than the limit")
        files.append(info)
    if MANIFEST_NAME not in seen:
        raise PackageError("bad_package", "scene.json is missing")
    return files


def _extract(zf: zipfile.ZipFile, info: zipfile.ZipInfo, staging: Path) -> None:
    dest = staging / info.filename
    if staging.resolve() not in dest.resolve().parents:
        raise PackageError("bad_package", f"invalid path {info.filename!r}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    with zf.open(info) as src, dest.open("xb") as out:
        while chunk := src.read(1024 * 1024):
            written += len(chunk)
            if written > info.file_size:  # the header lied
                raise PackageError("bad_package", f"{info.filename!r} is larger than declared")
            out.write(chunk)


def read_package_manifest(path: Path) -> dict[str, object]:
    """Peek at a package's scene.json (for showing id/name before import)."""
    try:
        with zipfile.ZipFile(path) as zf:
            info = zf.getinfo(MANIFEST_NAME)
            if info.file_size > MAX_MANIFEST_BYTES:
                raise PackageError("bad_package", "scene.json is too large")
            data = json.loads(zf.read(info))
    except (zipfile.BadZipFile, KeyError, ValueError, OSError) as exc:
        raise PackageError("bad_package", "not a scene package") from exc
    if not isinstance(data, dict):
        raise PackageError("bad_package", "invalid scene.json")
    return data


def import_package(
    path: Path,
    library: Path,
    builtin_ids: set[str],
    *,
    max_total: int,
    replace: bool = False,
) -> ImportResult:
    """Validate and install a package into ``library``; returns the scene id."""
    library.mkdir(parents=True, exist_ok=True)
    staging = library / f".pkg-{secrets.token_hex(6)}.import"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(mode=0o770)
    try:
        try:
            with zipfile.ZipFile(path) as zf:
                for info in _check_entries(zf, max_total):
                    _extract(zf, info, staging)
        except zipfile.BadZipFile as exc:
            raise PackageError("bad_package", "not a valid zip file") from exc
        try:
            scene = load_scene(staging)
        except ManifestError as exc:
            raise PackageError("bad_package", f"invalid scene: {exc}") from exc
        for mf in (scene.video, scene.audio):
            if mf is not None and not mf.sha256:
                raise PackageError("bad_package", f"{mf.path} has no sha256 checksum")
        bad = verify_checksums(scene)
        if bad:
            raise PackageError("bad_package", f"checksum mismatch: {', '.join(bad)}")
        extra = {
            str(p.relative_to(staging))
            for p in staging.rglob("*")
            if p.is_file() and p.name != MANIFEST_NAME and p.name not in EXTRA_FILES
        }
        unexpected = extra - _referenced(scene)
        if unexpected:
            raise PackageError("bad_package", f"files not used by the scene: {', '.join(sorted(unexpected))}")
        if scene.id in builtin_ids:
            raise PackageError("builtin_scene", "a built-in scene has this id")
        target = library / scene.id
        replaced = target.exists()
        if replaced and not replace:
            raise PackageError("exists", "a scene with this id already exists")
        for p in staging.rglob("*"):
            with contextlib.suppress(OSError):
                p.chmod(0o770 if p.is_dir() else 0o660)
        if replaced:
            old = library / f".{scene.id}.old"
            shutil.rmtree(old, ignore_errors=True)
            target.rename(old)
            staging.rename(target)
            shutil.rmtree(old, ignore_errors=True)
        else:
            staging.rename(target)
        return ImportResult(scene.id, scene.name, replaced)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
