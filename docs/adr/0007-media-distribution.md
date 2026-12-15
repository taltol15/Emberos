# ADR-0007: Media distribution outside git

## Decision
- No video/audio binaries in git history (`.gitignore` enforces common extensions).
- Built-in synthetic scenes are generated reproducibly by `emberos.tools.gen_scenes`.
- Production scenes (real footage) are distributed as GitHub Release assets
  (`emberos-scenes-<name>-<ver>.emberscene` + SHA-256) and are pre-installed in the image,
  so the device works offline after flashing.
- Every distributed media file has an entry in `media/manifests/media-licenses.json`.
