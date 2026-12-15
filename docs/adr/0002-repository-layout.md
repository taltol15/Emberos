# ADR-0002: Simplified monorepo layout

## Context
The brief suggests `apps/` + six `packages/` directories. In Phase 1 there is one
Python service and no frontend; six separately packaged libraries would add
packaging and import overhead without benefit.

## Decision
- One Python package `src/emberos/` with subpackages (`player/`, `scenes/`, `display/`, `tools/`)
  and modules (`supervisor`, `control`, `config`, `state`, ...). Future: `scheduler/`, `audio/`.
- `apps/web/` will be added in Phase 2 for the frontend; the management API becomes `src/emberos/web/`
  (separate entry point and systemd unit, same package).
- `os/`, `scripts/`, `media/`, `tests/`, `docs/` as suggested.

## Consequences
Simpler imports/packaging; module boundaries are still enforced by code review
(the player path must not import web code).
