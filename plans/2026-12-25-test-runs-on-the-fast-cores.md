---
status: in-progress
updated: 2026-12-25
---

# Test runs on the fast cores of a Windows machine

## Context

"The bottleneck is the tests now" (the user, 2026-12-25). Windows takes a process without a visible
window for background work (EcoQoS), and everything an agent starts is one. On a processor with 6
performance and 8 efficiency cores every test run of every repo was kept on the 8 slow ones, 92 to
99% busy, while the fast ones stood at 1 to 24%.

Measured 2026-12-25 in a game repo, in turns on the same busy machine, throttling left alone and
then switched off:

- **One processor-bound lint test**: 49 s and 117 s, then 15 s twice.
- **1,060 quick unit tests, one process**: 85 s and 105 s, then 20 s.
- **A fixed loop**: 0.78 s at normal priority, 1.45 s at below normal, 0.35 s with it off.

The user, asked whether the tests of all their projects may use the fast cores (2026-12-25): "Yes,
in all my projects".

## Built

The switch, its tests and its reasoning are in the repo: `src/repo_tasks_pytest/full_speed.py`,
`tests/unit/test_full_speed.py`, [`contributing/related-tests.md`](../contributing/related-tests.md)
"Full speed on Windows", and the README.

## Left

- A release. A project gets the switch when it raises its repo-tasks pin to it. A project that runs
  `inv` from the global tool has no repo-tasks in its test environment, so it gets nothing until it
  pins repo-tasks as a dev dependency (repo mode,
  [`contributing/modes-and-doctor.md`](../contributing/modes-and-doctor.md)). Pins on 2026-12-25:
  agent-skills and one private game repo at commit `a0517fd`, herdr-tsukimori at `0558f68`,
  power-user-linux-setup at tag `v0.15.0`, invoke-stubs and one private project at `v0.10.0`. Three
  projects run `inv` from the global tool and pin nothing.
- A repo that switches throttling off by itself removes that copy once it pins the release.
- [DEFERRED: steps that are not Python (ruff, the type checkers, `node --test`) and processes a test
  starts itself stay on the efficiency cores. Reaching them means setting it from outside on each
  process and on those it starts in turn; not measured how much it would gain.]
- [UNVERIFIED: whether a run from a visible terminal has the fault at all.]
- [UNVERIFIED: the refusal path on a Windows too old for the call; tested with a stand-in only.]

## Measured with the switch

2026-12-25, on the machine above with other sessions testing beside it (39 to 63% busy). Scratch
clones of agent-skills (`2f7a97f`) and power-user-linux-setup (`a867473`), each with this branch
installed over its pin. The same tests three times each way, off and on in turns, one process,
`REPO_TASKS_FULL_SPEED=0` for off. Seconds are pytest's own, which leave out the wait for a ledger
slot.

| Tests                                                                      | Off, three turns | On, three turns | Median off → on |
| :------------------------------------------------------------------------- | :--------------- | :-------------- | :-------------- |
| **agent-skills, 23 files with no subprocess call (1,733 passed)**          | 55, 31, 91       | 19, 19, 15      | **55 → 19**     |
| **agent-skills, `test_pr_scribe` and `test_checkpoint` (188 passed)**      | 404, 527, 289    | 570, 336, 607   | **404 → 570**   |
| **power-user-linux-setup, unit tier (1,167 passed, 2 failed, 43 skipped)** | 94, 58, 12       | 21, 20, 28      | **58 → 21**     |

- Tests that run inside the pytest process gain: about 2.8 times by the medians.
- Tests that spend their time in child processes showed no gain. The spread within one arm (289 to
  607 s) is wider than the difference, so it says nothing about a loss either. A child does not take
  the setting over.
- One off run (12 s) beat every on run: Windows does not keep every run on the slow cores.
- The two failures in power-user-linux-setup are the same count with the switch off and on.
- agent-skills' whole unit tier, one turn each: 1,423 s off, 1,359 s on (2,953 passed). The second
  turn was stopped unfinished.

Four xdist workers in the agent-skills clone, each writing its own priority class and throttling
state (`[1, 0, 0]` untouched, `[1, 1, 0]` lifted):

| Ledger  | Switch  | Priority class of the workers | Throttling  |
| :------ | :------ | :---------------------------- | :---------- |
| **on**  | **off** | `0x4000`, below normal        | `[1, 0, 0]` |
| **on**  | **on**  | `0x4000`, below normal        | `[1, 1, 0]` |
| **off** | **off** | `0x20`, normal                | `[1, 0, 0]` |
| **off** | **on**  | `0x20`, normal                | `[1, 1, 0]` |

Under the ledger the busy machine granted fewer than four workers. The limit of 8 and the priority
are untouched.
