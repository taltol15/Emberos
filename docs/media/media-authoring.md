# Media authoring guide

## Reference profile (Raspberry Pi 4)
| Property | Value |
|---|---|
| Container | MP4 (`+faststart`) |
| Video | H.264 High, level 4.1 (1080p30) / 4.2 (1080p60), 8-bit yuv420p |
| Resolution / rate | 1920×1080, 30 or 60 fps constant frame rate |
| GOP | closed GOP, keyframe every 1 s, first frame is an IDR frame |
| Bitrate | CRF 18-22, maxrate ≤ 12 Mbit/s |
| Audio | AAC-LC 48 kHz stereo 160 kbit/s, or external FLAC/Opus |
| Experimental 4K | HEVC Main/Main10, ≤ 2160p30 (no H.264 above 1080p on Pi 4) |

## Seamless loops
- The last frame must flow into the first frame. Either pick a segment whose
  ends match, or build a crossfade loop:
  `ffmpeg -i in.mp4 -filter_complex "[0]split[a][b];[a]trim=0:D-1,setpts=PTS-STARTPTS[body];[b]trim=D-1:D,setpts=PTS-STARTPTS[tail];..."`
  (see the scripted example to be added in Phase 4).
- Make audio exactly as long as video; fade the first and last ~20 ms.
- AAC has encoder priming/padding: if a gap is audible at the loop boundary,
  use an external FLAC/Opus track (`media.audio`) or Opus inside MKV.
- Avoid B-frame/edit-list tricks; re-encode rather than copy when trimming.

## Example: encode a recorded fireplace
```sh
ffmpeg -ss 00:01:00 -i raw.mov -t 600 -vf "scale=1920:1080:flags=lanczos,fps=30" \
  -c:v libx264 -preset slow -profile:v high -level 4.1 -pix_fmt yuv420p -crf 20 \
  -maxrate 12M -bufsize 24M -g 30 -x264-params open-gop=0:scenecut=0 \
  -c:a aac -b:a 160k -ar 48000 -ac 2 -movflags +faststart video.mp4
```

## Importing your own footage (`emberos-import`)
On the device, `emberos-import` applies this profile, builds a crossfade loop and installs the
result as a user scene in `/var/lib/emberos/scenes/<id>`:
```sh
sudo emberos-import ~/fire.mp4 --id my-fireplace --name "My fireplace" \
  --start 10 --duration 60 --crossfade 1.5 --play
```
- `--audio crackle.flac` replaces the video's sound (looped and cut to length), `--no-audio`
  drops it, `--audio-gain 6` raises it by 6 dB.
- `--crossfade 0` keeps a hard cut (use for footage that already loops seamlessly).
- Encoding runs on the Pi's CPU: roughly real time or slower for 1080p input, much slower for 4K.
  Prefer a 1080p source and a 30-120 s segment.
- License fields (`--license`, `--creator`, `--source-url`, `--attribution`) are written to the
  manifest. The default `LicenseRef-personal-use` marks private footage that must not be
  redistributed; never commit such scenes to this repository.
