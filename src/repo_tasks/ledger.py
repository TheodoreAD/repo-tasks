"""A machine-wide ledger of how many test workers the runs on this machine may use at once.

Several agent sessions share one machine, each starting a test run, and together they starve the
cores and the memory: a suite that takes a minute alone takes ten when six start at the same moment.
This is the one place that says how much of the machine a run may take, ported from a game repo's
heavy-run limiter and cut down to what a generic package needs. **Advisory and opt-in**: a run only
counts when `REPO_TASKS_LEDGER` is set (`test.unit` and `test.related` go through it then, nothing
else does), and a run that cannot use it carries on without.

- **The budget comes from the OS**: 80% of the logical cores, or of the physical memory at 1 GiB a
  worker, whichever is fewer, at least 1. `REPO_TASKS_LEDGER_CAPACITY`, or a number in the file
  `capacity` of the state directory, overrides it, so one edit retunes every session.
- **The processor's temperature** moves that number, only on a machine whose own settings name a
  sensor (`repo_tasks.warmth`): up while it is cool, down while it is warm, nothing new at the line.
  A number forced by `REPO_TASKS_LEDGER_CAPACITY` is not moved.
- **A slot is a file** in the state directory, created with `O_EXCL` (atomic on every OS), holding
  the owner's pid, label and the workers it was **granted**; the directory is the ledger of what is
  spent. At most as many slots as the budget has workers, since a run needs one.
- **A grant**: the run at the head of the queue takes what is left of the budget, at most what it
  asked for and at most `REPO_TASKS_MAX_WORKERS` (default half the budget, so two runs can always
  share), and waits while less than a quarter of what it wants is free. A run alone takes the cap.
  Waiters are served in the order they arrived.
- **A run never starts without a slot.** It waits as long as it takes, says every 20 s what it waits
  for, and tries a state directory that cannot be read or written again. A holder whose process is
  gone, or that has held for six hours (a pid reused by something else), is reaped by the next run
  that looks, and so is a file that was never finished being written.
- **The other two answers are asked for**, by `[ledger] on-timeout` in `repo-tasks.toml` or
  `REPO_TASKS_LEDGER_ON_TIMEOUT`, after `REPO_TASKS_LEDGER_TIMEOUT` seconds (default 1800): `"run"`
  says so and runs anyway (at once where the directory is unusable), `"fail"` exits 3.
- **First in line.** A run that others wait behind (a merge) asks with `first=True`: it is queued
  ahead of every other waiter and does not start on less than a quarter of the budget.
- **Holders give way to it.** While a first run waits, or runs on fewer workers than it asked for, a
  holder that is not first gives up what that run lacks, down to one worker, between two of its
  commands (`ask_again`). A holder at one worker keeps it, since a run that seems to hang is worse.
  What a first run that already holds a slot is short of goes to no other run, and the processes it
  starts may take it: they are the ones that run its commands.
- **Priority.** Off Windows, a run that takes a slot lowers its own process priority (nice +10) and
  its children inherit it. On Windows it does not: below normal, every process a run started could
  wait seconds to start on an idle machine. `REPO_TASKS_LEDGER_LOWER_PRIORITY` set to 1 or 0 chooses
  either way.
- **Full speed.** Apart from the priority, and with the ledger off too, a test run that asks for it
  switches Windows' power throttling off for its own processes (`repo_tasks_pytest.full_speed`).
- **Nesting**: a holder sets `REPO_TASKS_LEDGER_HELD` and `REPO_TASKS_LEDGER_WORKERS`, which its
  children see, so a task calling a task does not wait for a second slot, and starts no more
  workers than the holder was granted.
- **Who takes a slot**: `test.unit` and `test.related` for their pytest run; `quality.check`,
  `precommit` and `related` from their first step to the end of the process; a `pytest` started by
  hand, through the plugin in `repo_tasks_pytest`; and a repo's own heavy task, through `slot`.

Memory is not counted here. `lease run` (`repo_tasks_lease`) promises it, and lives beside this one
without either waiting for the other: `contributing/lease.md`, "Beside the ledger".

Where it lives: `$XDG_STATE_HOME/repo-tasks/ledger`, else `~/.local/state/repo-tasks/ledger`, on
every OS — the family follows the XDG directories on Windows too, and a slot is state, not cache.
Everything that varies is a parameter: the directory, the clock, the liveness probe, the machine's
facts and the environment, so the unit tier tests it without sleeping and without touching the real
home. `inv doctor` says who holds what. `contributing/related-tests.md` has the reasoning and what
was left out of the port.
"""

