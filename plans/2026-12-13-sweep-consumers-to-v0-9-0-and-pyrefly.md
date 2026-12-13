---
status: landed
updated: 2026-12-13
---

# Move every consumer to the latest repo-tasks release, on pyrefly

## Context

The user, 2026-12-13, after `v0.9.0` was offered as the step that lets other repos move to pyrefly:
"do everything you need to get things updated". So: release, then run
`contributing/consumer-sweep.md` for each declared consumer and adopt pyrefly there.

## State

- `v0.9.0` released; CI, Security and Canary green.
- `v0.9.1` needed before any consumer: on Windows `repo-tasks.update` and `stamp` could not read the
  tag list, and the gate's file-gated checks matched no files, both from single-quoted commands.
- The upstream-wait checks (`plans/2026-09-28-upstream-waits-behind-shipped-config-workarounds.md`),
  run 2026-12-13: all three waits still hold.

| **consumer**               | **sweep** | **pyrefly** | **note**                                             |
| -------------------------- | --------- | ----------- | ---------------------------------------------------- |
| **invoke-stubs**           | done      | done        | pushed, CI green                                     |
| **power-user-linux-setup** | to do     | to do       | branch `try-pyrefly` holds the trial; use a worktree |
| **scaffoldapy**            | to do     | to do       | cannot be checked out on Windows; work in WSL        |
| **agent-skills**           | to do     | to do       | a second worktree there belongs to another session   |
| **ingesta**                | to do     | to do       |                                                      |
| **hekate**                 | done      | done        | on `develop`; its CI runs only on `main` and PRs     |

## Found during the sweep

- `v0.9.1` released for the Windows bugs above.
- A repo on the global tool has no `repo_tasks` in its venv, so pyrefly reported its `tasks.py`
  import: every generated repo failed. `v0.9.2` lists it under `ignore-missing-imports`.
- `typecheck.adopt` seeded a stray backtick and told the reader to drop basedpyright, which the
  manifest re-adds. Fixed on `main`; rides the next release.
- Consumers keep their `# pyright: ignore` comments and basedpyright in the dev group, so an editor
  still on basedpyright stays clean. Removing both is a later step, once editors have moved.

## Open questions

## Recommended direction

Per consumer: `git fetch` and check for another session's work, the sweep loop, then
`typecheck.adopt`, fix what pyrefly reports, gate, commit, push, watch CI. Update the table as each
one lands.

Close-out: retire this plan once the table is all done, after moving anything unfinished into the
plan that owns it; correct the status of the integration plan.

## Migrated to

All six consumers are on `v0.9.2` and pyrefly, pushed (2026-12-13). hekate's CI had not run: it
triggers on `main` and pull requests, and the work is on `develop`.

- What moving a repo takes: `contributing/type-checking.md`, "Moving an existing repo".
- The findings about `configs.pull` and the Windows gate:
  `plans/2026-12-13-ux-pass-on-repo-tasks-as-a-whole.md`.
- agent-skills' unchecked `skills/` and scaffoldapy's Windows checkout: a plan filed for each repo.
- Not migrated: the progress table, and the release-by-release fixes, which their commits record.
