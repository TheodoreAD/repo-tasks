---
status: landed
updated: 2026-12-13
source_repo: personal/agent-skills
source_session: 4c7ce63f-99c4-4230-9f5b-a78644ce587a.jsonl
source_moment: 2026-11-29 # "Profile the test suite", the run that printed "1571 passed, 20 skipped in 94.46s"
source_plan: # blank: reports a fact
---

# pytest-xdist: the consumer evidence `test-tiers.md` was waiting for

## Context

`contributing/test-tiers.md` lists `pytest-xdist` as qualifying for the `repo-tasks-quality`
manifest ("measurably inert, nothing without `-n`"). It was held back "only because this repo's unit
tier is about a second and no consumer has reported a slow one. Revisit on evidence." This is that
evidence, from agent-skills on the Windows machine.

## Evidence

All measured 2026-11-29 in agent-skills, on Windows 11 with 20 logical cores and Python 3.11, all
local:

- **The gate:** `uv run inv quality.precommit` takes 6.5–7 minutes, nearly all of it pytest. The
  default suite is 1571 tests plus 20 skipped, and takes 390–530 s serially. Every commit runs the
  gate, and the global rules ask for small single-concern commits, so a multi-step task pays it many
  times. This session ran it about twenty times.
- **Where the time goes:** the slowest tests (3–6 s each) are plan-store tests that drive `plans.py`
  end to end against real git repositories, making 35–140 git subprocesses per test. One git call
  costs about 30 ms from Python on this machine, measured by timing `subprocess.run` of
  `git rev-parse HEAD` and `git --version` 30 times each; git's own trace puts the work inside at
  1.3 ms. So the cost is process start-up, spread across hundreds of tests, with no single outlier
  to fix.
- **With xdist:** `uv run --with pytest-xdist pytest -q -n auto` gives
  `1571 passed, 20 skipped in
  94.46s`. That is about 5× faster, with every test passing in
  parallel and no shared-state failures. The fake-`HOME` and `tmp_path` fixtures already isolate
  each test.
- **The same suite on Linux:** in WSL2 Ubuntu 24.04 on the same hardware, with the clone on the
  distro's ext4 disk, serial `uv run pytest -q` gives `1582 passed, 16 skipped in 24.90s`. That is
  about 18× faster than serial on Windows, and four times faster than xdist there. So the cost is
  Windows process creation, and the case for xdist is mostly a Windows case. On Linux the serial
  gate is already short enough that parallel start-up may cost more than it saves. That argues for
  the opt-in, which was already decided.
- **Rejected in agent-skills:** a memo of read-only git answers inside `plans.py`. It removed only
  15–25% of calls per real invocation and 8% of suite time, too little for a cache that could serve
  a stale answer.

## Open questions

Decided by the user 2026-11-29: **opt-in**. Leave the canonical `pytest.ini` `addopts` alone, keep
serial runs as every consumer's default, and run in parallel only for a consumer that asks, whether
by declaring the dependency or through a switch. A shipped tool changing its default under every
consumer is the departure the least-surprise rule says to make opt-in.

## Recommended direction

- Add `pytest-xdist` to `repo-tasks-quality`, and update the `test-tiers.md` row to say it shipped
  and why, with these numbers.
- Make parallelism opt-in per consumer rather than a new default, following the second option above,
  or a `[tool.repo-tasks] parallel_tests = true` style switch if repo-tasks already reads one.
- **Order of failures:** under `-n` a failure prints at the end, interleaved by worker. Check that
  the gate's output still points at the failing test first.

## Progress

- 2026-12-13: agent-skills added `pytest-xdist` (its commit `f5e42cf`) and measured the dispatch
  mode, which this plan had not: its suite of 2227 tests took 307 s on `-n 6 --dist loadfile` (one
  very large test file lands on a single worker) and **81 s on `-n 8 --dist worksteal`**. So the
  shipped flags should be `-n auto --dist worksteal`, never `loadfile`. The opt-in rule stands: emit
  them into `addopts` only for a consumer whose lock resolves `pytest-xdist` (the same derivation
  the canonical `pytest.ini` already does for the AnyIO key), and run a single test with `-n 0`. Not
  built in repo-tasks yet.

## Migrated to

- The decision, the measurements and the rejected alternatives: `contributing/test-tiers.md`,
  "`pytest-xdist`: the unit tier runs in parallel where a repo asks".
- Not migrated: adding the plugin to `repo-tasks-quality` (rejected there), and the memo of
  read-only git answers, which belongs to agent-skills and was rejected on its own numbers.
