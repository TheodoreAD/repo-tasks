---
status: idea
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

| **consumer**               | **sweep** | **pyrefly** | **note**                                               |
| -------------------------- | --------- | ----------- | ------------------------------------------------------ |
| **invoke-stubs**           | to do     | to do       |                                                        |
| **power-user-linux-setup** | to do     | to do       | branch `try-pyrefly` holds the trial; use a worktree   |
| **scaffoldapy**            | to do     | to do       | cannot be checked out on Windows; work in WSL          |
| **agent-skills**           | to do     | to do       | a second worktree there belongs to another session     |
| **ingesta**                | to do     | to do       |                                                        |
| **hekate**                 | to do     | to do       | gitflow: default branch is `develop`; no security call |

## Open questions

## Recommended direction

Per consumer: `git fetch` and check for another session's work, the sweep loop, then
`typecheck.adopt`, fix what pyrefly reports, gate, commit, push, watch CI. Update the table as each
one lands.

Close-out: retire this plan once the table is all done, after moving anything unfinished into the
plan that owns it; correct the status of the integration plan.
