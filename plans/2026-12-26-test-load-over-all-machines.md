---
status: in-progress
updated: 2026-12-26
---

# Test load over all machines: leases with a limit behind them, and a record of every run

## Context

The user, 2026-12-26: "ideally make this into a system that tracks all of our testing, across any
machine, through repo tasks, which can get telemetry data in some place. maybe actually use otel?
see what the pros do, and what makes sense with our stack. also take into account of the things
we've hit, like processor voltage spikes and temparature. the goal is to balance the testing loads
on all machines. we could think of a way to have up-to-date system availability so that anything
that needs a lease on system resources know when it can take one and how much cpu/memory it can
take. there might already be things out there that can help so we don't have to hand roll
everything, but if there isn't we aren't afraid to. this has to work on both windows and linux,
though."

About the other machine: "push the linux machine more if you need to"; "but keep mesauring". It must
never go down. About their own: "the cpu temp is around 70 constantly, and i don't like going over,
let's keep it as it is with the workers".

This is a design; step 1 is to be built, the rest waits for its turn. The survey of other tools and
the evidence for each claim are in a research note outside this repo.

## Recommended direction

**Grow the ledger from counting workers to promising memory and heat.** A lease is a promise with a
hard limit of the operating system behind it. Each machine decides about its own leases, another
machine is asked over ssh, and nothing is always on. Every run leaves a line in a plain file.

It stays opt-in: without `REPO_TASKS_LEDGER` and without a machine named in the user's own
configuration, every task does what its documentation says today.

## What the numbers are for

A number nobody decides by is not collected.

| Question                         | Who asks                   | What the answer changes                | Number                                            |
| :------------------------------- | :------------------------- | :------------------------------------- | :------------------------------------------------ |
| **Where does this run go?**      | the run, before it starts  | this machine or another                | grantable memory, heat, queue, the files' history |
| **How much may it take?**        | the run, before each part  | workers and memory limit               | peak and growth of the same files last time       |
| **Is a machine near its limit?** | the lease, every 5 s       | no new part; the newest part ends      | available memory, pressure, temperature           |
| **What grew slower or larger?**  | whoever reads the report   | a test is mended, or a file split      | seconds and peak memory per file over weeks       |
| **How long will I wait?**        | an agent, before it waits  | it waits, or does something else first | what is left of the leases ahead, from history    |
| **What heated the processor?**   | the user, or whoever plans | the worker limit, the heat line        | watts and temperature beside who held a lease     |

## What was measured, 2026-12-26

- **A run's memory is a slope.** One long run with two workers reached 6.6 GB and was still rising
  after nine minutes. In short parts it climbs to 3 to 5.5 GB within a minute and gives all of it
  back. The processor was about half busy at most: memory runs out first.
- **Heat follows how much is out.** With the whole worker budget out the processor drew about a
  fifth more power, and stood 6 C warmer, than with half of it.
- **Two runs asking at the same moment for the last memory cannot both get it**, and one that
  outgrows its lease ends alone. Five rounds each on Windows and Linux (WSL), with memory really
  allocated: one got it, outgrew it and ended; the other ran after it; a third run beside them went
  on. No administrator rights on either.
- **Recording costs next to nothing**: 1,500 trivial tests in 1.7 s without and 1.8 s with a line
  per test. One reading of the machine takes 2.3 ms of processor time on Windows and 0.2 ms on
  Linux.

The trial scripts, to start step 1 and its tests from:
[`trials.zip`](2026-12-26-test-load-over-all-machines/trials.zip) (`trial_os.py` limits, locks and
sampling; `trial_lease.py` and `trial_both.py` the two lease trials; `trial_record.py` the cost).

## The lease

**What a machine can give now**:

    grantable = available now - reserve - what is promised and not yet used

The last term is the sum, over the live leases, of each one's limit less what it uses. On Linux
"uses" is `anon` of its scope, since file cache is given back. On Windows the same sum is also made
against the memory Windows can still promise, and the smaller of the two counts.

- **The reserve is touched by nobody**: an eighth of the memory and at least 4 GB, unless the
  machine's own configuration says another number. A machine that must not go down gets 5 GB.
- **Asking is one step**: look, subtract and write under one lock, so two cannot see the same
  memory.
- **The limit is the promise.** Linux: a systemd user scope, `MemoryMax`, no swap, a time limit.
  Windows: a job object with a memory limit that ends its processes when it closes. A machine that
  cannot enforce the limit gives no lease.
- **A lease ends by itself**: the holder keeps an operating system lock on its file, which is free
  the moment it dies; and every lease has an end time. Over ssh the client also sends a sign of life
  every 15 s, and after 45 s without one the run there is ended.
- **Start small, grow between parts.** A run is cut into parts of at most two minutes by the last
  seconds of its files. Each part asks anew, so memory, heat and other sessions are looked at every
  two minutes.
