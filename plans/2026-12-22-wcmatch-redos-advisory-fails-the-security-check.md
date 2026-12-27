---
status: landed
updated: 2026-12-27
source_repo: personal/herdr-tsukimori
source_session: 19c93ef0-7326-4e2a-9826-d76a594a40f1.jsonl
source_moment: 2026-12-22T19:11:00Z
source_plan: # the filing repo's plan that owns this decision, or blank if it reports a fact
---

# Wcmatch redos advisory fails the security check

## Context

GHSA-5fhc-4v76-7q52 (CVE-2026-141598, medium) was published 2026-12-22T18:42Z: wcmatch up to 12.0.4
takes polynomial time on untrusted paths matched against patterns with several `**`. The Security
workflow of power-user-linux-setup has failed since then, first on `fa3e71f`, which changed only
instructions. Any repo that locks the same version and runs the same audit will fail next.

- It comes in through `bump-my-version`, which `repo-tasks` depends on, so it reaches every repo
  with repo-tasks in its lockfile: repo-tasks, agent-skills, herdr-tsukimori,
  power-user-linux-setup, invoke-stubs and two private ones.
- The practical risk looks small: a development tool that matches the repo's own paths against the
  repo's own patterns.
- Fixed in 13.0.0. On PyPI are 13.0.1 (2026-12-15) and 13.0.2 (2026-12-19). `bump-my-version` 1.8.8
  asks for `wcmatch>=8.5.1` with no upper limit. That 1.5.1, the locked one, works with wcmatch 13
  is under Progress.

## Recommended direction

1. Here: `uv lock --upgrade-package wcmatch`, run the gate, and try a version bump, since that is
   what uses it. If the repo has a waiting time for new releases, 13.0.1 is the older of the two.
2. The same one-package upgrade in each public repo that runs the audit, power-user-linux-setup
   first.
3. No ignore entry: a fixed version exists.

## Progress

- 2026-12-23: wcmatch 13.0.2 locked and pushed, the gate and `uv audit --locked` green in each:
  repo-tasks `1f336c2`, invoke-stubs `b7a07fe`, a private project (gate run on Linux). The Security
  runs of repo-tasks and invoke-stubs passed on GitHub; the private project's runs only by hand.
  `bump-my-version` 1.5.1, 1.8.1 and 1.8.8 all work with it (dry runs), which answers the open point
  above.
- Already on 13 or without it: agent-skills, herdr-tsukimori, scaffoldapy and two private projects.

## Left

Nothing. Checked 2026-12-27: power-user-linux-setup, the last one, locks 13.0.2 and its Security run
on `develop` is green.

## Migrated to

- The code itself: `uv.lock` here locks wcmatch 13.0.2 (`1f336c2`); the other repositories have
  their own locks.
- Not migrated: the advisory's details and the per-repository progress, which matter only while a
  lock holds 12.
