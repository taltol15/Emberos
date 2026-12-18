"""Storage view and clean-up of leftovers (interrupted uploads and imports).

Leftovers are hidden entries in the user scene library (``.<id>.import``, ``.pkg-*.import``
staging directories and ``.<id>.old`` copies kept during a replace) and files in the upload
directory. They belong to the web service only; nothing outside these two directories is
touched and symlinks are removed, never followed.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import stat
from pathlib import Path
from typing import Any


def _size(path: Path) -> int:
    try:
        st = path.lstat()
    except OSError:
        return 0
    if not stat.S_ISDIR(st.st_mode):
        return st.st_size if stat.S_ISREG(st.st_mode) else 0
    total = 0
    for root, _dirs, files in os.walk(path):  # does not follow symlinks
        for f in files:
            with contextlib.suppress(OSError):
                fst = os.lstat(os.path.join(root, f))
                if stat.S_ISREG(fst.st_mode):
                    total += fst.st_size
    return total


def leftovers(library: Path, uploads: Path) -> list[Path]:
    out: list[Path] = []
    with contextlib.suppress(OSError):
        out += sorted(p for p in library.iterdir() if p.name.startswith("."))
    with contextlib.suppress(OSError):
        out += sorted(uploads.iterdir())
    return out


def usage(library: Path, uploads: Path, scenes: list[tuple[str, str, Path]]) -> dict[str, Any]:
    """``scenes``: (id, name, directory) of the user scenes."""
    disk = shutil.disk_usage(library if library.exists() else library.parent)
    sized = sorted(((_size(d), sid, name) for sid, name, d in scenes), reverse=True)
    items = [{"id": sid, "name": name, "bytes": size} for size, sid, name in sized]
    left = leftovers(library, uploads)
    return {
        "total_bytes": disk.total,
        "free_bytes": disk.free,
        "used_bytes": disk.total - disk.free,
        "scenes": items,
        "scenes_bytes": sum(size for size, _sid, _name in sized),
        "leftover_count": len(left),
        "leftover_bytes": sum(_size(p) for p in left),
    }


def remove(path: Path) -> None:
    st = path.lstat()
    if stat.S_ISDIR(st.st_mode):
        shutil.rmtree(path)
    else:
        path.unlink()


def clean(library: Path, uploads: Path) -> tuple[int, int]:
    """Remove all leftovers. Only call while no upload or import runs. Returns (count, bytes)."""
    count = freed = 0
    for p in leftovers(library, uploads):
        size = _size(p)
        try:
            remove(p)
        except OSError:
            continue
        count += 1
        freed += size
    return count, freed
