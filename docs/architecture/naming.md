# Naming investigation: "EmberOS"

**Status: owner decision on 2026-12-18: the name stays "EmberOS".** The trademark
checks below are still recommended before any public release; they have not been done.

## Preliminary findings (web search, 2026-12-15; not legal advice)
- No identically named, prominent "EmberOS" product was found in a first search, but
  similarly named projects exist:
  - `ember_os` - a hobby Rust operating-system crate (lib.rs).
  - "Ember" - an exokernel-based OS project on SourceForge.
  - "Ember" - an AI-assisted hobby OS project reported in the press.
  - SEGGER **embOS** - a commercial RTOS; a registered trademark in the operating-system
    class with a similar pronunciation.
  - Silicon Labs **EmberZNet** (formerly Ember Corp.) - Zigbee stack in the smart-home space,
    which overlaps with EmberOS's future smart-home integrations.
- The project brief notes that an unrelated project already uses the name.

## Recommended actions before public release
1. Trademark searches: USPTO (TESS), EUIPO (eSearch), WIPO Global Brand Database, Israel
   Patent Office (classes 9 and 42).
2. Check GitHub organisation/repository, PyPI, domain names (`emberos.*`) availability.
3. Assess confusion risk with embOS / Ember / EmberZNet.
4. Owner decides: keep, adjust (e.g. "Ember Ambient OS"), or rename.

The name appears in identifiers (`emberos` user, paths, package name). A
rename is mechanical but should happen before the first public release.
