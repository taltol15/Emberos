"""Leftover clean-up stays inside its two directories and never follows symlinks."""

from __future__ import annotations

from pathlib import Path

from emberos.web import storage


def test_usage_and_clean(tmp_path: Path) -> None:
    lib, up, outside = tmp_path / "lib", tmp_path / "up", tmp_path / "outside"
    for d in (lib, up, outside):
        d.mkdir()
    keep = lib / "my-fire"
    keep.mkdir()
    (keep / "video.mp4").write_bytes(b"v" * 3000)
    (lib / ".my-fire.import").mkdir()
    (lib / ".my-fire.import" / "part.mp4").write_bytes(b"x" * 1000)
    (lib / ".pkg-abc.import").mkdir()
    (lib / ".old-scene.old").mkdir()
    (up / "a1b2.part").write_bytes(b"u" * 500)
    precious = outside / "precious.txt"
    precious.write_text("keep me")
    (lib / ".evil-link").symlink_to(outside, target_is_directory=True)
    (up / "evil-file-link").symlink_to(precious)

    u = storage.usage(lib, up, [("my-fire", "My fire", keep)])
    assert u["scenes"] == [{"id": "my-fire", "name": "My fire", "bytes": 3000}]
    assert u["leftover_count"] == 6 and u["leftover_bytes"] == 1500
    assert u["total_bytes"] >= u["free_bytes"] > 0

    count, freed = storage.clean(lib, up)
    assert count == 6 and freed == 1500
    assert [p.name for p in lib.iterdir()] == ["my-fire"] and not list(up.iterdir())
    assert precious.read_text() == "keep me" and outside.exists()
    assert (keep / "video.mp4").exists()


def test_missing_directories(tmp_path: Path) -> None:
    assert storage.clean(tmp_path / "nope", tmp_path / "nope2") == (0, 0)
