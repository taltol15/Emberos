"""Background import jobs: uploaded video -> scene, one at a time, with progress and cancel."""

from __future__ import annotations

import asyncio
import logging
import secrets
import subprocess
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..scenes.manifest import ManifestError
from ..tools import import_scene

log = logging.getLogger(__name__)

MAX_KEPT_JOBS = 20


@dataclass
class Job:
    id: str
    scene_id: str
    name: str
    options: import_scene.ImportOptions
    play_when_done: bool
    cleanup: list[Path]
    state: str = "queued"  # queued | running | done | failed | cancelled
    stage: str = "queued"
    progress: float = 0.0
    error: str | None = None
    created: float = field(default_factory=time.time)
    finished: float | None = None
    cancel: threading.Event = field(default_factory=threading.Event)

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "scene_id": self.scene_id,
            "name": self.name,
            "state": self.state,
            "stage": self.stage,
            "progress": round(self.progress, 3),
            "error": self.error,
            "created": round(self.created, 1),
            "finished": round(self.finished, 1) if self.finished else None,
        }


class ImportManager:
    def __init__(self, library_dir: Path, call: Callable[[str, dict[str, Any] | None], Awaitable[Any]]) -> None:
        self.library_dir = library_dir
        self._call = call
        self.jobs: dict[str, Job] = {}
        self._queue: asyncio.Queue[Job] = asyncio.Queue()

    def submit(
        self,
        options: import_scene.ImportOptions,
        name: str,
        play_when_done: bool,
        cleanup: list[Path],
    ) -> Job:
        job = Job(secrets.token_hex(6), options.id, name, options, play_when_done, cleanup)
        self.jobs[job.id] = job
        self._trim()
        self._queue.put_nowait(job)
        return job

    def pending_scene_ids(self) -> set[str]:
        return {j.scene_id for j in self.jobs.values() if j.state in ("queued", "running")}

    def cancel(self, job_id: str) -> Job | None:
        job = self.jobs.get(job_id)
        if job is None:
            return None
        if job.state == "queued":
            job.state = "cancelled"
            job.finished = time.time()
            self._cleanup(job)
        elif job.state == "running":
            job.cancel.set()
        return job

    def _trim(self) -> None:
        done = [j for j in self.jobs.values() if j.state not in ("queued", "running")]
        for j in sorted(done, key=lambda j: j.created)[: max(0, len(self.jobs) - MAX_KEPT_JOBS)]:
            del self.jobs[j.id]

    @staticmethod
    def _cleanup(job: Job) -> None:
        for p in job.cleanup:
            p.unlink(missing_ok=True)

    async def run(self) -> None:
        while True:
            job = await self._queue.get()
            if job.state != "queued":
                continue
            await self._run_job(job)

    async def _run_job(self, job: Job) -> None:
        job.state = "running"
        job.stage = "probe"

        def progress(stage: str, fraction: float) -> None:
            job.stage = stage
            job.progress = fraction

        try:
            await asyncio.to_thread(
                import_scene.run,
                job.options,
                self.library_dir,
                progress=progress,
                cancel=job.cancel,
                say=lambda msg: log.info("job %s: %s", job.id, msg),
            )
        except import_scene.ImportCancelled:
            job.state = "cancelled"
        except import_scene.ImportError_ as exc:
            job.state, job.error = "failed", str(exc)
        except ManifestError as exc:
            job.state, job.error = "failed", f"invalid scene: {exc}"
        except subprocess.CalledProcessError as exc:
            detail = (exc.stderr or "").strip().splitlines()[-1:] if isinstance(exc.stderr, str) else []
            job.state, job.error = "failed", "video conversion failed" + (f": {detail[0]}" if detail else "")
        except Exception as exc:  # never let one job kill the worker
            log.exception("import job %s crashed", job.id)
            job.state, job.error = "failed", f"internal error: {type(exc).__name__}"
        else:
            job.state, job.stage, job.progress = "done", "done", 1.0
        finally:
            job.finished = time.time()
            self._cleanup(job)
        if job.state != "done":
            log.warning("import job %s %s: %s", job.id, job.state, job.error)
            return
        try:
            await self._call("scenes", None)  # player refreshes its library
            if job.play_when_done:
                await self._call("scene", {"id": job.scene_id})
        except Exception as exc:
            log.warning("job %s: scene imported but player not updated: %s", job.id, exc)
