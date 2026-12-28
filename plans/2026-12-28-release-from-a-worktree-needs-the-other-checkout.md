---
status: idea
updated: 2026-12-28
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

[DEFERRED: where another worktree has `develop`, cut the release branch from `origin/develop`, say
so, and leave that checkout alone, as `release-finalize` already does for the trunk
(`contributing/release-flow.md`, "A release from a second worktree"). The same for a hotfix's base.]
