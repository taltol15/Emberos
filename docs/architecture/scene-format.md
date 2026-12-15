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

## Scene packages (Phase 2)
`.emberscene` = ZIP containing exactly one top-level directory with a scene.
Import rules: entry names validated like manifest paths; no symlinks, device
files or absolute paths; only allowlisted extensions; total uncompressed size
and per-file size limits; compression ratio limit (zip bomb defence); entry
count limit; streamed extraction into a staging directory on the same
filesystem; manifest validation + checksum verification; atomic rename into
`/var/lib/emberos/scenes/`. Executable content is never accepted.
