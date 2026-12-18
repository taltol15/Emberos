# Scene format, version 1

A scene is a directory containing `scene.json` plus its media. Scenes are
**data only**. The format is validated by `src/emberos/scenes/manifest.py`;
anything not described here is rejected or ignored.

```json
{
  "format": "emberos.scene",
  "format_version": 1,
  "id": "cozy-fireplace",
  "name": "Cozy fireplace",
  "description": "Oak logs with natural crackle.",
  "category": "fireplace",
  "synthetic": false,
  "tags": ["fire", "warm"],
  "media": {
    "video": {
      "path": "video.mp4",
      "sha256": "<64 hex>",
      "codec": "h264", "width": 1920, "height": 1080, "fps": 30, "duration": 300
    },
    "audio": { "path": "crackle.flac", "sha256": "<64 hex>" },
    "preview": "preview.jpg"
  },
  "playback": { "loop": true, "video_audio": true, "default_volume": 60 },
  "license": {
    "spdx": "CC-BY-4.0",
    "creator": "Jane Doe",
    "source_url": "https://example.org/original",
    "attribution": "\"Cozy fireplace\" by Jane Doe, CC BY 4.0"
  },
  "translations": { "he": { "name": "אח חמים", "description": "..." } }
}
```

## Fields
| Field | Required | Rules |
|---|---|---|
| `format` / `format_version` | yes | `emberos.scene` / `1` |
| `id` | yes | `^[a-z0-9][a-z0-9-]{1,63}$`, unique; built-in ids cannot be shadowed |
| `name` | yes | ≤ 80 chars, no control characters |
| `description` | no | ≤ 1000 chars |
| `category` | yes | fireplace, rain, snow, winter-cabin, ocean, aquarium, forest, waterfall, mountain, space, abstract, test, user |
| `synthetic` | no | `true` marks generated test content (UI shows it) |
| `tags` | no | ≤ 16, `^[a-z0-9][a-z0-9-]{0,31}$` |
| `media.video.path` | yes | relative POSIX path, ≤ 4 levels, no `.`/`..`, extensions mp4 mkv mov m4v webm |
| `media.audio.path` | no | m4a aac flac ogg opus wav mp3. Replaces the video's audio track |
| `media.preview` | no | jpg jpeg png webp |
| `sha256` | no (yes for packages) | lowercase hex; `verify_checksums()` |
| `playback.loop` / `video_audio` | no | booleans (default true) |
| `playback.default_volume` | no | 0-100 |
| `license.spdx` | yes | SPDX id or `LicenseRef-*` |
| `license.creator` | yes | attribution owner |
| `license.source_url` | no | http(s) only |
| `translations.<lang>` | no | `name`, `description` per BCP-47-like code (`he`, `en-US`) |

## Security rules (enforced)
- Manifest ≤ 64 KiB, must not be a symlink; scene directories that are symlinks are ignored.
- Every referenced file must resolve inside the scene directory (symlink escapes rejected).
- File-type allowlist by extension; Phase 2 adds content sniffing (ffprobe in a sandbox).

## Scene packages (`.emberscene`, Phase 3)
Implemented in `src/emberos/scenes/package.py`; tests in `tests/security/test_scene_package.py`.

A package is a ZIP archive (stored, not compressed: the media is already compressed) with the
files at the archive root:

```
scene.json      the manifest; video and audio entries carry sha256
video.mp4       every file the manifest references, under the same relative path
audio.flac      (optional)
preview.jpg     (optional)
LICENSE.txt     (optional, the only file the manifest does not reference)
```

Export (`GET /api/v1/scenes/{id}/package`) writes the manifest with `sha256` added for the
video and audio, so a package can always be verified.

Import rules (all enforced before anything reaches the scene library):
- at most 16 entries; names are relative POSIX paths of safe characters, no `..`, no
  absolute paths, no backslashes, no duplicates, no encrypted entries;
- regular files only (symlinks, devices and directories in the archive are refused);
- file extensions from the scene allowlist, plus `scene.json` and `LICENSE.txt`;
- total uncompressed size within the upload limit, manifest ≤ 64 KiB, compression ratio
  ≤ 50 (zip bomb defence), and each entry is cut off at its declared size while extracting;
- extraction into a staging directory inside the scene library (same filesystem), then
  manifest validation, mandatory `sha256` for video and audio with verification, and no
  file the manifest does not reference;
- a package cannot use the ID of a built-in scene; an existing user scene is replaced only on
  request (`?replace=1`), by an atomic rename;
- the web service then probes the video with `ffprobe` and refuses anything that is not
  H.264 up to 1920×1080, so a package cannot carry a stream the player would decode in
  software. Nothing in a package is ever executed.