- **How much to ask**: the highest peak of the last five runs of these files, and a quarter more.
  Files without a history get 2.5 GB a worker.

**Heat is a budget of its own**, on a machine whose configuration has a heat line. The rule goes by
the **mean package watts of the last 30 s**, because watts lead and temperature follows, and by the
temperature as a check. The configuration holds a temperature line (70 C for the user) and a watt
figure below which a part may add a worker. Between the two a run keeps what it has. Above the line
no new part starts, a merge's neither, except that one part with one worker may run on the whole
machine, so that the queue still moves while something else keeps it hot. No running test is ended
for heat.

- [UNVERIFIED: which watt figure keeps a processor under its line. The first guess is read off two
  days of readings; the first week of records settles it.]
- **A cap on the clock covers the voltage**, since a high voltage is asked for by a high clock. It
  does not cover the sum of many busy cores, which is what the watts are for.
- **A peak of milliseconds stays invisible**: the sensors change about once a second. The record
  keeps the highest value the sensor tool itself has seen, so a peak it caught between two readings
  shows.

**Fair between sessions**: the queue stays as it is, first in line first. While others wait, a run
has at most half the machine, and it goes to the back of the queue after each part. The head of the
queue is never overtaken for longer than one part, so a large request is not starved by small ones.

## What must not happen

- **A machine goes down.** Assume that nothing on it steps in before the kernel does, late, and that
  its own programs grow too. Five lines of defence, each for a different failure: the reserve; the
  hard limit; no swap for tests; the tests mark themselves as the first the kernel should end; and
  the holder ends its own newest part when less than half the reserve is left.
- **Two runs believe the same memory is theirs.** One lock, and what is promised counts as gone.
- **A dead holder blocks everybody.** The lock goes with the process; the end time catches one that
  hangs.
- **A run waits for ever.** Every lease ends, so the head of the queue gets its turn. A request
  larger than the machine is refused at once and says so. A wait past its limit ends as "not run",
  exit 75.
- **A check is skipped because a machine was full.** "Not run" is never green: the gate names the
  files without a result and is red until each has one.

## A run that did not fit

It costs more than it saves when everything runs again, so only what has no result is repeated:

1. Each file's result is written when the file ends, and sent back at once. What passed, passed.
2. The rest goes on **the same machine**, in parts of half the size, with one worker fewer, asking
   for the measured peak and a quarter more.
3. A file that is ended while alone with one worker is run once more, alone, with all that is
   grantable.
4. Then on another machine, **with a lease like any other run**.
5. Then the gate is red and says "`<file>` does not fit: it reached N GB". That is a finding about
   the test, not about the machine.

A lost connection is the same case: the run there ends within 45 s, and the files without a result
go through the same steps.

## Getting there and back

- **Which machine**: the one that finishes first by the history, waiting included, among those where
  the run fits. A machine over its heat line comes last. Equal means the other one, not the user's.
- **What must stay**: a test that asks which system it is on. By the pilot's rule (the file or a
  module it imports compares the platform or uses `ctypes`), and by a list in `repo-tasks.toml`.
- **The tree**: the commit is pushed from the clone to a folder on the other machine that may be
  deleted at any time. Uncommitted work goes as a commit made in a private index, which touches
  neither the branch nor the working tree. **The environment**: `uv sync --frozen` there, with its
  cache kept and a home folder of its own.
- **What comes back**: a line per file as it ends, the log, the files a repo lists, and the tree's
  hash, which must equal the one that was sent.

## The record

One file per run, JSON lines, written as things happen, so a crash leaves what was known. In
`$XDG_STATE_HOME/repo-tasks/runs/<day>/<run>.jsonl` on every system. Names from OpenTelemetry where
one fits, plain ones where none does, and a version number in the first line.

- **run**: id, start (UTC), repo, tree, what was asked (`test.unit`, `gate`, `merge`), system, cores
  by kind, memory; optionally the agent session, folder and command, so that a run can be matched to
  the conversation that started it. At its end: result, seconds, seconds waited.
- **part**: files, workers, memory promised, peak used, how it ended (`passed`, `failed`, `limit`,
  `time`, `connection`).
- **file**: `test.suite.name`, tests by result, seconds, the worker's memory before and after.
- **test**: only a failed one, one over 0.5 s, or one that grew its worker by 50 MB.
- **machine**, every 5 s while a lease is held and never otherwise: available, promised, load,
  pressure (Linux), temperature, watts, highest clock and voltage (where they can be read), leases
  out.

**Size**: some 200 bytes a line, so a full run of 600 files is about 0.2 MB. Machine lines go after
30 days, tests after 90, files after a year; run lines stay. The next run thins, there is no
service.

