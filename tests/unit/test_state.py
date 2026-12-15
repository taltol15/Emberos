import json
from pathlib import Path

from emberos.state import StateStore, UserState


def test_roundtrip_and_write_only_on_change(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "state.json")
    st = UserState(volume=42, muted=True, active_scene="synthetic-fireplace", video_fit="fill")
    assert store.save(st) is True
    assert store.save(st) is False  # unchanged -> no write
    loaded = StateStore(tmp_path / "state.json").load()
    assert loaded == st


def test_corrupt_state_moved_aside(tmp_path: Path) -> None:
    p = tmp_path / "state.json"
    p.write_text("{not json")
    st = StateStore(p, default_volume=33).load()
    assert st == UserState(volume=33)
    assert not p.exists()
    assert list(tmp_path.glob("state.corrupt-*"))


def test_invalid_fields_ignored(tmp_path: Path) -> None:
    p = tmp_path / "state.json"
    p.write_text(
        json.dumps(
            {"version": 1, "state": {"volume": 999, "muted": "yes", "active_scene": "../../etc", "video_fit": "x"}}
        )
    )
    st = StateStore(p, default_volume=50).load()
    assert st == UserState(volume=50)


def test_no_temp_files_left(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "state.json")
    for v in range(5):
        store.save(UserState(volume=v))
    assert [x.name for x in tmp_path.iterdir()] == ["state.json"]
