# Troubleshooting

Start with `emberctl status` and `sudo emberos-diag`.

| Symptom | Check | Fix |
|---|---|---|
| Black screen, state `waiting_for_display` | `emberos-diag` → display section | Use HDMI0 (next to USB-C); check cable; set `drm_connector` |
| Black screen, state `recovering` | `journalctl -u emberos-player -b` | See last error; `emberctl restart-player` |
| `Failed to acquire DRM master` in logs | another program owns the display | Ensure no desktop/other player runs; appliance mode masks tty1 getty |
| Warning `software_decoding` | `emberctl status` → hwdec | Try `hwdec = "v4l2m2m-copy"` (H.264) or `"drm"` (HEVC); run `emberos-bench --matrix`; re-encode as H.264 ≤ 1080p |
| No sound | `aplay -L`, `emberos-diag` audio section | Set `audio_device = "alsa/hdmi:CARD=vc4hdmi0,DEV=0"` (HDMI0) or `vc4hdmi1`; check TV volume/input |
| Warning `config_errors` | `emberos-diag` → config_errors | Fix `/etc/emberos/emberos.toml` |
| State `no_scene` | `emberctl scenes` | Re-run the installer to regenerate built-in scenes |
| Scene not listed | `emberctl scenes` shows INVALID lines | Fix the manifest error shown |

## `vcgencmd get_throttled` bits
0 under-voltage now · 1 frequency capped now · 2 throttled now · 3 soft temperature limit now ·
16-19 the same conditions occurred since boot. Under-voltage means the power supply or cable is
inadequate. Throttling means more cooling is needed.
