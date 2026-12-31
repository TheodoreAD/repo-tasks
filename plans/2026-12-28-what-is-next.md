---
status: idea
updated: 2026-12-28
---

# What is left, in order, testing first

## Context

Ordered on 2026-12-28 from the open plans, after their statuses were made true. The order is by what
costs sessions time now: the tests, the gate and the limiter first. Each line's plan holds the
detail.

## Recommended direction

Testing and the gate:

1. The gate finishes every step: built 2026-12-28.
2. `2026-12-28-ledger-wait-by-default-and-queue-order.md`: the queue's order, if queues stay long.
   Waiting is the default since 2026-12-28.
3. `2026-12-26-test-load-over-all-machines.md`: step 2, the record of files and tests.
4. `2026-12-23-resume-a-gate-that-stopped.md`, then `2026-12-23-gate-steps-side-by-side.md`.
5. `2026-12-23-narrower-helper-selection.md`.
6. `2026-12-25-test-runs-on-the-fast-cores.md`: deferred and unverified points only.

Then what others wait on:

7. `2026-12-26-gitflow-for-this-repo.md`: the default branch (the user's).
8. `2026-09-29-ship-a-skill-for-running-repo-tasks.md`: the pilot and the global install.
9. `2026-12-27-test-and-install-from-a-branch.md`: whether a task is wanted (the user's).
10. `2026-12-23-ci-in-one-place.md`: two site builds, and one Windows step.
11. `2026-12-13-ux-pass-on-repo-tasks-the-backbone-of-the-python-repos.md`: waits for the user's
    answers.

Everything else is an idea or blocked, and waits until one of these frees time.

Two things seen at the 0.21.0 release (2026-12-31), both the user's to decide:

- [NEEDS CLARIFICATION: `v0.20.0` is tagged and has no GitHub release. Publish one?]
- [NEEDS CLARIFICATION: `plans.py scan --mode history` reports private names in history that is
  already pushed, none added by 0.21.0. Purge, or leave?]