import atexit
import contextlib
import json
import math
import os
import sys
import time
from collections.abc import Callable, Generator, MutableMapping
from dataclasses import dataclass
from pathlib import Path

from invoke import Exit

from repo_tasks_pytest.full_speed import run_at_full_speed

from .projects import ledger_on_timeout
from .warmth import Look, Warmth, default_warmth

ENABLE_ENV = "REPO_TASKS_LEDGER"
CAPACITY_ENV = "REPO_TASKS_LEDGER_CAPACITY"
TIMEOUT_ENV = "REPO_TASKS_LEDGER_TIMEOUT"
DIR_ENV = "REPO_TASKS_LEDGER_DIR"
MAX_WORKERS_ENV = "REPO_TASKS_MAX_WORKERS"
ON_TIMEOUT_ENV = "REPO_TASKS_LEDGER_ON_TIMEOUT"
LOWER_PRIORITY_ENV = "REPO_TASKS_LEDGER_LOWER_PRIORITY"
# The exit code of a run that stopped for want of a slot, apart from a failing check's 1.
TIMEOUT_EXIT = 3
HELD_ENV = "REPO_TASKS_LEDGER_HELD"
WORKERS_ENV = "REPO_TASKS_LEDGER_WORKERS"

# Policy, not machine facts. The user's ceiling (2026-12-12: "it's ok to use up to 80 percent of
# cpu", "don't hard code slots, use some os thing to determine it"): the cores and the memory come
# from the OS, and these say what share of them a run may take and what one worker costs.
CPU_CEILING = 0.8
# A pytest worker's footprint, measured at about 0.5 GB in the game repo, doubled for the heavy tests.
WORKER_BYTES = 1 << 30
# A run starts once this share of the workers it wants is free (a lone run always starts).
MIN_SHARE = 0.25
# What a run that is first in line is owed of the whole budget.
FIRST_SHARE = 0.25
DEFAULT_TIMEOUT = 1800.0
# A holder that has run this long is taken for a pid reused by something else.
MAX_AGE = 6 * 3600.0
# A file that is still empty or unreadable after this long was abandoned half-written.
GRACE = 5.0
POLL = 1.0
REPORT_EVERY = 20.0
_CAPACITY_FILE = "capacity"
_TRUE = frozenset({"1", "true", "yes", "on"})
_FALSE = frozenset({"0", "false", "no", "off"})


class SlotTimeoutError(Exit):
    """No slot became free in time, and this run is one that stops then."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code=TIMEOUT_EXIT)


def on_timeout(env: MutableMapping[str, str], root: Path | None = None) -> str:
    """What a run does about a slot it cannot get: `REPO_TASKS_LEDGER_ON_TIMEOUT` if set, else the
    repo's `[ledger] on-timeout`. "wait" (the default, and what any other value of the variable
    means) never goes without one, "run" goes ahead after the timeout, "fail" stops there."""
    if chosen := env.get(ON_TIMEOUT_ENV, "").strip().lower():
        return chosen if chosen in {"run", "fail"} else "wait"
    return ledger_on_timeout(root or Path())


@dataclass(frozen=True)
class Machine:
    """What the OS says this machine has."""

    cores: int
    memory: int | None  # bytes of physical memory; None when the OS would not say


@dataclass(frozen=True)
class Grant:
    """A slot taken: the file that holds it and the workers the run may start."""

    path: Path
    workers: int


def enabled(env: MutableMapping[str, str] | None = None) -> bool:
    """Whether this machine has asked for the ledger. Off unless `REPO_TASKS_LEDGER` is set, because
    the documented behaviour of `test.unit` is to start its workers at once, and a departure from it
    is the user's to opt into, in the environment that reaches every session."""
    source = os.environ if env is None else env
    return source.get(ENABLE_ENV, "").strip().lower() in _TRUE


