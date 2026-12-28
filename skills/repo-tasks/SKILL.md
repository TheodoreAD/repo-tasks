---
name: repo-tasks
description: How to run the repo-tasks invoke tasks in a Python repo that uses them (`from repo_tasks import ns` in tasks.py, or `inv quality.check` and friends) - setting up a clone, the quality gate before a commit, which tests to run while working, merging and before a push, reading a failed or narrowed run, sharing the machine between sessions, releasing. Use it when you are about to test, lint, type-check, commit or release in such a repo, or a task failed or a tool is "not found". For writing or renaming tasks use an invoke task conventions skill instead.
---

# Running repo-tasks' tasks

Ask invoke what exists, do not recall it: `inv` prints the daily commands, `inv -l` every task,
`inv --help <task>` one task's whole description and flags.

## The entry points

- **A new clone:** `inv dev-env.setup` once.
- **Before every commit:** `inv quality.precommit` (fixes, then checks). Markdown-only commits too.
- **What CI runs, writing nothing:** `inv quality.check`.
- **A task misbehaves:** `inv doctor` first. It prints a fix beside each problem.

## Which tests, when

| **When**                              | **Command**                                       |
| ------------------------------------- | ------------------------------------------------- |
| **Working**                           | `inv test.related`                                |
| **On a branch**, when others work too | `inv test.related --scope branch`                 |
| **Merging**                           | `inv quality.related --scope merge --base <base>` |
| **Before a push**                     | `inv quality.check`, then any other test tier     |

`inv test.related --explain` says why each file was picked. A narrowed scope prints what it left and
which later step covers it, so do not skip that step. Do not answer a red merge with the whole
suite: run the failing test alone.

## Reading a run

- A gate runs every step and ends with one `FAIL | <task> | exit=N` line for each red one. Fix all
  of them, run the named tasks, then the gate once. `not run` names what waited, usually the tests.
- `command not found`, or a tool "not found in a .venv", means the checkout is not set up
  (`inv dev-env.setup`, or `inv venv.sync`), not that `inv` should be run another way.
- A task that stops short ends with `Next steps:` and the command to run.
- A task named `status`, `check`, `diff` or `list`, or ending `-check`, never writes.

## Sharing the machine

Run one heavy command at a time. Where `REPO_TASKS_LEDGER` is set, runs wait for each other's
workers and print `[ledger]` lines; a waiting run has not hung, so give it time. `inv doctor` says
who holds what. Do not switch it off to go faster.

## Elsewhere and releasing

- Tasks act on the directory you are in. For another repo, change into it and use its own `inv`.
- Only the `login` tasks wait for typed input.
- A release is a person's decision: `inv trunkflow.cut`, then `inv release.push-tag`; a repo with a
  `develop` branch uses the `gitflow.*` tasks. Each task names the next in its `Next steps:`.
