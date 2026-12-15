# Hardware tests

Hardware tests run **only on a physical Raspberry Pi** and are never executed by CI.
CI or QEMU success is not evidence of hardware decoding, HDMI or audio behaviour.

- Guided checklist: `sudo scripts/diagnostics/hardware-validation.sh [--bench]`
- Plan and acceptance criteria: `docs/benchmarks/hardware-test-plan.md`
- Store reports under `docs/benchmarks/results/` (one file per run, unedited numbers).
