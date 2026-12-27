---
status: landed
updated: 2026-12-27
---

# Release the check actions fix

## Context

`ci.check-actions` stopping when `gh` cannot answer is on `main` (`01e846a`) and in no release, so
consumers on `v0.10.0` still read a `gh` that is not logged in as "publishes no releases", "0
behind". Found 2026-12-13.

## Open questions

## Recommended direction

Ship it with the next release and the consumer sweep that follows; it does not warrant one alone.

## Migrated to

- The code itself: `01e846a`, released in v0.11.0 and every release since.
- Not migrated: nothing else was decided here.
