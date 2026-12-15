# Test assets

No binary media is committed to git. Test media is generated on demand:

- Unit/integration tests generate a 2-second clip with FFmpeg (`tests/conftest.py`).
- Built-in and benchmark scenes: `PYTHONPATH=src python3 -m emberos.tools.gen_scenes --out DIR [--benchmark]`.