def state_dir(env: MutableMapping[str, str], home: Path) -> Path:
    """The ledger's directory: `$REPO_TASKS_LEDGER_DIR` if set (tests, an unusual machine), else under
    `$XDG_STATE_HOME`, else `<home>/.local/state`. Takes the environment and the home as arguments, so
    the caller says which: nothing here reaches `Path.home()` on its own."""
    if override := env.get(DIR_ENV):
        return Path(override)
    base = env.get("XDG_STATE_HOME")
    return (Path(base) if base else home / ".local" / "state") / "repo-tasks" / "ledger"


def physical_memory() -> int | None:
    """The machine's physical memory in bytes, from the OS; None when it cannot say."""
    if sys.platform == "win32":
        return _windows_memory()
    try:
        return os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (ValueError, OSError, AttributeError):
        return None


def detect_machine() -> Machine:
    return Machine(cores=os.cpu_count() or 2, memory=physical_memory())


def budget(machine: Machine) -> int:
    """The workers all runs may spend at once: the ceiling's share of the cores or of the memory (at
    one worker per `WORKER_BYTES`), whichever is fewer. At least 1."""
    by_cpu = int(machine.cores * CPU_CEILING)
    by_memory = int(machine.memory * CPU_CEILING // WORKER_BYTES) if machine.memory else by_cpu
    return max(1, min(by_cpu, by_memory))


def grant_for(want: int, claimed: list[int], total: int, least: int = 1) -> int | None:
    """The workers a run that wants `want` may take now, or None to wait. `claimed` is what each
    live holder was granted. Nobody holding means the run takes what it wants, within the budget;
    otherwise what is left of the budget, at most `want`, and not until a quarter of `want` is left,
    or `least` of them (as far as it wants that many)."""
    if not claimed:
        return max(1, min(want, total))
    left = total - sum(max(1, workers) for workers in claimed)
    floor = max(1, min(least, want), math.ceil(want * MIN_SHARE))
    return min(want, left) if left >= floor else None


def _positive(text: str | None) -> int | None:
    try:
        number = float(text or "")
    except ValueError:
        return None
    return int(number) if number >= 1 else None


def pid_alive(pid: int) -> bool:
    """Whether a process with this pid exists. Not `os.kill(pid, 0)` on Windows, where any signal
    other than the two console events terminates the process."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        return _windows_alive(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _windows_alive(pid: int) -> bool:  # pragma: no cover - exercised on Windows only
    import ctypes  # noqa: PLC0415  (only Windows has the library this needs)
    from ctypes import wintypes  # noqa: PLC0415

    # The checker targets Linux, where ctypes has none of the Windows-only names used below.
    # pyrefly: ignore[missing-attribute]
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        # pyrefly: ignore[missing-attribute]
        return ctypes.get_last_error() == 5  # access denied: it exists
    try:
        code = wintypes.DWORD()
        return bool(kernel32.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def _windows_memory() -> int | None:  # pragma: no cover - exercised on Windows only
    import ctypes  # noqa: PLC0415

    class _Status(ctypes.Structure):
        _fields_ = [  # ctypes wants a plain list
            ("length", ctypes.c_ulong),
            ("load", ctypes.c_ulong),
            ("total_physical", ctypes.c_ulonglong),
            ("free_physical", ctypes.c_ulonglong),
            ("total_page_file", ctypes.c_ulonglong),
            ("free_page_file", ctypes.c_ulonglong),
            ("total_virtual", ctypes.c_ulonglong),
            ("free_virtual", ctypes.c_ulonglong),
            ("free_extended", ctypes.c_ulonglong),
        ]

    status = _Status()
    status.length = ctypes.sizeof(status)
    # pyrefly: ignore[missing-attribute]
    ok = ctypes.WinDLL("kernel32").GlobalMemoryStatusEx(ctypes.byref(status))
    return int(status.total_physical) if ok else None


class Ledger:
    """The slot files in one directory, read and written through an injected clock, liveness probe
    and machine. Nothing here sleeps or prints: waiting is `hold`'s job, so a test can step the
    clock instead of waiting on it."""

    def __init__(
        self,
        directory: Path,
        *,
        clock: Callable[[], float] = time.time,
        alive: Callable[[int], bool] = pid_alive,
        machine: Machine | None = None,
        env: MutableMapping[str, str] | None = None,
        pid: int | None = None,
        warmth: Warmth | None = None,
    ) -> None:
        self.directory = directory
        self._clock = clock
        self._alive = alive
        self._machine = machine
        self._env: MutableMapping[str, str] = os.environ if env is None else env
        self.pid = os.getpid() if pid is None else pid
        self._warmth = warmth

    def now(self) -> float:
        """The ledger's clock, which a wait is measured on, so a test steps one clock and sleeps never."""
        return self._clock()

    # -- the budget -------------------------------------------------------------------------

    def capacity(self) -> int:
        """The workers all runs may spend at once: the environment, else the fixed number, which is
        the `capacity` file or what the OS says (`budget`), moved by the processor's temperature where
        this machine asks for that."""
        if forced := _positive(self._env.get(CAPACITY_ENV)):
            return forced
        look = self.warmth()
        return look.level if look else self._fixed()

    def warmth(self) -> Look | None:
        """What the temperature says now, None where it has no say."""
        if self._warmth is None or _positive(self._env.get(CAPACITY_ENV)):
            return None
        return self._warmth.look(self.directory, self._clock(), self._fixed(), budget(self._detected()))

    def _detected(self) -> Machine:
        self._machine = self._machine or detect_machine()
        return self._machine

    def _fixed(self) -> int:
        with contextlib.suppress(OSError):
            if from_file := _positive((self.directory / _CAPACITY_FILE).read_text(encoding="utf-8").strip()):
                return from_file
        return budget(self._detected())

    def _hot(self) -> bool:
        look = self.warmth()
        return look is not None and look.hot

    def worker_cap(self) -> int:
        """The most workers one run may ask for: half the budget, so two can always share."""
        total = self.capacity()
        return max(1, min(_positive(self._env.get(MAX_WORKERS_ENV)) or math.ceil(total / 2), total))

    # -- reading ----------------------------------------------------------------------------

    def _read(self, path: Path) -> dict[str, object] | None:
        try:
            data: object = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def _stale(self, path: Path) -> bool:
        """Whether the file at `path` belongs to nobody: its owner is gone, it has been held too long,
        or it was never finished being written."""
        data = self._read(path)
        try:
            age = self._clock() - path.stat().st_mtime
        except OSError:
            return False  # gone already
        if data is None:
            return age > GRACE
        pid, since = data.get("pid"), data.get("since")
        held = self._clock() - since if isinstance(since, int | float) else age
        return not isinstance(pid, int) or not self._alive(pid) or held > MAX_AGE

    def holders(self) -> list[dict[str, object]]:
        """The live slot holders, as they wrote themselves."""
        read = ((path, self._read(path)) for path in sorted(self.directory.glob("slot-*.json")))
        return [{**data, "file": path.name} for path, data in read if data is not None and not self._stale(path)]

    def claimed(self) -> list[int]:
        """The workers each live holder was granted (one that never said counts as one)."""
        return [_workers(holder) for holder in self.holders()]

    def waiting(self) -> list[tuple[float, int]]:
        """The live waiters in the order they are served, as (since, pid): those first in line, then
        the rest, each by arrival."""
        queue: list[tuple[bool, float, int]] = []
        for path in (self.directory / "waiting").glob("*.json"):
            data = self._read(path)
            if data is not None and not self._stale(path):
                since, pid = data.get("since"), data.get("pid")
                queue.append(
                    (
                        data.get("first") is not True,
                        float(since) if isinstance(since, int | float) else 0.0,
                        pid if isinstance(pid, int) else 0,
                    )
                )
        return [(since, pid) for _, since, pid in sorted(queue)]

    # -- writing ----------------------------------------------------------------------------

    def reap(self) -> None:
        """Remove the files nobody owns. Under a short mutex, so two reapers cannot delete a file the
        other has just replaced; a mutex older than 30 s was left by a crash and is dropped."""
        mutex = self.directory / "reap.lock"
        try:
            fd = os.open(mutex, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        # Windows answers PermissionError, not FileExistsError, for a file another process is deleting.
        except (FileExistsError, PermissionError):
            with contextlib.suppress(OSError):
                if self._clock() - mutex.stat().st_mtime > 30:
                    mutex.unlink()
            return
        os.close(fd)
        try:
            for path in [*self.directory.glob("slot-*.json"), *(self.directory / "waiting").glob("*.json")]:
                if self._stale(path):
                    _remove(path)
        finally:
            _remove(mutex)

    def _owed(self) -> int:
        """The workers that runs first in line hold a slot for and are still short of."""
        total = self.capacity()
        return sum(max(0, min(_wish(held), total) - _workers(held)) for held in self.holders() if held.get("first"))

    def _short(self) -> int:
        """The workers that runs first in line lack and nobody has free: what a holder that is not
        first gives up."""
        total = self.capacity()
        waiting = (self._read(path) for path in (self.directory / "waiting").glob("*.json"))
        wanted = sum(
            min(_wish(ticket), total)
            for ticket in waiting
            if ticket is not None and ticket.get("first") is True and self._runs(ticket.get("pid"))
        )
        return wanted + self._owed() - max(0, total - sum(self.claimed()))

    def _over_warmth(self) -> int:
        """The workers out beyond what the temperature now allows."""
        look = self.warmth()
        return sum(self.claimed()) - look.level if look else 0

    def _runs(self, pid: object) -> bool:
        return isinstance(pid, int) and self._alive(pid)

    def enqueue(self, label: str, *, first: bool = False, want: int = 0) -> Path:
        """Take a place in the queue. Raises OSError when the directory cannot be written."""
        (self.directory / "waiting").mkdir(parents=True, exist_ok=True)
        ticket = self.directory / "waiting" / f"{self.pid}.json"
        record = {"pid": self.pid, "label": label, "since": self._clock(), "first": first, "want": want}
        ticket.write_text(json.dumps(record), encoding="utf-8")
        return ticket

    def acquire(self, label: str, want: int, *, first: bool = False) -> Grant | None:
        """Take a slot now if this run is first in the queue and enough of the budget is free, else
        None. Does not wait. Raises OSError when the directory cannot be written."""
        (self.directory / "waiting").mkdir(parents=True, exist_ok=True)
        self.reap()
        queue = self.waiting()
        if queue and queue[0][1] != self.pid:
            return None
        total = self.capacity()
        holding = self.claimed()
        if self._hot():
            if holding:
                return None
            want = 1
        if len(holding) >= total:
            return None
        spoken_for = 0 if first or not holding else self._owed()
        claims = [*holding, spoken_for] if spoken_for else holding
        offer = grant_for(want, claims, total, math.ceil(total * FIRST_SHARE) if first else 1)
        if offer is None:
            return None
        record = {"pid": self.pid, "label": label, "since": self._clock(), "workers": offer, "first": first}
        record["want"] = min(want, total)
        for index in range(total):
            path = self.directory / f"slot-{index}.json"
            try:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except (FileExistsError, PermissionError):  # as in reap(): taken, or just being freed
                continue
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(record, handle)
            return Grant(path, offer)
        return None

    def top_up(self, want: int | None, owner: int | None = None) -> int | None:
        """Set a slot's grant anew between two commands, and return it; None when there is no such
        slot. The slot is this process's, or `owner`'s when a run first in line asks through a process
        it started. A holder that is not first gives up what a first run lacks, down to one worker.
        Otherwise the grant only goes up, never past `want` (else what the slot was taken for, else
        the per-run cap) or the budget, and only as the head of the queue: whoever is waiting is
        served first, unless this run is first in line. Raises OSError when the directory cannot be
        written."""
        owner = self.pid if owner is None else owner
        mine = next((held for held in self.holders() if held.get("pid") == owner), None)
        first = mine is not None and mine.get("first") is True
        if mine is None or (owner != self.pid and not first):
            return None
        current = _workers(mine)
        path = self.directory / str(mine.pop("file"))
        if not first and current > 1 and (short := max(self._short(), self._over_warmth())) > 0:
            return self._rewrite(path, mine, max(1, current - short))
        if self._hot():
            return current
        ticket = self.enqueue(str(mine.get("label")), first=first)
        try:
            self.reap()
            queue = self.waiting()
            if queue and queue[0][1] != self.pid:
                return current
            left = self.capacity() - (sum(self.claimed()) - current) - (0 if first else self._owed())
            offer = min(want or _positive(str(mine.get("want"))) or self.worker_cap(), left)
            return self._rewrite(path, mine, offer) if offer > current else current
        finally:
            _remove(ticket)

    def _rewrite(self, path: Path, record: dict[str, object], workers: int) -> int:
        """Replace a slot's file with the same record on `workers`, whole or not at all."""
        partial = path.with_name(f"{path.name}.{self.pid}.tmp")
        partial.write_text(json.dumps({**record, "workers": workers}), encoding="utf-8")
        partial.replace(path)
        return workers

    def release(self, grant: Grant) -> None:
        _remove(grant.path)

    def holding(self) -> list[str]:
        """Who holds slots, one phrase each: the process, what it runs, its workers and how long."""
        found: list[str] = []
        for held in self.holders():
            since = held.get("since")
            age = self._clock() - since if isinstance(since, int | float) else 0.0
            found.append(f"pid {held.get('pid')} {held.get('label')} {_workers(held)} worker(s) for {age:.0f} s")
        return found

    def status_lines(self) -> list[str]:
        lines = [
            f"directory: {self.directory}",
            f"capacity: {sum(self.claimed())} of {self.capacity()} workers spent",
        ]
        if look := self.warmth():
            lines.append(f"  {describe(look)}")
        lines.extend(f"  holding: {held}" for held in self.holding())
        lines.append(f"  waiting: {len(self.waiting())}")
        return lines


def _workers(holder: dict[str, object]) -> int:
    value = holder.get("workers")
    return max(1, int(value)) if isinstance(value, int | float) else 1


def _wish(record: dict[str, object]) -> int:
    """The workers a slot or a ticket asked for, 0 where it does not say."""
    value = record.get("want")
    return int(value) if isinstance(value, int | float) else 0


def _restore(env: MutableMapping[str, str], previous: dict[str, str | None]) -> None:
    for name, before in previous.items():
        if before is None:
            env.pop(name, None)
        else:
            env[name] = before


def _remove(path: Path) -> None:
    with contextlib.suppress(OSError):
        path.unlink()


def _say(line: str) -> None:
    """Print a line now: a run that waits is often read through a pipe, which would hold it back."""
    print(line, flush=True)


def describe(look: Look) -> str:
    """The temperature's part of a status line."""
    if look.temperature is None:
        return "no temperature read, so the fixed number"
    return f"processor at {look.temperature:.0f} C" + (", nothing new at its line" if look.hot else "")


def _waiting_for(ledger: Ledger, label: str, problem: OSError | None) -> str:
    """The line a waiting run says: what keeps it, and who holds the workers."""
    if problem is not None:
        return (
            f"[ledger] cannot write {ledger.directory} ({problem}), which no wait for a slot mends: let this run"
            f" write that folder (a sandbox has to be given it). Waiting, not running without a slot [{label}]"
        )
    spent, total = sum(ledger.claimed()), ledger.capacity()
    held = "; ".join(ledger.holding()) or "nobody"
    queue = [pid for _, pid in ledger.waiting()]
    ahead = queue.index(ledger.pid) if ledger.pid in queue else 0
    state = f"{spent} of {total} workers spent" + (f", {ahead} ahead in the queue" if ahead else "")
    if look := ledger.warmth():
        state += f", {describe(look)}"
    return f"[ledger] waiting for a slot ({state}) [{label}]; held by {held}"


def _take(
    ledger: Ledger,
    label: str,
    want: int,
    *,
    timeout: float,
    poll: float,
    sleep: Callable[[float], object],
    out: Callable[[str], object],
    first: bool,
    then: str,
) -> Grant | None:
    """Wait for a slot: queue up, then try each `poll` seconds until one is granted or `timeout`
    passes on the ledger's own clock. Returns None, having said why, when it cannot or does not
    get one. `then` is `on_timeout`'s answer: under "wait" there is no timeout, and only "run" gives
    up on a directory that cannot be read or written. The queue ticket is always removed."""
    waits = then == "wait"
    started = ledger.now()
    last_report = -REPORT_EVERY
    ticket: Path | None = None
    try:
        while True:
            grant, problem = None, None
            try:
                ticket = ticket or ledger.enqueue(label, first=first, want=want)
                grant = ledger.acquire(label, want, first=first)
            except OSError as error:
                if then == "run":
                    out(f"[ledger] unavailable ({error}); running without a slot")
                    return None
                problem = error
            if grant is not None:
                return grant
            waited = ledger.now() - started
            if waited > timeout and not waits:
                if then == "fail":
                    raise SlotTimeoutError(f"[ledger] no slot in {timeout:.0f} s; not running [{label}]")
                out(f'[ledger] no slot in {timeout:.0f} s; running anyway, as on-timeout = "run" asks [{label}]')
                return None
            if waited - last_report >= REPORT_EVERY:
                if waits and last_report < 0:
                    out(
                        f"[ledger] not starting without a slot, however long that takes: the workers are this"
                        f" machine's limit. {ON_TIMEOUT_ENV}=run goes ahead after {timeout:.0f} s [{label}]"
                    )
                last_report = waited
                out(_waiting_for(ledger, label, problem))
            sleep(poll)
    finally:
        if ticket is not None:
            _remove(ticket)


@contextlib.contextmanager
def hold(
    label: str,
    *,
    ledger: Ledger,
    want: int | None = None,
    timeout: float | None = None,
    poll: float = POLL,
    sleep: Callable[[float], object] = time.sleep,
    out: Callable[[str], object] = _say,
    environ: MutableMapping[str, str] | None = None,
    first: bool = False,
    then: str | None = None,
) -> Generator[Grant | None]:
    """Hold a slot for the body, waiting for one first. Yields the grant, or None when the run goes
    ahead without one: nested inside a holder, or, under `then="run"`, past the timeout or with the
    directory unusable. `then` defaults to `on_timeout`'s answer.
    `want` is the workers the run would like (default: the per-run cap).

    The body's own exceptions pass through untouched and the slot is released either way. While
    held, `REPO_TASKS_LEDGER_HELD` and `REPO_TASKS_LEDGER_WORKERS` are set in `environ` for the
    run's children, and restored after."""
    env = os.environ if environ is None else environ
    if env.get(HELD_ENV):
        yield None  # a holder's child: the slot is already taken
        return
    wait = timeout if timeout is not None else float(_positive(env.get(TIMEOUT_ENV)) or DEFAULT_TIMEOUT)
    wished = want or ledger.worker_cap()
    chosen = on_timeout(env) if then is None else then
    grant = _take(ledger, label, wished, timeout=wait, poll=poll, sleep=sleep, out=out, first=first, then=chosen)
    previous = {name: env.get(name) for name in (HELD_ENV, WORKERS_ENV)}
    if grant is not None:
        env[HELD_ENV] = str(os.getpid())
        env[WORKERS_ENV] = str(grant.workers)
    try:
        yield grant
    finally:
        if grant is not None:
            _restore(env, previous)
            ledger.release(grant)


def held_workers(env: MutableMapping[str, str] | None = None) -> int | None:
    """The workers the run holding a slot above this one was granted, or None outside one."""
    source = os.environ if env is None else env
    return _positive(source.get(WORKERS_ENV)) if source.get(HELD_ENV) else None


def ask_again(want: int | None, *, ledger: Ledger, env: MutableMapping[str, str] | None = None) -> int | None:
    """Between two commands of a run under a slot: the workers the next one may start. More where
    some have freed since (a run granted 2 while others held the rest would otherwise keep 2 long
    after they had gone), fewer where a run first in line lacks them. The holding process asks for
    its own slot; a process it started asks only for a first run's, and otherwise has what its
    parent was granted. None outside a slot."""
    source = os.environ if env is None else env
    held = held_workers(source)
    holder = _positive(source.get(HELD_ENV))
    if held is None or holder is None:
        return held
    with contextlib.suppress(OSError):
        if offer := ledger.top_up(want, owner=holder):
            source[WORKERS_ENV] = str(offer)
            return offer
    return held


def lowers_priority(env: MutableMapping[str, str], platform: str = sys.platform) -> bool:
    """Whether a run under a slot lowers its priority: `REPO_TASKS_LEDGER_LOWER_PRIORITY` where it
    says yes or no, else everywhere but Windows, where a process below normal can wait seconds to
    start while the processor is idle. See `contributing/related-tests.md`."""
    chosen = env.get(LOWER_PRIORITY_ENV, "").strip().lower()
    if chosen in _TRUE:
        return True
    if chosen in _FALSE:
        return False
    return platform != "win32"


def lower_priority() -> None:
    """Lower this process's priority where `lowers_priority` says to, which the processes it starts
    inherit. Best effort, and there is no way back up on POSIX, so only a process that ends with its
    run should call it."""
    if not lowers_priority(os.environ):
        return
    if sys.platform == "win32":
        _windows_below_normal()
        return
    with contextlib.suppress(OSError):
        os.nice(10)


def _windows_below_normal() -> None:  # pragma: no cover - exercised on Windows only
    import ctypes  # noqa: PLC0415
    from ctypes import wintypes  # noqa: PLC0415

    # pyrefly: ignore[missing-attribute]
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), 0x4000)  # BELOW_NORMAL_PRIORITY_CLASS


