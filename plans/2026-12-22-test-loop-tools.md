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

Left here for the driver to read; it asked for no message. As of 2026-12-22, after pieces 6 and 4:

- All six pieces are on main: 6 merge `c99bec4`, 4 merge `9f12a40` (`9ec7219`, `e13b173`, `1d3c6be`,
  `b5b3ce7`, `29c5642`, `5cf888f`). Gate: 1970 passed. No release, tag or version bump.
- Added: fixtures followed one hop; `[ledger] on-timeout` and `REPO_TASKS_LEDGER_ON_TIMEOUT` (exit
  3); the import cache under `~/.cache/repo-tasks/related/`; `helper_names.py`; id mentions and the
  `hub` chain rule at `merge`; `ledger.ask_again`; `[test] slowest`.
- Differs from the contract: the slowest list is opt-in; the hub rule needs `[test] hub`; `safe`
  also gains the fixture hop.
- Not verified: the game repo's diffs (joint check); freed workers in a live two-command run; the
  slowest table under xdist; anything on macOS.
- CI on `1c76d60`: quality, unit on Linux (3.11 to 3.14) and Windows passed; the macOS job was still
  queued.
- For the user: `REPO_TASKS_LEDGER=1` turns the worker limit on; this machine's `capacity` file
  reads 4, not 8. Both left as they are.

## Piece 7 (contract version 3): what the joint check found missing

Commit and keep local, **do not push**: the driver's correction, 2026-12-22, "The user is away and
was told that nothing is pushed meanwhile." On `worktree-test-loop-tools` only, not merged into
local `main`, where another session's push would carry it.

All of piece 7 is built. The first three (lazy `__init__.py` imports skipped, a fixture bringing
only what it names, data-file names inside test file names and ids in any case) the driver compared
at `71a7094` and found nothing missed at either scope. Then, in order: documents read by name only
under `[test] mentioned` or a coupling (`4d89837`); heavy entries with seconds and a reason, longest
first (`6ddbc23`); a list of paths per coupling (`fb8ff30`); `testing.read_changes` and
`text_before` (`d31be70`); the import report's columns and `--timing` (`0d5e0b1`); the holders in
the waiting line (`4bc38a7`); `py.typed` for the plugin, the only one missing (`f125b7d`); the two
results in `contributing/related-tests.md`.

- [DECISION: no setting for the `__init__` rule; the narrowed scopes are the opt-in.]
- [DECISION: the name, any-case and unread rules call `.md`, `.rst` and `.txt` documents, except
  under `tests/`, where such a file is a test's data.]
- [DECISION: the report's thresholds are the contract's, 250 and 20, not settings.]
- Not verified: the driver's diffs after `71a7094`; the time longest-first saves under xdist.

After the driver's comparison at `e6fbf07` (nothing missed on ten diffs), two more, both built:
`.txt` is read as data again (`20c7864`), and per-test-file facts are cached (the commit after it):
warm selection on a generated 600-file repo 1.39 to 0.39 CPU s, cold 2.31 to 1.61.

- [DECISION: `.txt` is never a document, over a `[test] data` key, which a repo would have to know
  about before it stopped losing tests. Replaces the `.txt` part of the decision above.]
- Not verified: both on the game repo.

## Left

- The joint check, run by the driver.
- The skill's pilot and global install (`plans/2026-09-29-ship-a-skill-for-running-repo-tasks.md`).
