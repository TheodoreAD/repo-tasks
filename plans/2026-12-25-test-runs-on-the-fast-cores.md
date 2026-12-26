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

It is off unless asked for (2026-12-26, before any release): what repo-tasks does by default does
not change under the projects that depend on it, and heat is a limit of the user's. To give the
user's "Yes, in all my projects" its effect, `REPO_TASKS_FULL_SPEED=1` goes into the user's own
environment, which is machine setup and not this repo's. The measurements below were taken while it
was on by default: "off" is the variable at `0`, "on" the variable unset.

## Left

- A release. A project gets the switch when it raises its repo-tasks pin to it, and turns it on by
  one of the two settings. A project that runs `inv` from the global tool has no repo-tasks in its
  test environment, so it gets nothing until it pins repo-tasks as a dev dependency (repo mode,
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

## Heat

The user, 2026-12-26: "the cpu temp is around 70 constantly, and i don't like going over, let's keep
it as it is with the workers". The budget stays at 8 workers, and heat is a limit of its own.

Package power and temperature are read without administrator rights: Windows' `Energy Meter` counter
for power, and the page the already running LibreHardwareMonitor serves on port 8085 for both.

2026-12-26, agent-skills' 1,733 in-process tests, one process, switch off and on in turns, a sample
every 3 s, other sessions working throughout. "Before" is the 15 s ahead of each run.

| Run       | Seconds | Package before, median | Package during, median / max | Watts during |
| :-------- | :------ | :--------------------- | :--------------------------- | :----------- |
| **off 1** | 94      | 80 C                   | 73 / 82 C                    | 100          |
| **on 1**  | 19      | 71 C                   | 66 / 70 C                    | 86           |
| **off 2** | 69      | 63 C                   | 78 / 85 C                    | 111          |
| **on 2**  | 38      | 81 C                   | 83 / 86 C                    | 130          |
| **off 3** | 177     | 87 C                   | 77 / 88 C                    | 113          |
| **on 3**  | 23      | not read               | not read                     | not read     |
| **off 4** | 115     | 76 C                   | 77 / 85 C                    | 100          |
| **on 4**  | 18      | 63 C                   | 67 / 67 C                    | 94           |

- The temperature during a run followed what else the machine was doing more than the switch. It was
  above 70 C for most of the off runs too.
- At one worker the switch showed no higher level that stays, and its runs ended 2 to 6 times
  sooner.
- Read along for 35 minutes on 2026-12-26 (414 samples, one every 5 s) while several sessions of a
  project with its own switch on tested: 7 or 8 workers were out in 84% of the samples, and there
  the package was above 70 C 89% of the time, median 80 C, max 91 C, 124 W. With 3 or 4 out: 67%, 74
  C, 105 W (33 samples). The ledger was never empty, so what it falls to between runs was not seen;
  the lowest reading was 62 C. The core clocks held (about 5.2 and 4.0 GHz).
- How it was read, and how to read it again:
  [`read-heat.py`](2026-12-25-test-runs-on-the-fast-cores/read-heat.py), the sensors and the
  ledger's slot files, without administrator rights.
- After those numbers, on 2026-12-26, the ledger's capacity on that machine was lowered from 8 to 4
  (its `capacity` file), by the session that drove this work. What the heat is at 4 is its reading.
- [UNVERIFIED: how much of that level is the switch. There was no run of the same load with it off.]
- A way in between, not built: full speed only while the ledger has few workers out, or only for a
  run that others wait for, such as the gate before a merge.
