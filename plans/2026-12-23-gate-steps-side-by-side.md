---
status: idea
updated: 2026-12-23
source_repo: personal/herdr-tsukimori
source_session: d347580a-439a-4516-a33f-b567891699c1.jsonl
source_moment: 2026-12-23T10:11:00Z
source_plan: # a finding, no plan there owns it
---

# The gate's checks side by side

## Context

`inv quality.precommit` runs `fix` and then every check one after the other. In herdr-tsukimori on
the Windows PC that takes 72 s (pr-scribe's evidence, 2026-12-23). `check` is written to be safe on
a concurrent run, so its steps can run at the same time.

## Evidence

Done by hand there the same day, with every step covered: `quality.fix` first, then side by side

- the static checks, with `quality.js-check` (four `tsc` runs) and the lock, docs and link checks;
- `quality.type-check`, then `javascript.test`;
- `pytest` on `test_session_panel*.py`, 16 s;
- `pytest` on the rest, 30 s in one piece, or 5, 12 and 10 s in three.

The longest part sets the time. [UNVERIFIED: the time of a whole run in this form. The parts were
timed, the run was not.]

## Open questions

- Does it change what is recorded? pr-scribe's `gate run -- <command>` keeps evidence for one
  command, so a gate run in parts has none.

## Recommended direction

1. `check` starts its steps as processes of their own, a few at a time, prints each step's output
   whole when it ends, Naming every step that failed is built: `quality.run_gate` runs the steps
   from a table, which is where this would start them.
2. One command stays one command, so CI, pr-scribe and the instructions need no change.
3. The number at once has a limit from the machine's cores: several agents share one PC.
4. For Python tests, look at `pytest-xdist` against groups of files before choosing.
5. Measure in herdr-tsukimori and in this repo before and after.
