---
status: in-progress
updated: 2026-12-22
---

# Test loop tools: narrowed scopes, an import report, one worker limit, the docs

## Context

A game repo with several agents found its selected test runs growing back into the whole suite, and
two sessions' runs together stalling the machine. A contract kept outside this repo (version 1,
2026-12-22, then version 2) asks for six pieces; the session that wrote it merges nothing here and
is told when each piece lands. No release, tag or version bump.

What holds for every piece: a documented default does not change; a repo that declares nothing sees
no change; a narrowed run says what it left out and which later step covers it.

## Pieces, one merge into main each

1. **Scopes, couplings, width warning**: `test.related --scope safe|merge|branch`, `quality.related`
   passing it on, new `[test]` keys. Landed 2026-12-22: `67e756a`, merge `9324ad9`.
2. **The import graph, reported**, and a layering check with an allowlist that only shrinks. Compare
   with import-linter first and settle on one. Built: `inv imports.report [--write]`,
   `inv quality.imports-check` in the gate, `contributing/imports.md`.
3. **One shared worker limit**: built (decisions below).
4. **Faster runs**: built, all six items (`contributing/related-tests.md`).
5. **Docs and skill**: built: `contributing/test-loop.md`, and the skill drafted in
   `skills/repo-tasks/` (its pilot and global install are still open in the 2026-09-29 skill plan).
6. **Gaps** (contract version 2): fixtures one hop, `[ledger] on-timeout = "fail"`, the docs line on
   lowered priority. Built, merge `c99bec4`.

## Decisions for pieces 6 and 4

- [DECISION: fixtures are followed one hop in every scope, `safe` included; it only adds tests.]
- [DECISION: `on-timeout` is a `[ledger]` key in `repo-tasks.toml`, overridden by
  `REPO_TASKS_LEDGER_ON_TIMEOUT`, since it is the repo that wants to stop.]
- [DECISION: helper names, id mentions and the hub rule apply to `merge` and `branch` only, and the
  hub rule only where `[test] hub` is declared, so `safe` and a repo declaring nothing keep their
  answers.]
- [DECISION: the hub rule also follows a changed hub to its direct importers only, which the game
  repo's selector does and the contract did not name.]
- [DECISION: the slowest list is opt-in (`[test] slowest`), against the contract's every run,
  because a repo declaring nothing must see no change.]
- [DECISION: the import cache is under `~/.cache`, not in the tree.]
- Not taken: longest-first ordering from recorded seconds. Version 2 no longer lists it.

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

## Decisions for piece 2

- [DECISION: import-linter for the rules, `ast` for the measurement; reasons and costs in
  `contributing/imports.md`. It is not added to the `repo-tasks-quality` manifest.]

## Decisions for piece 3

- [DECISION: still off by default and turned on by `REPO_TASKS_LEDGER=1` in the user's environment;
  that variable is not set on this machine, and setting it is the driver's to propose to the user.]
- [DECISION: a gate holds its slot from a first pre-step to process exit (`hold_for_the_run`).]
- [DECISION: `first=True` is offered to a repo's own task and used by nothing here.]
- [DECISION: a timeout still runs anyway; the game repo's limiter exits 3.]
- Found on this machine, left alone: the ledger's `capacity` file reads 4, while the user's number
  for the machine is 8.

## Reports to the driver

None could be delivered: on 2026-12-22 the driver's session shares its name with this one's own
conversation, and its ref was refused as unreachable. This is the report as of that day.

- On main: piece 1 (`9324ad9`), piece 2 (`7004d4c`), piece 3 (`46bd332`), piece 5 (`e3ba370`). Gate:
  1924 passed. No release, tag or version bump.
- Added: `test.related --scope`, `quality.related --scope` and the `[test]` keys (`scope`, `tiers`,
  `couplings`, `smoke`, `full-run-only`, `hub`, `depth`, `wide-cause`); `imports.report [--write]`
  and `quality.imports-check`; `repo_tasks.ledger.slot(label, want=, first=)`, a gate-long slot,
  lower priority and the `pytest11` plugin; `contributing/test-loop.md`, `skills/repo-tasks/`.
- For the user: setting `REPO_TASKS_LEDGER=1` turns the worker limit on; the ledger's `capacity`
  file on this machine reads 4, not 8.
- Differs from the game repo's selector: `merge` and `branch` never run everything; couplings and
  smoke count in `safe` too; `--all-heavy` keeps the scope; there is no "unit tests of changed
  packages" rule.
- CI on `e3ba370`: quality, unit on Linux (3.11 to 3.14) and Windows passed; the macOS job was never
  given a runner.
- Not verified: the game repo's own diffs (the joint check); installing the skill with the skills
  CLI; anything on macOS.

## Seen, not in the contract

- The selector follows no fixture: a module only the root `conftest.py` imports reaches no test
  through the fixtures that use it. The game repo counts one hop. To propose to the driver.
