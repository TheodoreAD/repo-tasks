---
status: planned
updated: 2026-12-28
source_repo: personal/agent-skills
source_session: 2334385f-47f6-47ea-8a3d-6f18dfeca373.jsonl
source_moment: 2026-12-27T23:31:00Z
source_plan: # the filing repo's plan that owns this decision, or blank if it reports a fact
---

# Below-normal priority starves every process a test run starts

## Context

A run that takes a slot of the ledger sets itself below normal on Windows (`lower_priority` in
`src/repo_tasks/ledger.py`, called for a gate, by `slot` and by the pytest plugin), and its children
inherit it. On the machine measured, a process at that priority waits a long time to start although
the processor is idle. A suite that starts git thousands of times then holds its slot for a quarter
of an hour, and every other run on the machine waits behind it.

## Evidence

Measured 2026-12-28, about 01:30, 20 logical cores, 13% load. Starts of a trivial process, the
variants in turns, 14 each:

| **Command**                          | **Normal, mean / worst** | **Below normal, mean / worst** |
| ------------------------------------ | ------------------------ | ------------------------------ |
| **`git --version` as found on PATH** | 61 / 98 ms               | 2,303 / 24,998 ms              |
| **git's own `git.exe`**              | 39 / 46 ms               | 1,311 / 16,907 ms              |
| **`cmd /c exit`**                    | 17 / 27 ms               | 586 / 6,069 ms                 |

- **A gate of agent-skills in its pytest step**: 806 s in, its two workers had used 55 s of
  processor time together, and a `git config` below them had been running for 3 s.
- **Since 2026-12-27**, from the pytest summaries in the transcripts: agent-skills' full suite took
  880 s in the middle and 3,333 s at worst, 766 of the 794 test minutes seen on the machine. In
  November, before the ledger, the same suite (1,571 tests then) took 94 s with `-n auto`, and 390
  to 530 s on one worker.
- **The queue**: nearly all of the queued time seen (160 of 169 minutes) was spent behind a full
  gate. At 01:26 twelve runs waited, some of them for one test file.
- `contributing/related-tests.md` already has a run of 280 s below normal against 45 to 75 s at
  normal.
- `plans/2026-12-25-test-runs-on-the-fast-cores.md` found no gain from full speed for tests that
  live in child processes. This would explain it: a child inherits the priority, and does not take
  the full-speed setting over.

The probe is `priority.py`, in a scratch folder of the session named above; it is 20 lines and runs
in 50 s.

## Recommended direction

1. On Windows, stop lowering the priority, or make it a setting. The number of workers already keeps
   the machine usable, and that is what the ledger is for. Try first whether another way of standing
   back (memory or I/O priority) has the same fault.
2. Prove it on a real suite: the same git-heavy test file of agent-skills in turns, at both
   priorities, each in a slot.
3. **Watch the heat.** The four workers are the user's limit for it, and stay. A run that no longer
   waits works harder while it runs, so take the temperature in the same comparison.
4. Only then look at the order of the queue: a run of one file that waits behind two full gates.

## Not known

- [UNVERIFIED: what holds the processes back. Something at normal priority on the efficiency cores,
  where Windows keeps processes without a window, would fit; it was not looked at.]
- [UNVERIFIED: that the suite gets faster by as much as a process start does.]

## Done, 2026-12-28

Windows no longer lowers the priority; `REPO_TASKS_LEDGER_LOWER_PRIORITY=1` turns it back. The
measurements are in `contributing/related-tests.md`. Another way of standing back (memory or I/O
priority) was not tried: the number of workers is the limit. Responsiveness for the person at the PC
was not measured. The order of the queue moved to
`plans/2026-12-28-ledger-wait-by-default-and-queue-order.md`.
