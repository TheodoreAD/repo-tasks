---
status: landed
updated: 2026-12-28
---

# The gate finishes every step

## Context

A gate (`inv quality.check`, `precommit`, `related`, `fix`) that goes on after a red step and names
every red step at the end, so that one run shows all there is to fix. Design only, 2026-12-27;
nothing is built. The user asked for the gate to finish every step.

It takes over point 1 of `plans/2026-12-23-resume-a-gate-that-stopped.md` and prepares point 1 of
`plans/2026-12-23-gate-steps-side-by-side.md`. The rest of both stays there.

## Evidence

- **Why it stops today**: the steps are invoke pre-tasks (`quality.py`,
  `pre=[reserve_capacity, *_CHECKS]`), and `Executor.execute` of invoke 3.0.3 runs them in a plain
  loop, so the first exception ends the run and the gate's own body never starts.
- **How this repo's gates ended**, read from 30 session transcripts on the Windows PC, 315 calls:
  about 59 red runs with a known step, of which 26 in pytest, 17 in ruff, 16 in the type checker.
  Approximate: the step is read from the output, and about 40 more calls failed in ways the count
  could not name (many of them another command on the same line).
- **What a red cheap step hid**: of those 33, the next gate was red on another step 7 times: ruff
  then types 4, types then ruff 1, ruff then pytest 2. So the cheap steps hide each other more often
  than they hide a failing test.
- **The tests' price here**: median 28 s in a gate, 55 s at the 90th percentile, 330 s at worst (117
  runs). In a repo with 20,900 tests: 12 minutes.
- **A red pytest names no step.** With report mode off, which is how agents run on the Windows PC,
  `FailureNoteLocal` leaves a `warn=True` call alone, and `testing._pytest` passes `warn=True`, so
  no `FAIL |` line follows. The list at the end closes that gap.
- **Prior art in the family**: a private repo's own gate has a loop of this kind since December
  2026: every step in a `try`, a line for each at the end, exit 1.

## What runs after a red step

[DECISION: every cheap step runs, whatever was red before it. Cheap is everything but the tests:
lint, format, types, shell, workflows, Dockerfiles, JavaScript check, lock files, imports, links,
generated docs, untested modules, and `docs.build` in `precommit`.]

What does not run, each named at the end with its reason:

1. **The tests, when a cheap step is red** (`test.unit`, `javascript.test`, and `test.related` in
   `quality.related`). This is the open question below.
2. **A check whose fixer was red in the same `precommit`**: it would print the same finding twice.
   `lint-check` after `lint-apply`, `format-check` after `format-apply`, `shell-format-check` after
   `shell-format-apply`, `docs.generate-check` after `docs.generate`. Not `js-check` after
   `js-apply`: it also runs `tsc`, which the fixer does not.
3. **Everything after Ctrl-C**, and everything when no worker slot came (`SlotTimeoutError`, exit 3,
   before the first step, as today).

One red test step does not stop the other. A missing tool (`require_tool`) is a red step like any
other. An unexpected exception prints its traceback, counts as red, and the gate goes on.

**Inside a step too**: `format-check`, `format-apply`, `workflow-check` and `js-check` run several
commands, and the first red one hides the rest. They run all of their commands and then fail with
the first red code.

## Why the tests wait for the cheap steps

Fixing the cheap finding changes the tree, so the whole gate, tests included, has to run again
whatever the tests said. With T for the tests' time:

- **tests also run on a red cheap step**: T now and T after the fix, 2T, whether they were green or
  not.
- **tests wait**: T after the fix, or 2T when a test was red as well.

So waiting never costs test time, and it saves T in every case but the second (here 2 of 33). What
it costs: an unattended agent hears of a red test one round later. Under load the difference is
larger than the clock says, because a test run nobody can use holds workers that other sessions wait
for.

The balance changes if a gate can one day carry a pass over a fix (points 3 to 5 of the resume
plan). Look at this again then.

## Open questions

- [DECISION: No. The user chose A, 2026-12-27: skip the tests when a cheap check is red, and name
  what was skipped. (decided 2026-12-28)]
  - The question as it stood: when a cheap check (lint, types) is red, should the gate still run the
    tests? Recommended: no. Fixing it needs a full run anyway, so running them never saves test
    time. All cheap checks still run, and the skipped tests are named. If the answer is yes, one
    rule in the step table goes and nothing else in this design changes.

## Output

Each step prints as today, in both modes. The end is new, only when something was red, and is the
same in both modes:

```
FAIL | quality.lint-check | exit=1 | ruff check .
FAIL | quality.type-check | exit=1 | pyrefly check
not run | test.unit | waits for the steps above
quality.check | FAIL | 2 red, 1 not run, 13 ok | 6.1s
```

- [DECISION: the list names the task, then the command where it is known. The task is what to run
  again (`inv quality.lint-check`), and it is known for every step; the command is not, for a step
  that raises a bare `Exit`. This changes the decision in `contributing/quality-gate.md` that the
  last line names the command, which rested on no gate code running on a red run.]
