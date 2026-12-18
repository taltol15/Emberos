# Development

Any Linux machine works for everything except hardware validation.

```sh
sudo apt-get install -y mpv ffmpeg shellcheck python3   # Debian/Ubuntu
pip install pytest ruff mypy
python3 -m pytest                 # 79+ tests; integration tests use real mpv with --vo=null
ruff check . && ruff format --check . && mypy
```

## Run the player locally without a display
```sh
R=$(mktemp -d); mkdir -p $R/etc/emberos $R/opt/emberos
PYTHONPATH=src python3 -m emberos.tools.gen_scenes --out $R/opt/emberos/scenes
printf '[player]\nvo="null"\naudio_device="null"\nhwdec="no"\n[health]\nrequire_display=false\n' > $R/etc/emberos/emberos.toml
EMBEROS_ROOT=$R PYTHONPATH=src python3 -m emberos.daemon &
EMBEROS_ROOT=$R PYTHONPATH=src python3 -m emberos.cli status
```
Use `vo="gpu"` without `gpu_context="drm"` changes to see a window on a desktop session
(set `gpu_context = "auto"`).

Web management page against that player (needs `pip install "aiohttp>=3.11,<3.12"` or
`python3-aiohttp`):
```sh
printf '[web]\nport=8080\nbind="localhost"\n' >> $R/etc/emberos/emberos.toml
EMBEROS_ROOT=$R PYTHONPATH=src python3 -m emberos.web.app &
cat $R/run/emberos-web/pairing-code      # setup code; then open http://localhost:8080
```

## Test layers
| Layer | Where | Proves |
|---|---|---|
| unit / security | `tests/unit`, `tests/security` | logic, validation, recovery state machine (fake player) |
| integration | `tests/integration` (real mpv, null output) | IPC protocol, looping, crash/freeze recovery with a real process |
| installer | `tests/integration/installer-container-test.sh` (Debian Trixie container) | installer idempotency, backups, uninstall |
| web under systemd | `tests/integration/systemd-container-test.sh` (privileged container, systemd as PID 1) | the web unit's sandbox, setup, upload, import, delete |
| hardware | `scripts/diagnostics/hardware-validation.sh` on a Pi | everything about decoding, HDMI, audio, loops, thermals |
