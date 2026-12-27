---
status: idea
updated: 2026-12-23
source_repo: a private repo
source_session: 3ed4952a-3294-406b-8c5c-d2d3a9d15d62.jsonl
source_moment: 2026-12-23T16:21:00Z
source_plan: # the filing repo's plan that owns this decision, or blank if it reports a fact
---

# Resume a gate that stopped

## Context

The user, 2026-12-23: "it might be a good idea for repo tasks to have a way to checkpoint
tests/gates so you can resume somehow when things inevitably sometimes crash". The setting is long
unattended work, with several agents on one PC.

The same evening, on the first version of this plan: "making tests incremental, failing fast or not
etc should follow the same notion, think of the larger flow and then change how it works, not just
on very generic good practices." So the direction below waits for the flow, which is designed in
agent-skills' plan 2026-12-23-the-flow-of-long-unattended-work.

## Evidence

One repo with 20,900 tests (about 12 minutes on 4 workers), one afternoon, on the Windows PC:

- **Run 1** ended red after 11 minutes: 53 failures and 11 errors with three causes, all in five
  test files. The other 20,309 tests had passed.
- **Run 2**, after the fixes, stopped after 2.5 minutes on one unit test. Its integration tier never
  started.
- **Run 3**, after that fix, ended red after 12 minutes: 20,372 passed, and one worker died while
  the PC ran another repo's suite. That file alone passes in 48 seconds. **Its type check and
  linters never ran**, because the tests come first and a red step ends the gate. They were run by
  hand, and pass.

About 25 minutes of tests were repeated for less than 2 minutes of work, and the push waited for it.

What exists: `pytest --lf` runs the last failures, but needs pytest's cache (that repo runs with
`-p no:cacheprovider`), says nothing about what never ran, does not know that the code changed
since, and covers no step but pytest. A worker that dies is reported by `pytest-xdist` as a failure
of the test it was running. Nothing in this repo resumes a gate.

## Recommended direction

1. **Finish every step, then report.** A red step does not hide the others. This is the largest gain
   for the least work, and `2026-12-23-gate-steps-side-by-side` wants it too: one change to `check`
   for both.
2. **Tell a crash from a failure.** A file whose worker died or timed out is run once more, alone,
   at the end. Passing then, the gate is green and names it under "crashed, passed alone"; dying
   twice, it is red. Never silent.
3. **A record of what passed**, written as it happens and not at the end, since a crash is the case
   it is for: each step and each test file whose tests all passed, with the time. In the state
   directory, not in the repo.
4. **`--resume`** skips what passed **on the same content**: the key is the tree as it stands
   (uncommitted changes included), the lock file, the Python version, the settings that change what
   a test does. Any difference starts afresh. The last line says how much was taken from the record
   and from when, so that a resumed green is never read as a full one.
5. **After a fix the content differs**, which is the common case (runs 2 and 3). Then a pass may
   carry over only for the files that `test.related` does not pick for the difference between the
   two trees. That is weaker than a full run, because the selection leaves things out on purpose.

Look before building: `pytest`'s own `--lf` and `--stepwise`, `pytest-testmon`,
`pytest-rerunfailures`, how Bazel and Nx key a cached test result, and whether `ledger.py` can hold
the record.

## Open questions

- [NEEDS CLARIFICATION: may a push rest on a gate resumed after a fix (point 5)? Proposed: yes for a
  private repo whose rule is "the full gate before a push", once a day a full run besides; no for a
  release, and CI always runs everything.]
- Tests that pass only because another ran before them: a resumed run is a different order.
  Proposed: accept, since the full run once a day sees them.
- One file, one record: is a test file the right grain? A few files take over a minute.

## Tests it needs

A gate killed in the middle and resumed; a worker that dies once, and twice; a changed file, a
changed lock file and a changed setting each refusing the record; a test that fails is never
recorded as passed; two gates of one repo at the same time.
