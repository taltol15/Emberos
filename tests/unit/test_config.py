from pathlib import Path

from emberos.config import Config, load_config, parse_config, validate_mpv_extra_args


def test_defaults_when_missing(tmp_path: Path) -> None:
    cfg = load_config(tmp_path / "missing.toml")
    assert cfg == Config()


def test_invalid_toml_falls_back(tmp_path: Path) -> None:
    p = tmp_path / "c.toml"
    p.write_text("this is [not toml")
    cfg = load_config(p)
    assert cfg.player == Config().player
    assert cfg.errors


def test_valid_values_applied() -> None:
    cfg = parse_config(
        {
            "player": {"hwdec": "v4l2m2m-copy", "video_fit": "fill", "drm_mode": "1920x1080@60"},
            "health": {"freeze_timeout": 20, "max_failures": 3, "require_display": False},
            "scenes": {"default": "my-scene"},
        }
    )
    assert cfg.player.hwdec == "v4l2m2m-copy"
    assert cfg.player.video_fit == "fill"
    assert cfg.player.drm_mode == "1920x1080@60"
    assert cfg.health.freeze_timeout == 20.0
    assert cfg.health.max_failures == 3
    assert cfg.health.require_display is False
    assert cfg.scenes.default == "my-scene"
    assert cfg.errors == ()


def test_invalid_values_rejected_individually() -> None:
    cfg = parse_config(
        {
            "player": {
                "hwdec": "drm; rm -rf /",
                "video_fit": "zoom",
                "vo": 5,
                "drm_device": "/etc/passwd",
                "mpv_binary": "mpv && reboot",
            },
            "scenes": {"default": "../etc"},
            "health": {"freeze_timeout": -1, "max_failures": 0, "require_display": "yes"},
            "audio": {"default_volume": 150},
            "bogus": {},
        }
    )
    d = Config()
    assert cfg.player == d.player
    assert cfg.scenes == d.scenes
    assert cfg.health == d.health
    assert cfg.audio == d.audio
    assert len(cfg.errors) >= 11


def test_extra_args_filter() -> None:
    ok, errs = validate_mpv_extra_args(
        [
            "--video-sync=display-resample",
            "--script=/tmp/x.lua",
            "--no-scripts",
            "--input-ipc-server=/tmp/s",
            "rm -rf",
            3,
            "--include=/etc/shadow",
            "--profile=fast",
        ]
    )
    assert ok == ["--video-sync=display-resample"]
    assert len(errs) == 7
