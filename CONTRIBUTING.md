# Contributing to EmberOS

Thank you for helping! EmberOS is intentionally small. Before larger changes,
open an issue to discuss the approach.

## Ground rules

1. Reliability over features. Playback must never depend on the web UI, the network or a cloud service.
2. Hardware evidence over assumptions. Do not claim hardware behaviour you have not measured.
3. Honest test reporting: PASS / FAIL / SKIPPED / BLOCKED / NOT RUN - never upgrade a skipped test to PASS.
4. No telemetry, analytics, external CDNs or silent network connections.
5. Media contributions must have clear redistribution rights (CC0, CC-BY or original work) and full attribution in the scene manifest.

## Development

See [docs/development/getting-started.md](docs/development/getting-started.md).

```sh
python3 -m pytest          # unit, security and integration tests
ruff check . && ruff format --check . && mypy
shellcheck scripts/*/*.sh
```

- Code, comments, commit messages and public documentation are in English.
- Python: standard library only in the Phase 1 runtime (see ADR-0004).
- Shell: `set -euo pipefail`, shellcheck clean, never `eval` user input.
- Every architectural change needs an ADR in `docs/adr/`.

## Commit messages

Imperative mood, short summary line (< 72 chars), body explains *why*.

## Licensing of contributions

By contributing you agree that your contribution is licensed under the MIT
license of this repository.
