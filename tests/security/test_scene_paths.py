"""Scene manifests are untrusted input (they will be imported from packages)."""

import os
from pathlib import Path

import pytest

from emberos.scenes.library import SceneLibrary
from emberos.scenes.manifest import VIDEO_EXTS, ManifestError, load_scene, validate_relpath
from tests.conftest import write_scene


@pytest.mark.parametrize(
    "path",
    [
        "../video.mp4",
        "a/../../video.mp4",
        "/etc/passwd.mp4",
        "./video.mp4",
        "video.sh",
        "video.mp4.exe",
        "video",
        "",
        ".hidden.mp4",
        "a\\..\\b.mp4",
        "video.mp4\x00.txt",
        "a" * 200 + ".mp4",
        "~/x.mp4",
        "a/b/c/d/e/f.mp4",
    ],
)
def test_rejects_bad_paths(path: str) -> None:
    with pytest.raises(ManifestError):
        validate_relpath(path, VIDEO_EXTS, "media.video.path")


def test_accepts_subdirectory() -> None:
    assert validate_relpath("media/video.mp4", VIDEO_EXTS, "v") == "media/video.mp4"


def test_symlink_escape_rejected(tmp_path: Path) -> None:
    outside = tmp_path / "secret.mp4"
    outside.write_bytes(b"x")
    d = write_scene(tmp_path / "scenes", "evil", create_files=False)
    os.symlink(outside, d / "video.mp4")
    with pytest.raises(ManifestError, match="outside"):
        load_scene(d)


def test_symlinked_manifest_rejected(tmp_path: Path) -> None:
    real = write_scene(tmp_path, "real")
    d = tmp_path / "scenes" / "link"
    d.mkdir(parents=True)
    os.symlink(real / "scene.json", d / "scene.json")
    with pytest.raises(ManifestError, match="symlink"):
        load_scene(d)


def test_symlinked_scene_directory_ignored(tmp_path: Path) -> None:
    builtin = tmp_path / "b"
    user = tmp_path / "u"
    builtin.mkdir()
    user.mkdir()
    real = write_scene(tmp_path / "elsewhere", "sneaky")
    os.symlink(real, user / "sneaky")
    lib = SceneLibrary(builtin, user)
    lib.refresh()
    assert lib.scenes == {}
