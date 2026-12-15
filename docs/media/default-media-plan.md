# Default media plan

## Current state
EmberOS ships **only procedurally generated, CC0 content**:
- `emberos-fallback` - dark ember glow (fallback).
- `synthetic-fireplace` - procedural flames + synthetic crackle. **Test content.** It is
  clearly not photorealistic and must not be presented as the production fireplace.
- `loop-test-*` - test patterns.

The V1 definition of done requires a realistic, legally redistributable
fireplace with natural crackle. That asset does not exist yet.

## Options (in order of preference)
1. **Original footage recorded for EmberOS** (owner or contributor films a real fireplace).
   Cleanest rights: the author releases it under CC0-1.0 or CC-BY-4.0 with a signed
   contributor statement. Recording guide: tripod, locked exposure/white balance/focus,
   no people/branding in frame, ≥ 10 minutes, 1080p (4K source if possible), separate
   clean audio track without voices, music, appliances or HVAC noise.
2. **Existing CC0 / CC-BY footage** with verifiable provenance (e.g. Wikimedia Commons).
   Every candidate needs: license deed URL, uploader = author evidence, no watermark,
   no third-party marks, and a stored copy of the license page at retrieval time.
3. Stock sites with custom licenses (Pexels, Pixabay, etc.) are **not** acceptable for
   redistribution in an OS image unless their license explicitly allows redistributing
   the unmodified file as part of a product; currently treated as not acceptable.

## Production pipeline (once footage exists)
1. Select a loopable segment (matching start/end) or create a crossfade loop (see media-authoring.md).
2. Encode reference profile; generate preview; fill `scene.json` license block.
3. Add an entry to `media/manifests/media-licenses.json`.
4. Publish as a release asset (`.emberscene` + SHA-256); pre-install in the image.

## User-supplied footage
Users can import their own legally obtained videos as user scenes
(Phase 2 upload; Phase 1: copy a scene directory to `/var/lib/emberos/scenes/`, see installation docs).
