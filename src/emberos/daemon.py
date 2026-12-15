"""emberos-playerd: the supervised playback service.

Run by systemd (``emberos-player.service``) as the unprivileged ``emberos``
user. For development: ``EMBEROS_ROOT=/tmp/x python -m emberos.daemon``.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys
from dataclasses import replace

from . import __version__
from .config import Config, load_config
from .control import ControlServer
from .display import Connector, hdmi_alsa_device, list_connectors
from .paths import Paths
from .player.base import PlayerBackend
from .player.fake import FakeBackend
from .player.mpv import MpvBackend, build_mpv_args
from .scenes.library import SceneLibrary
from .state import StateStore, UserState
from .supervisor import Supervisor
from .systemd import notify

log = logging.getLogger("emberos")


def make_backend_factory(cfg: Config, paths: Paths):  # type: ignore[no-untyped-def]
    def factory(output: Connector | None, user: UserState) -> PlayerBackend:
        if cfg.player.backend == "fake":
            return FakeBackend()
        pc = cfg.player
        if user.video_fit:
            pc = replace(pc, video_fit=user.video_fit)
        drm_device = pc.drm_device if pc.drm_device != "auto" else (output.device if output else None)
        connector = pc.drm_connector if pc.drm_connector != "auto" else (output.name if output else None)
        audio = pc.audio_device
        if audio == "auto":
            audio = hdmi_alsa_device(output, paths.proc_asound_cards) or ""
        args = build_mpv_args(
            pc,
            paths.mpv_socket,
            volume=user.volume,
            muted=user.muted,
            drm_device=drm_device,
            drm_connector=connector,
            audio_device=audio or None,
            max_volume=cfg.audio.max_volume,
        )
        return MpvBackend(args, paths.mpv_socket, ipc_timeout=cfg.health.ipc_timeout)

    return factory


async def amain(paths: Paths) -> int:
    cfg = load_config(paths.config_file)
    library = SceneLibrary(paths.builtin_scenes_dir, paths.user_scenes_dir)
    store = StateStore(paths.state_file, cfg.audio.default_volume)
    sup = Supervisor(
        cfg,
        library,
        store,
        make_backend_factory(cfg, paths),
        lambda: list_connectors(paths.sysfs_drm),
        notify=notify,
    )
    for err in cfg.errors:
        sup.warnings.add("config_errors")
        sup._event("config", err)
    server = ControlServer(sup, paths.control_socket)
    await server.start()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, sup.request_stop)
    try:
        await sup.run()
    finally:
        notify("STOPPING=1")
        await server.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="emberos-playerd", description="EmberOS playback service")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--debug", action="store_true")
    ns = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if ns.debug else logging.INFO,
        format="%(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    return asyncio.run(amain(Paths.from_env()))


if __name__ == "__main__":
    sys.exit(main())
