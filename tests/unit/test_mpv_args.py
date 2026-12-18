from dataclasses import replace
from pathlib import Path

from emberos.config import PlayerConfig, parse_config
from emberos.player.mpv import build_mpv_args


def test_args_contain_safety_and_output_options() -> None:
    cfg = replace(PlayerConfig(), drm_mode="1920x1080@60", extra_args=("--video-sync=display-resample",))
    args = build_mpv_args(
        cfg,
        Path("/run/emberos/mpv.sock"),
        volume=150,
        muted=True,
        drm_device="/dev/dri/card1",
        drm_connector="HDMI-A-1",
        audio_device="alsa/hdmi:CARD=vc4hdmi0,DEV=0",
        max_volume=100,
    )
    assert args[0] == "mpv"
    for expected in (
        "--no-config",
        "--idle=yes",
        "--load-scripts=no",
        "--ytdl=no",
        "--loop-file=inf",
        "--input-ipc-server=/run/emberos/mpv.sock",
        "--vo=gpu",
        "--gpu-context=drm",
        "--drm-device=/dev/dri/card1",
        "--drm-connector=HDMI-A-1",
        "--drm-mode=1920x1080@60",
        "--audio-device=alsa/hdmi:CARD=vc4hdmi0,DEV=0",
        "--volume=100",
        "--mute=yes",
        "--video-sync=display-resample",
        "--keepaspect=yes",
    ):
        assert expected in args, expected


def test_null_output_for_development() -> None:
    cfg = parse_config({"player": {"vo": "null"}}).player
    args = build_mpv_args(
        cfg,
        Path("/tmp/s"),
        volume=10,
        muted=False,
        drm_device="/dev/dri/card1",
        drm_connector=None,
        audio_device="null",
    )
    assert "--vo=null" in args and "--ao=null" in args
    assert not any(a.startswith(("--gpu-context", "--drm-")) for a in args)


def test_fit_modes() -> None:
    for fit, expect in (("fill", "--panscan=1.0"), ("stretch", "--keepaspect=no")):
        args = build_mpv_args(
            replace(PlayerConfig(), video_fit=fit),
            Path("/s"),
            volume=1,
            muted=False,
            drm_device=None,
            drm_connector=None,
            audio_device=None,
        )
        assert expect in args


def _args(cfg: PlayerConfig) -> list[str]:
    return build_mpv_args(
        cfg, Path("/run/x.sock"), volume=50, muted=False, drm_device=None, drm_connector=None, audio_device=None
    )


def test_render_profile() -> None:
    assert "--profile=fast" in _args(PlayerConfig())
    assert not any(a.startswith("--profile") for a in _args(replace(PlayerConfig(), render_profile="none")))
    assert not any(a.startswith("--profile") for a in _args(replace(PlayerConfig(), vo="drm")))
    cfg = parse_config({"player": {"render_profile": "evil"}})
    assert cfg.player.render_profile == "fast" and cfg.errors


def test_overlay_text_cannot_inject_ass_tags() -> None:
    from emberos.player.mpv import overlay_ass

    out = overlay_ass("hi {\\pos(0,0)\\fs200}x\nnext")
    body = out.split("}", 1)[1]
    assert "{" not in body and "}" not in body and "\\fs200" not in body
    assert "\\N" in body
