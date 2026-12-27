# The lease

`lease run` promises a command an amount of memory, holds it to that and records the run. The code
is `src/repo_tasks_lease.py`; how to use it is in the README; the larger design it is the first step
of is
[`plans/2026-12-26-test-load-over-all-machines.md`](../plans/2026-12-26-test-load-over-all-machines.md).

## One file, standard library, beside the package

It is its own top-level module and not part of `repo_tasks`, because importing anything under
`repo_tasks` builds the whole task collection and needs invoke. A file that needs only Python can be
copied to another machine and started there. It is reached as the console script `lease`, not as an
invoke task: the command after `--` is another program's argument list, which invoke cannot pass on,
and the far machine may have no invoke.

## The limit is put in place from inside

The command is not started by the holder but by a second process of the same file, which first gets
under the limit, reads back that it holds, says so, and waits for `go`.

- **Windows.** The process joins a named job object itself. Assigning it from outside after the
  start leaves a gap, and a venv's `python.exe` is a launcher that starts the real interpreter at
  once, which would be outside the job. The job ends its processes when its last handle closes, so a
  holder that dies takes them with it.
- **Linux.** It is started by `systemd-run --user --scope` with `MemoryMax` and no swap, and reads
  `memory.max` of its own cgroup. A scope outlives whoever started it, so this process ends
  everything when the holder lets go of its stdin.

Both also end everything 15 s after the lease's end time, in case the holder hangs.

A machine that cannot set the limit gives no lease: exit 75, never a run without one.

## Telling "ended by its limit" from a red test

- **Linux** counts the processes the kernel ended in the scope (`memory.events`). The first one ends
  the whole run: a test worker that is gone makes the rest of the result worth nothing.
  `OOMPolicy=continue` keeps systemd from stopping the scope before the count is read.
- **Windows** refuses the allocation instead, and the program sees a `MemoryError` or whatever it
  makes of one. The job reports the refusal to a completion port; its peak is read as well, in case
  the message is not sent. One large refused block leaves the peak far under the limit, so the peak
  alone would call it a red test. A command that met the limit and still exits 0 passes.

## Who is alive

The holder of a lease, and whoever waits in line, keeps the operating system's lock on its file. The
lock goes with the process however it ends, so the next to look removes the file. A pid would be
reused by something else. Windows' locks also stop readers, so the locked byte is at 1 GiB, behind
anything written.

Looking at the leases, subtracting and writing the new one happen under one more lock, so two that
ask at once cannot see the same memory.

## What counts as free

Available memory, less the reserve, less what each live lease was promised and does not use. What a
lease uses is read from the run itself: `anon` of its scope on Linux (file cache is given back), the
private working set of the job's processes on Windows. A lease that cannot be read counts with all
it was promised. On Windows the same sum is made against the memory the system can still promise,
and the smaller counts.

## Over ssh

`--client-alive` is a flag the caller passes. Switching it on by `SSH_CONNECTION` was rejected: a
command typed into an ssh shell has no client sending signs of life and would be ended after 45 s.

On Windows a child process that looks at a pipe somebody is reading waits until the read returns, so
with `--client-alive` every child is started with its stdin closed or its own. A `git rev-parse`
without that held a run back for as long as the client was silent.

## Beside the ledger

The ledger (`repo_tasks.ledger`) counts workers and waits for slots; the lease counts memory and
waits for leases. Until the ledger grants by memory too, each must not wait for the other:

- A command under a lease gets `REPO_TASKS_LEDGER_HELD` and `REPO_TASKS_LEDGER_WORKERS`, so it takes
  no slot. Whoever holds a lease therefore never waits for one.
- A `lease run` inside a slot asks for no more workers than the slot was granted. It may wait for
  memory while holding the slot, and whoever holds that memory needs no slot to finish.
- A `lease run` inside a lease takes none and runs under the outer one.

Ledger runs' memory is seen only as far as it is already used.

## Not built

Step 1 of the plan only: no parts, no record per test or file, no thinning of old records, no choice
of machine. The watts that the heat rule averages are those the asking run has read itself in the
last 30 s, since nothing is left running to have read more.