- The runner's own `FAIL | <command> | exit=N (output above)` stays after each red command, so
  `rg '\| FAIL|FAIL \|'` finds the place in a long log.
- The verdict is the last line. The list stands right above it, so the last lines of a cut-off
  output hold the whole answer.
- A green run ends as today: the PASS line in report mode, nothing in plain mode.

## Exit code

[DECISION: the code of the first red step, not a fixed 1. It is what a run gives today for the same
tree, so CI, pr-scribe's `gate run` (it records the code and passes it on) and scripts see no
change. 3 stays "no worker slot" and Ctrl-C gives 130.]

## What an agent reads

The last lines: what is red, what did not run, and the task to run alone for each. It fixes all of
them, runs the named tasks, then the gate once. A red line for the tests under load is
`inv test.unit`, run alone before anything is changed. No log files are added
(`plans/2026-09-08-per-step-log-files-as-a-second-reporting-axis.md`): the cheap steps' output is
short, and the tests come last.

## Cost under load

- **After a red cheap step**: the remaining cheap steps, seconds on a free machine. The remaining
  cheap steps' time on a loaded PC was not measured apart.
- **No test run is added**, with the recommended answer. With the other one, a test run for each red
  cheap step: 33 in the sample here.
- The gate keeps its worker slot from its first step to its end, as now, so a red gate holds it for
  those seconds longer.
- CI: a red run is longer by the same seconds. The check job's limit is 20 minutes.

## How to build it

1. A table of steps in `quality.py`: CLI name, task, `fixer` (rule 2), `tests` (rule 1). The three
   gates and `fix` are made from it, and the order stays, except that `javascript.test` moves to
   just before the unit tier.
2. `check`, `precommit`, `related` and `fix` run the table **in their body** through one function
   that catches `Exit`, `UnexpectedExit` and `Exception`, keeps the first code, and prints the end.
   `reserve_capacity` stays a pre-task. `inv quality.fix` gains by it: a finding ruff cannot fix no
   longer leaves the files unformatted.
3. `requirements.effective` reads `pre` to say what a gate needs, and the generated docs table and
   `test_requirements.py` use it. It has to read the table as well: a small register,
   `composes(gate, steps)`, beside `_REGISTRY`. Several tests in `test_quality.py` and
   `test_javascript.py` read `check.pre` and follow the table instead.
4. Docs: the passages in `contributing/quality-gate.md` on the verdict and on
   `pre=[fix, *_CHECKS, docs_build]`, and the docstrings of `check` and `verdict`.
5. Then take point 1 out of the resume plan and point it, and the side-by-side plan, at this code.

- [DECISION: the body runs the steps. Rejected: an `Executor` subclass, because `inv` is invoke's
  own program and takes none from a `tasks.py`; and wrapping each pre-task in one that swallows its
  failure, because every wrapper is a second task object, which the namespace, the docs table and
  the tests would all have to see through.]
- [PITFALL: **Ctrl-C does not reach the gate.** invoke's `Runner._finish` catches
  `KeyboardInterrupt` and forwards it to the child, so the step only looks red and a gate that goes
  on would start the next one. pytest answers 2, so the code does not tell. `runner._Ordered` has to
  note it in `send_interrupt`, and the gate stops on that note. A consumer that never calls
  `runner.configure` has no such runner: there, stop on 130 and 0xC000013A.]
- [PITFALL: calling a task runs its body and not its `pre`, so `fix` cannot be one row of
  `precommit`'s table while its steps are pre-tasks.]
- A repo that names a gate in its own `pre=[...]` needs no change.
  `inv quality.lint-check quality.check` runs the linter twice, where invoke dropped the second.

One pull request into `develop`, a minor version: the default changes only on a red run.

## Tests it needs

- Two red cheap steps: both named, the later cheap steps ran, the tests did not and are named, the
  code is the first one's.
- A red unit tier and a red JavaScript tier: both ran, both named.
- A red fixer in `precommit`: its check is not run and is named; `format-apply` still ran after a
  red `lint-apply`.
- A step with two commands, the first red: the second ran.
- A missing tool and an unexpected exception: red, and the gate goes on.
- An interrupted step ends the gate with 130; no later step starts. On Windows and Linux.
- No worker slot: exit 3, no step ran.
- Plain and report mode: the verdict is the last line; a green plain run prints nothing new.
- `requirements.effective` of each gate still covers every step.

## Built, 2026-12-28

As designed, in `contributing/quality-gate.md`, with one change: `docs.build` runs ahead of the
tests in `precommit`, so a red one holds them back. Ctrl-C is tested with a stand-in, not at a real
console, and Linux by CI only.

## Not in this design

Steps side by side, running a crashed test file again, a record of what passed, `--resume`: the two
plans named at the top.
