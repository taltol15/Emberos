import json
from pathlib import Path

import pytest

from emberos.scenes.library import SceneLibrary
from emberos.scenes.manifest import ManifestError, load_scene, sha256_file, verify_checksums
from tests.conftest import write_scene


def test_valid_scene(tmp_path: Path) -> None:
    d = write_scene(
        tmp_path,
        "cozy-fire",
        extra={
            "tags": ["fire"],
            "synthetic": False,
            "playback": {"default_volume": 40},
            "translations": {"he": {"name": "אח"}},
        },
    )
    s = load_scene(d)
    assert s.id == "cozy-fire"
    assert s.video_path == d / "video.mp4"
    assert s.default_volume == 40
    assert s.translations["he"]["name"] == "אח"


@pytest.mark.parametrize(
    "patch,err",
    [
        ({"format_version": 2}, "format_version"),
        ({"format": "other"}, "format"),
        ({"id": "Bad_ID"}, "scene id"),
        ({"category": "nope"}, "category"),
        ({"license": {"spdx": "CC0-1.0"}}, "creator"),
        ({"license": {"spdx": "not a licence!", "creator": "x"}}, "spdx"),
        ({"license": {"spdx": "CC0-1.0", "creator": "x", "source_url": "javascript:alert(1)"}}, "source_url"),
        ({"tags": ["UPPER"]}, "tags"),
        ({"playback": {"loop": "yes"}}, "booleans"),
        ({"playback": {"default_volume": 101}}, "range"),
        ({"name": "x\u0007"}, "control"),
    ],
)
def test_invalid_manifests(tmp_path: Path, patch: dict, err: str) -> None:
    d = write_scene(tmp_path, "s1", extra=patch)
    with pytest.raises(ManifestError, match=err):
        load_scene(d)


def test_missing_media_file(tmp_path: Path) -> None:
    d = write_scene(tmp_path, "s1", create_files=False)
    with pytest.raises(ManifestError, match="missing"):
        load_scene(d)


def test_not_json_and_oversized(tmp_path: Path) -> None:
    d = tmp_path / "s1"
    d.mkdir()
    (d / "scene.json").write_text("{")
    with pytest.raises(ManifestError, match="JSON"):
        load_scene(d)
    (d / "scene.json").write_text(" " * 70000)
    with pytest.raises(ManifestError, match="too large"):
        load_scene(d)


def test_checksums(tmp_path: Path) -> None:
    d = write_scene(tmp_path, "s1", video_bytes=b"abc")
    good = sha256_file(d / "video.mp4")
    m = json.loads((d / "scene.json").read_text())
    m["media"]["video"]["sha256"] = good
    (d / "scene.json").write_text(json.dumps(m))
    assert verify_checksums(load_scene(d)) == []
    (d / "video.mp4").write_bytes(b"tampered")
    assert verify_checksums(load_scene(d)) == ["video.mp4: checksum mismatch"]


def test_library_precedence_and_invalid(scene_dirs: tuple[Path, Path]) -> None:
    builtin, user = scene_dirs
    write_scene(builtin, "emberos-fallback")
    write_scene(user, "my-scene")
    write_scene(user / "dup", "emberos-fallback")  # nested dir is not scanned
    dup = write_scene(user, "emberos-fallback-copy")
    m = json.loads((dup / "scene.json").read_text())
    m["id"] = "emberos-fallback"
    (dup / "scene.json").write_text(json.dumps(m))
    write_scene(user, "broken", extra={"category": "bad"})
    lib = SceneLibrary(builtin, user)
    lib.refresh()
    assert set(lib.scenes) == {"emberos-fallback", "my-scene"}
    assert lib.scenes["emberos-fallback"].directory.parent == builtin
    assert len(lib.invalid) == 2


def test_revalidate_detects_removed_media(scene_dirs: tuple[Path, Path]) -> None:
    builtin, user = scene_dirs
    d = write_scene(user, "usb-scene")
    lib = SceneLibrary(builtin, user)
    lib.refresh()
    assert lib.revalidate("usb-scene") is not None
    (d / "video.mp4").unlink()
    assert lib.revalidate("usb-scene") is None
    assert lib.get("usb-scene") is None
