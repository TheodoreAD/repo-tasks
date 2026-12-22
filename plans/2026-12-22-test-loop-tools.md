---
status: in-progress
updated: 2026-12-22
---

# Test loop tools: narrowed scopes, an import report, one worker limit, the docs

## Context

A game repo with several agents found its selected test runs growing back into the whole suite, and
two sessions' runs together stalling the machine. A contract kept outside this repo (version 1,
2026-12-22) asks for five pieces; the session that wrote it merges nothing here and is told when
each piece lands. No release, tag or version bump.

What holds for every piece: a documented default does not change; a repo that declares nothing sees
no change; a narrowed run says what it left out and which later step covers it.

## Pieces, one merge into main each

1. **Scopes, couplings, width warning**: `test.related --scope safe|merge|branch`, `quality.related`
   passing it on, new `[test]` keys. Status: in progress.
2. **The import graph, reported**, and a layering check with an allowlist that only shrinks. Compare
   with `plans/2026-11-25-imports-check-in-the-gate.md` (import-linter) first and settle on one.
3. **One shared worker limit**: what the game repo's limiter does that `ledger.py` does not (a slot
   for a whole gate, lower priority, a direct `pytest` takes a slot, crashed runs). Off by default.
   Leave the machine's `capacity` files alone.
4. **Faster runs**: waits for a message from the driver.
5. **Docs and skill**: the three sizes of run and what makes a selection grow, in `contributing/`;
   carry out `plans/2026-09-29-ship-a-skill-for-running-repo-tasks.md` if it is ready, else say what
   it waits for.

## Decisions for piece 1

- [DECISION: `merge` and `branch` never run every test. A change `safe` would answer with the whole
  tier is listed as left to the full gate. A deleted module is followed to the files that still
  import it.]
- [DECISION: `full-run-only` and `[test.depth]` are read by the narrowed scopes only; `safe` keeps
  "unattributable means everything" and "no depth bound".]
- [DECISION: couplings and smoke tests apply in all three scopes (the repo asked by declaring them),
  and only ever add tests.]
- [DECISION: two keys the contract did not name: `[test.depth]` (per-tier import depth for `merge`)
  and `wide-cause` (the width warning's number, off by default).]
- [DECISION: a folder listed in `tiers` runs with the same xdist rule as the unit tier, one pytest
  command per tier.]

## Seen, not in the contract

- The selector follows no fixture: a module only the root `conftest.py` imports reaches no test
  through the fixtures that use it. The game repo counts one hop. To propose to the driver.
