"""Scene packages: round trip and hostile archives (threat model T-2)."""

from __future__ import annotations

import json
import stat
import zipfile
from pathlib import Path

import pytest

from emberos.scenes.manifest import load_scene
from emberos.scenes.package import PackageError, export_scene, import_package
from tests.conftest import write_scene

BIG = 10 * 2**20


def _scene(tmp_path: Path) -> Path:
    media = {"video": {"path": "video.mp4"}, "preview": "preview.jpg"}
    d = write_scene(tmp_path / "src", "my-fire", video_bytes=b"v" * 5000, extra={"media": media})
    (d / "preview.jpg").write_bytes(b"\xff\xd8jpeg")
    return d


def _pkg(tmp_path: Path, files: dict[str, bytes], manifest: dict | None = None, **zkw: object) -> Path:
    p = tmp_path / "x.emberscene"
    with zipfile.ZipFile(p, "w", **zkw) as zf:  # type: ignore[arg-type]
        if manifest is not None:
            zf.writestr("scene.json", json.dumps(manifest))
        for name, data in files.items():
            zf.writestr(name, data)
    return p


def _manifest(sha: str | None = None, **media: object) -> dict:
    import hashlib

    m = {
        "format": "emberos.scene",
        "format_version": 1,
        "id": "pkg-scene",
        "name": "Package scene",
        "category": "fireplace",
        "media": {"video": {"path": "video.mp4", "sha256": sha or hashlib.sha256(b"video").hexdigest()}, **media},
        "license": {"spdx": "CC0-1.0", "creator": "tests"},
    }
    return m


def test_round_trip(tmp_path: Path) -> None:
    src = load_scene(_scene(tmp_path))
    pkg = export_scene(src, tmp_path / "my-fire.emberscene")
    names = zipfile.ZipFile(pkg).namelist()
    assert sorted(names) == ["preview.jpg", "scene.json", "video.mp4"]
    lib = tmp_path / "lib"
    r = import_package(pkg, lib, set(), max_total=BIG)
    assert r.scene_id == "my-fire" and not r.replaced
    scene = load_scene(lib / "my-fire")
    assert scene.video.sha256 and (lib / "my-fire" / "video.mp4").read_bytes() == b"v" * 5000
    with pytest.raises(PackageError) as e:
        import_package(pkg, lib, set(), max_total=BIG)
    assert e.value.code == "exists"
    assert import_package(pkg, lib, set(), max_total=BIG, replace=True).replaced
    with pytest.raises(PackageError) as e:
        import_package(pkg, lib, {"my-fire"}, max_total=BIG, replace=True)
    assert e.value.code == "builtin_scene"
    assert [p.name for p in lib.iterdir()] == ["my-fire"]  # no staging left behind


@pytest.mark.parametrize(
    ("files", "why"),
    [
        ({"../evil.mp4": b"x"}, "invalid file name"),
        ({"/etc/cron.d/x": b"x"}, "invalid file name"),
        ({"dir\\evil.mp4": b"x"}, "invalid file name"),
        ({"run.sh": b"#!/bin/sh"}, "not allowed"),
        ({"video.mp4": b"video", "other.mp4": b"x"}, "not used by the scene"),
        ({f"f{i}.mp4": b"x" for i in range(20)}, "1-16 files"),
    ],
)
def test_rejects_bad_entries(tmp_path: Path, files: dict[str, bytes], why: str) -> None:
    pkg = _pkg(tmp_path, files, _manifest())
    with pytest.raises(PackageError, match=why):
        import_package(pkg, tmp_path / "lib", set(), max_total=BIG)
    assert not any((tmp_path / "lib").iterdir())


def test_rejects_symlink_entry(tmp_path: Path) -> None:
    p = tmp_path / "x.emberscene"
    with zipfile.ZipFile(p, "w") as zf:
        zf.writestr("scene.json", json.dumps(_manifest()))
        info = zipfile.ZipInfo("video.mp4")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, "/etc/shadow")
    with pytest.raises(PackageError, match="not a regular file"):
        import_package(p, tmp_path / "lib", set(), max_total=BIG)


def test_rejects_zip_bomb_and_size(tmp_path: Path) -> None:
    bomb = _pkg(tmp_path, {"video.mp4": b"\0" * (4 * 2**20)}, _manifest(), compression=zipfile.ZIP_DEFLATED)
    with pytest.raises(PackageError, match="compressed suspiciously"):
        import_package(bomb, tmp_path / "lib", set(), max_total=BIG)
    big = _pkg(tmp_path, {"video.mp4": b"v" * 3000}, _manifest())
    with pytest.raises(PackageError) as e:
        import_package(big, tmp_path / "lib", set(), max_total=1000)
    assert e.value.code == "too_large"


def test_rejects_checksum_problems(tmp_path: Path) -> None:
    tampered = _pkg(tmp_path, {"video.mp4": b"other"}, _manifest())
    with pytest.raises(PackageError, match="checksum mismatch"):
        import_package(tampered, tmp_path / "lib", set(), max_total=BIG)
    m = _manifest()
    del m["media"]["video"]["sha256"]
    missing = _pkg(tmp_path, {"video.mp4": b"video"}, m)
    with pytest.raises(PackageError, match="no sha256"):
        import_package(missing, tmp_path / "lib", set(), max_total=BIG)


def test_rejects_non_zip_and_bad_manifest(tmp_path: Path) -> None:
    p = tmp_path / "x.emberscene"
    p.write_bytes(b"not a zip")
    with pytest.raises(PackageError, match="zip"):
        import_package(p, tmp_path / "lib", set(), max_total=BIG)
    m = _manifest()
    m["media"]["video"]["path"] = "../../video.mp4"
    with pytest.raises(PackageError):
        import_package(_pkg(tmp_path, {"video.mp4": b"video"}, m), tmp_path / "lib", set(), max_total=BIG)
    with pytest.raises(PackageError, match=r"scene\.json is missing"):
        import_package(_pkg(tmp_path, {"video.mp4": b"video"}), tmp_path / "lib", set(), max_total=BIG)
