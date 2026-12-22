---
status: landed
updated: 2026-12-22
source_repo: personal/power-user-linux-setup
source_session: d08021eb-9bff-4355-9e88-ca29b37a2357.jsonl
source_moment: 2026-12-22T12:14:00Z
source_plan: plans/2026-12-22-herdr-tsukimori-first-release.md
---

# Gitflow tasks: `--help` runs the task, and a wrong-branch guard ends in a traceback

## Context

Found in round 1 of the first-release rehearsal of herdr-tsukimori (repo-tasks 0.15.0, Windows).
Both happen on the first steps of a release, where a person is most likely to type a command to see
what it does.

## Evidence

- `inv gitflow.release-start --help` did not print help. It ran the task: `git checkout develop`,
  fetches, `git checkout -b release/0.1.0`, `bump-my-version bump patch … --new-version 0.1.0rc1`.
  Run a second time it failed at `git checkout -b` ("a branch named 'release/0.1.0' already exists")
  and left the clone on `develop`. `inv gitflow.release-finish --help` and
  `inv protect.apply --help` printed help as expected. `release_start` and `hotfix_start` are the
  tasks with a required positional (`bump: str`), which is the difference found so far; the cause is
  not yet read out of invoke.
- `inv gitflow.release-finish` from `develop` ended in a Python traceback of fourteen frames ending
  `ValueError: not on a release/* branch (currently on 'develop') — checkout the release/* branch
  you want to finish first`.
  The sentence is the right message; the traceback around it is noise. `gitflow.py` raises
  `ValueError` from `_require_branch` and `_release_branch`, and
  `rg 'raise
  ValueError' src/repo_tasks` finds 59 such raises across the package, against a
  handful of `Exit(...)` in `ci.py` and `configs.py`.

## Open questions

- [DECISION: Yes, across the package: `Refusal`, an invoke `Exit` that is also a `ValueError`, so
  one conversion covers the shared helpers and no caller breaks. (decided 2026-12-22)]
  - The question as it stood: Is a precondition a person can fix (the wrong branch, a dirty tree) an
    `Exit` with the message and a non-zero code across the package, leaving `ValueError` for
    programmer errors? That would touch the 59 raises, so it is a convention change and not a
    one-file fix.
- [DECISION: invoke's `ParseMachine.handle` gives any token to a positional that has no value yet
  before it looks at core flags. (decided 2026-12-22)]
  - The question as it stood: What makes `--help` run `release-start`? Reproduce with
    `inv gitflow.hotfix-start --help` in a throwaway clone first, since `release-start` mutates;
    then read invoke's parser for a positional that is missing when a core flag is present.

## Recommended direction

1. Reproduce the `--help` case with a test that runs `inv <task> --help` for every task in the
   namespace and asserts it exits 0 without calling `c.run`, so a task that runs on `--help` fails
   the gate.
2. Fix the cause the test finds; do not special-case the two start tasks.
3. Decide the exit convention above once, then convert the guards in `gitflow.py` first (they are
   what a person meets), the rest as they are touched.

## Migrated to

- `contributing/task-module-conventions.md`, "A refusal is a `Refusal`" and "`--help` runs nothing":
  both rules, and why the class is an `Exit` and a `ValueError` at once.
- `src/repo_tasks/positionals.py` and `src/repo_tasks/refusal.py`: the cause in invoke, and the
  rejected fixes.
- `tests/unit/test_positionals.py`: `--help` for every shipped task.

Not migrated: the rehearsal's transcript of the two failures, which the tests reproduce.
