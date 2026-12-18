"""Filesystem layout.

All paths are derived from a single root so tests and development runs can
use a temporary directory instead of the real system (``EMBEROS_ROOT``).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Paths:
    root: Path = Path("/")

    @classmethod
    def from_env(cls) -> Paths:
        return cls(Path(os.environ.get("EMBEROS_ROOT", "/")))

    def _p(self, rel: str) -> Path:
        return self.root / rel

    @property
    def app_dir(self) -> Path:
        return self._p("opt/emberos")

    @property
    def builtin_scenes_dir(self) -> Path:
        return self._p("opt/emberos/scenes")

    @property
    def config_dir(self) -> Path:
        return self._p("etc/emberos")

    @property
    def config_file(self) -> Path:
        return self.config_dir / "emberos.toml"

    @property
    def state_dir(self) -> Path:
        return self._p("var/lib/emberos")

    @property
    def user_scenes_dir(self) -> Path:
        return self.state_dir / "scenes"

    @property
    def backups_dir(self) -> Path:
        return self.state_dir / "backups"

    @property
    def state_file(self) -> Path:
        return self.state_dir / "state.json"

    @property
    def web_state_dir(self) -> Path:
        return self._p("var/lib/emberos-web")

    @property
    def web_db(self) -> Path:
        return self.web_state_dir / "web.db"

    @property
    def upload_dir(self) -> Path:
        return self.web_state_dir / "uploads"

    @property
    def web_runtime_dir(self) -> Path:
        return self._p("run/emberos-web")

    @property
    def helper_socket(self) -> Path:
        return self._p("run/emberos-helper.sock")

    @property
    def runtime_dir(self) -> Path:
        return self._p("run/emberos")

    @property
    def control_socket(self) -> Path:
        return self.runtime_dir / "control.sock"

    @property
    def mpv_socket(self) -> Path:
        return self.runtime_dir / "mpv.sock"

    @property
    def sysfs_drm(self) -> Path:
        return self._p("sys/class/drm")

    @property
    def proc_asound_cards(self) -> Path:
        return self._p("proc/asound/cards")
