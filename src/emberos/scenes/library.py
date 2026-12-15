"""Scene discovery across the built-in and user scene directories."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

from .manifest import MANIFEST_NAME, ManifestError, Scene, load_scene

log = logging.getLogger(__name__)


@dataclass
class SceneLibrary:
    """Read-only view of installed scenes.

    Built-in scenes (``/opt/emberos/scenes``) take precedence: a user scene
    can never shadow a built-in scene with the same id.
    """

    builtin_dir: Path
    user_dir: Path
    scenes: dict[str, Scene] = field(default_factory=dict)
    invalid: dict[str, str] = field(default_factory=dict)

    def refresh(self) -> None:
        scenes: dict[str, Scene] = {}
        invalid: dict[str, str] = {}
        for base in (self.builtin_dir, self.user_dir):
            try:
                entries = sorted(base.iterdir())
            except OSError:
                continue
            for d in entries:
                if d.name.startswith(".") or not d.is_dir() or d.is_symlink():
                    continue
                if not (d / MANIFEST_NAME).exists():
                    continue
                try:
                    scene = load_scene(d)
                except ManifestError as exc:
                    invalid[str(d)] = str(exc)
                    log.warning("ignoring invalid scene %s: %s", d, exc)
                    continue
                if scene.id in scenes:
                    invalid[str(d)] = f"duplicate scene id {scene.id!r}"
                    log.warning("ignoring duplicate scene id %s at %s", scene.id, d)
                    continue
                scenes[scene.id] = scene
        self.scenes = scenes
        self.invalid = invalid

    def get(self, scene_id: str) -> Scene | None:
        return self.scenes.get(scene_id)

    def revalidate(self, scene_id: str) -> Scene | None:
        """Re-load one scene from disk (media may have disappeared, e.g. USB)."""
        scene = self.scenes.get(scene_id)
        if scene is None:
            return None
        try:
            fresh = load_scene(scene.directory)
        except ManifestError as exc:
            log.error("scene %s is no longer playable: %s", scene_id, exc)
            self.scenes.pop(scene_id, None)
            self.invalid[str(scene.directory)] = str(exc)
            return None
        self.scenes[scene_id] = fresh
        return fresh