**Where**: each machine writes its own and never waits for another. The side that starts a run
copies the other's new files when it is connected anyway. A machine that is off or away loses
nothing and is late. One common store would have to be always on, and a run without it would lose
its record. Read with plain Python; DuckDB can read the same files where somebody wants SQL.

## Three shapes

1. **The smallest: a lease with a limit, for one command.** Works alone, on both systems, and over
   ssh by hand. Choosing the machine stays with the caller. Cost: a day.
2. **On something that exists.** Nomad is nearest: it places by memory on both systems. It needs a
   server and an agent always on, its licence is BSL, no enforced limit was found for Windows, and
   it knows no heat. Pueue runs on both and is only a queue. We would still write the limits, the
   heat, the parts and the record. Judged from source and documentation, not started.
3. **The full one**: 1, with parts, heat, history and the choice of machine.

**Recommended: 3, reached through 1**, in steps that are each useful if the next never comes. It
beats 2 because most of the work is what 2 does not have, and nothing is left running. It costs code
of our own to keep. **What would change it**: a third or fourth machine, or people other than the
user on them; then a scheduler that is always on earns its keep. For the record: OpenTelemetry's
`test.*` names becoming stable, or a wish for its viewers.

## Steps

1. **The lease with a limit, as one file of plain Python** (a day):
   `lease run --memory 5000 --workers 1-4 --minutes 20 -- <command>`. It looks, refuses or grants,
   starts the command under the limit with the workers in its environment, watches, and writes the
   run, part and machine lines. Exit codes tell "not run" and "ended by its limit" from a red test.
   It needs nothing but Python, so it can be sent over ssh and started there. **It takes over from
   the pilot in the private game repo**: the look at the machine, the lock, the scope with its
   limits, the number of workers and the end with the connection. The pilot keeps the tree, the
   parts and the results. Proven by the two trials above as real tests, on both systems. **Built**:
   `src/repo_tasks_lease.py`, with the reasons in
   [`contributing/lease.md`](../contributing/lease.md) and its proof in
   `tests/integration/test_lease_integration.py`, which is run by hand on both systems since CI runs
   no integration tier. What was built otherwise than written above: over ssh the client's sign of
   life is asked for with `--client-alive 45` and not switched on by itself; the watts are the mean
   of what the asking run has read, not of the last 30 s of the machine; a run is one part.
   - [UNVERIFIED: `--client-alive` over a real ssh connection, the sensor server of a real machine,
     a system with systemd older than 253, and anything on the Linux machine.]
   - **Taking the lease into use on the Linux machine starts with a trial** of `--client-alive` over
     real ssh, with the sensor server.
   - [DEFERRED: a run whose inner process dies without a report is told as "it met its memory limit"
     (`outcome`, `ended.code is None`), whatever ended it, which can mislead whoever reads the
     record. Seen as a case on Windows; the same branch serves Linux.]
   - [DEFERRED: thinning old records; step 2 writes what there is to thin.]
   - [DEFERRED: priority. A ledger run lowers its own; a leased run keeps the normal one, and takes
     no slot that would lower it.]
   - [DEFERRED: the pilot in the private game repo takes the lease over from here.]
2. **The record of files and tests**, from the pytest plugin, and `inv test.report`: what grew
   slower or larger, what waited, what was hot.
3. **The ledger grants by memory and heat** on this machine, with the worker limit as a ceiling
   above it, behind the same switch as today.
4. **Parts**: cut by history, repeat only what has no result. Holds what the plan about resuming a
   gate asks for within one run. The pilot already runs in parts: its measured numbers for the
   length of a part and the memory of a worker replace the guesses here when they land.
5. **Another machine**: named in `~/.config/repo-tasks/machines.toml`, `--on <name>` first, the tree
   and the results as above. The pilot is deleted.
6. **The choice of machine by itself**, and the estimate of the wait.

**Beside this design, not in it: "these tests already passed on this content".** Two sessions tested
the same 182 files today on trees one merge apart. Step 2 writes the tree and the result of each
file, so a second run of the **same** tree can be told at once. Across two different trees it
depends on which tests a change reaches, which is the question of the plan about resuming a gate. It
gets built there, on this record.

## Decided, 2026-12-26

- [DECISION: no run may take the user's own machine past 70 C, a merge neither: "i don't like going
  over". It goes to the front of the queue, or to the other machine.]
- [DECISION: only a repo named in the user's configuration may send its code to another machine, for
  now. Never one under a client's root.]
- [DECISION: step 1 is built now, and the pilot uses it as soon as it is there.]

## Not verified

- [UNVERIFIED: that the kernel picks a marked test first when the whole machine runs out of memory.
  A process may mark itself without root; the rest was not provoked.]
- [UNVERIFIED: how often Windows' limit is met early because it counts promised memory: a worker was
  once seen to be promised 0.7 GB and to use 0.2.]
- [UNVERIFIED: the numbers for reserve, part length and heat. The first week of records sets them.]
