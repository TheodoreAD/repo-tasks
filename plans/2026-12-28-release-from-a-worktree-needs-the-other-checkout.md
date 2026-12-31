---
status: landed
updated: 2026-12-31
---

# A release from a second worktree stops on the other checkout's stale develop

## Context

2026-12-28, the 0.19.0 release, run from a session's worktree. `inv gitflow.release-start` refused:
`develop is 8 commit(s) behind origin/develop`, with
`git -C <main checkout> pull --ff-only origin
develop` as the way out. `develop` was checked out in
the main checkout, which an agent held to its own worktree may not write to, so the release waited
for the session that drives it to say yes. Pull requests merged on the host leave that checkout
behind every time.

## Recommended direction

Where another worktree has `develop`, cut the release branch from `origin/develop`, say so, and
leave that checkout alone, as `release-finalize` already does for the trunk. The same for a hotfix's
base. Done on 2026-12-31.

## Migrated to

- `src/repo_tasks/gitflow.py`, `_tip_held_elsewhere` and `_at_the_tip_of` — the behaviour.
- `contributing/release-flow.md`, "A release from a second worktree" — the rule and why.
- `contributing/git-operations.md`, "A release" — what step 1 runs.
- Not migrated: the 0.19.0 refusal text, which the new behaviour no longer prints.