@contextlib.contextmanager
def slot(label: str, want: int | None = None, *, first: bool = False) -> Generator[int]:
    """For a repo's own heavy task: hold a slot for the body, or for a function it decorates, and
    yield the workers the body may start.

        with slot("maps.lint", want=1):
            ...
        with slot("balance") as workers, ProcessPoolExecutor(workers) as pool:
            ...

    Takes nothing where the ledger is off (yields `want`, else the per-run cap) or inside a holder
    (yields what the holder has, at most `want`). `first` puts the run at the head of the queue, for
    one that other work waits behind.

    Where full speed is asked for, the body runs on every core of a Windows machine, ledger or not
    (`repo_tasks_pytest.full_speed`); processes it starts ask for themselves, with
    `run_at_full_speed` as their initializer."""
    run_at_full_speed()
    ledger = default_ledger()
    if not enabled():
        yield want or ledger.worker_cap()
        return
    with hold(label, ledger=ledger, want=want, first=first) as grant:
        if grant is not None:
            lower_priority()
            yield grant.workers
            return
        granted = held_workers()
        yield min(want or granted, granted) if granted else want or ledger.worker_cap()


def hold_for_the_run(
    label: str,
    want: int | None = None,
    *,
    ledger: Ledger | None = None,
    environ: MutableMapping[str, str] | None = None,
    at_exit: Callable[[Callable[[], object]], object] = atexit.register,
    lower: Callable[[], None] = lower_priority,
) -> None:
    """Take a slot now and keep it until this process ends: for a gate, whose steps are separate
    tasks with no body around them all. Does nothing where the ledger is off or a slot is already
    held. A process that is killed leaves its slot to be reaped by the next run that looks."""
    env = os.environ if environ is None else environ
    if not enabled(env) or env.get(HELD_ENV):
        return
    holding = hold(label, ledger=ledger or default_ledger(), want=want, environ=env)
    grant = holding.__enter__()
    if grant is None:
        # It has waited as long as it will. The later steps must not each wait again.
        env[HELD_ENV] = str(os.getpid())
        return
    at_exit(lambda: holding.__exit__(None, None, None))
    lower()


def default_ledger() -> Ledger:
    """The ledger for this process: the environment and the real home, read now."""
    home = Path.home()
    return Ledger(state_dir(os.environ, home), warmth=default_warmth(dict(os.environ), home, _say))
