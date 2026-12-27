"""`lease run`: one command under a promise of memory, with a hard limit of the operating system behind
it and a line in a record for what it did.

One file that needs nothing but the standard library, so it can be copied to another machine and
started there with that machine's own Python. `contributing/lease.md` has the reasons.
"""

import argparse
import contextlib
import ctypes
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import tomllib
import urllib.request
from collections.abc import Callable, Generator, Sequence
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import IO, NoReturn

# The two codes that are the lease's own. A command that exits with one of them is reported as 1, so
# that neither is ever mistaken for the command's result, and neither is ever 0.
NOT_RUN_EXIT = 75  # EX_TEMPFAIL: nothing was started
LIMIT_EXIT = 76  # the run was ended by its limit of memory or time, or because it was stopped

MB = 1 << 20
# The reserve where the machine's settings name none: an eighth of the memory, and at least this.
RESERVE_FLOOR_MB = 4096
# The share of the logical cores that all leases together may hold as workers.
CPU_CEILING = 0.8


class SettingsError(Exception):
    """The machine's settings file says something that cannot be obeyed."""


# -- the machine's own settings --------------------------------------------------------------------


@dataclass(frozen=True)
class Settings:
    """What `lease.toml` says about this machine. None means the default."""

    reserve_mb: int | None = None
    max_workers: int | None = None
    max_memory_mb: int | None = None
    heat_line_c: float | None = None
    heat_add_below_watts: float | None = None
    # Where temperature and watts are read: ids in the JSON of a sensor server at `sensor_url`, or
    # without a url, files that hold millidegrees and microwatts, as Linux's hwmon does.
    sensor_url: str | None = None
    temperature_sensor: str | None = None
    watts_sensor: str | None = None

    def reserve(self, total_mb: int) -> int:
        return self.reserve_mb if self.reserve_mb is not None else max(total_mb // 8, RESERVE_FLOOR_MB)

    def workers(self, cores: int) -> int:
        return self.max_workers if self.max_workers is not None else max(1, int(cores * CPU_CEILING))


_KEYS = {
    ("", "reserve-mb"): ("reserve_mb", int),
    ("", "max-workers"): ("max_workers", int),
    ("", "max-memory-mb"): ("max_memory_mb", int),
    ("heat", "line-c"): ("heat_line_c", float),
    ("heat", "add-below-watts"): ("heat_add_below_watts", float),
    ("heat", "url"): ("sensor_url", str),
    ("heat", "temperature"): ("temperature_sensor", str),
    ("heat", "watts"): ("watts_sensor", str),
}


def config_dir(env: dict[str, str], home: Path) -> Path:
    base = env.get("XDG_CONFIG_HOME")
    return (Path(base) if base else home / ".config") / "repo-tasks"


def state_dir(env: dict[str, str], home: Path) -> Path:
    base = env.get("XDG_STATE_HOME")
    return (Path(base) if base else home / ".local" / "state") / "repo-tasks"


def parse_settings(text: str) -> Settings:
    """The settings in `text`. An unknown key is refused: a reserve that is misspelled must not leave
    the machine on the default without a word."""
    try:
        document = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise SettingsError(str(error)) from error
    flat: list[tuple[str, str, object]] = []
    for name, value in document.items():
        if isinstance(value, dict):
            flat.extend((name, key, inner) for key, inner in value.items())  # pyright: ignore[reportUnknownVariableType,reportUnknownArgumentType]
        else:
            flat.append(("", name, value))
    found: dict[str, object] = {}
    for table, key, value in flat:
        if (table, key) not in _KEYS:
            raise SettingsError(f"unknown setting {f'[{table}] ' if table else ''}{key}")
        field, kind = _KEYS[(table, key)]
        accepted = (int, float) if kind is float else kind
        if isinstance(value, bool) or not isinstance(value, accepted):
            raise SettingsError(f"{key} must be a {kind.__name__}, not {value!r}")
        if isinstance(value, int | float) and value < 0:
            raise SettingsError(f"{key} must not be negative")
        found[field] = value
    return Settings(
        reserve_mb=_whole(found.get("reserve_mb")),
        max_workers=_whole(found.get("max_workers")),
        max_memory_mb=_whole(found.get("max_memory_mb")),
        heat_line_c=_number(found.get("heat_line_c")),
        heat_add_below_watts=_number(found.get("heat_add_below_watts")),
        sensor_url=_text(found.get("sensor_url")),
        temperature_sensor=_text(found.get("temperature_sensor")),
        watts_sensor=_text(found.get("watts_sensor")),
    )


def _whole(value: object) -> int | None:
    return value if isinstance(value, int) else None


def _number(value: object) -> float | None:
    return float(value) if isinstance(value, int | float) else None


def _text(value: object) -> str | None:
    return value if isinstance(value, str) else None


def read_settings(path: Path) -> Settings:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return Settings()
    except OSError as error:
        raise SettingsError(str(error)) from error
    return parse_settings(text)


# -- what may be granted ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Request:
    memory_mb: int
    least_workers: int = 1
    most_workers: int = 1


@dataclass(frozen=True)
class Facts:
    """One reading of the machine. `commit_available_mb` is what Windows can still promise, and None
    where there is no such limit."""

    total_mb: int
    available_mb: int
    cores: int
    commit_available_mb: int | None = None


@dataclass(frozen=True)
class Held:
    """What one live lease was promised and uses now."""

    limit_mb: int
    workers: int
    used_mb: int = 0  # memory it holds, file cache apart
    committed_mb: int = 0  # Windows: what it has been promised by the system


def grantable_mb(facts: Facts, held: Sequence[Held], settings: Settings) -> int:
    """The memory a new lease may be promised now: available, less the reserve, less what live leases
    were promised and do not use yet. The smallest of the sums counts."""
    reserve = settings.reserve(facts.total_mb)
    sums = [facts.available_mb - reserve - sum(max(0, one.limit_mb - one.used_mb) for one in held)]
    if facts.commit_available_mb is not None:
        sums.append(facts.commit_available_mb - reserve - sum(max(0, one.limit_mb - one.committed_mb) for one in held))
    if settings.max_memory_mb is not None:
        sums.append(settings.max_memory_mb - sum(one.limit_mb for one in held))
    return max(0, min(sums))


def never_fits(request: Request, facts: Facts, settings: Settings) -> str | None:
    """Why this request cannot be granted on this machine however empty it is, or None."""
    most = facts.total_mb - settings.reserve(facts.total_mb)
    if settings.max_memory_mb is not None:
        most = min(most, settings.max_memory_mb)
    if request.memory_mb > most:
        return f"{request.memory_mb} MB is more than this machine ever gives a lease ({max(0, most)} MB)"
    workers = settings.workers(facts.cores)
    if request.least_workers > workers:
        return f"{request.least_workers} workers are more than this machine's {workers}"
    return None


def heat_of(temperature_c: float | None, watts: float | None, settings: Settings) -> str:
    """`cool` (a run may take more than its least), `warm` (its least only) or `hot` (nothing starts,
    but for one worker on an otherwise free machine). Without a heat line every machine is cool. A
    line whose sensors cannot be read is warm."""
    if settings.heat_line_c is None:
        return "cool"
    if temperature_c is not None and temperature_c > settings.heat_line_c:
        return "hot"
    if temperature_c is None:
        return "warm"
    if settings.heat_add_below_watts is None:
        return "cool"
    return "cool" if watts is not None and watts < settings.heat_add_below_watts else "warm"


def workers_for(
    request: Request, max_workers: int, held: Sequence[Held], *, others_wait: bool, heat: str
) -> int | None:
    """The workers a new lease gets, or None to wait. While others wait in line, a run gets at most
    half the machine, unless its least is more."""
    if heat == "hot":
        return 1 if not held and request.least_workers <= 1 else None
    most = min(request.most_workers, max_workers - sum(one.workers for one in held))
    if others_wait:
        most = min(most, max(request.least_workers, max_workers // 2))
    if heat == "warm":
        most = min(most, request.least_workers)
    return most if most >= request.least_workers else None


@dataclass(frozen=True)
class Answer:
    """`workers` when the request may run now, else `reason` for waiting."""

    workers: int | None
    reason: str = ""


def decide(
    request: Request, facts: Facts, held: Sequence[Held], settings: Settings, *, others_wait: bool, heat: str
) -> Answer:
    free = grantable_mb(facts, held, settings)
    if request.memory_mb > free:
        return Answer(None, f"{request.memory_mb} MB asked, {free} MB free, {len(held)} lease(s) out")
    workers = workers_for(request, settings.workers(facts.cores), held, others_wait=others_wait, heat=heat)
    if workers is None:
        why = "the processor is over its heat line" if heat == "hot" else "all workers are out"
        return Answer(None, f"{why}, {len(held)} lease(s) out")
    return Answer(workers)


def parse_workers(text: str) -> tuple[int, int]:
    """`4` or `1-4`, as (least, most)."""
    first, dash, second = text.partition("-")
    least = int(first)
    most = int(second) if dash else least
    if not 1 <= least <= most:
        raise ValueError(f"not a count of workers or a range: {text!r}")
    return least, most


# -- reading the machine ---------------------------------------------------------------------------


class _MemoryStatus(ctypes.Structure):
    _fields_ = [
        ("length", wintypes.DWORD),
        ("load", wintypes.DWORD),
        ("total_physical", ctypes.c_uint64),
        ("available_physical", ctypes.c_uint64),
        ("total_commit", ctypes.c_uint64),
        ("available_commit", ctypes.c_uint64),
        ("total_virtual", ctypes.c_uint64),
        ("available_virtual", ctypes.c_uint64),
        ("available_extended", ctypes.c_uint64),
    ]


def read_facts() -> Facts:
    cores = os.cpu_count() or 1
    if sys.platform == "win32":
        status = _MemoryStatus()
        status.length = ctypes.sizeof(status)
        if not ctypes.WinDLL("kernel32", use_last_error=True).GlobalMemoryStatusEx(ctypes.byref(status)):
            raise ctypes.WinError(ctypes.get_last_error())
        return Facts(status.total_physical // MB, status.available_physical // MB, cores, status.available_commit // MB)
    lines = Path("/proc/meminfo").read_text(encoding="utf-8").splitlines()
    kilobytes = {name: int(rest.split()[0]) for name, _, rest in (line.partition(":") for line in lines)}
    return Facts(kilobytes["MemTotal"] // 1024, kilobytes["MemAvailable"] // 1024, cores)


def _sensor_values(node: object) -> Generator[tuple[str, str]]:
    """Every (sensor id, value) of a sensor server's tree."""
    if not isinstance(node, dict):
        return
    if "SensorId" in node:
        yield str(node["SensorId"]), str(node.get("Value", ""))  # pyright: ignore[reportUnknownArgumentType,reportUnknownMemberType]
    for child in node.get("Children", []):  # pyright: ignore[reportUnknownVariableType,reportUnknownMemberType]
        yield from _sensor_values(child)  # pyright: ignore[reportUnknownArgumentType]


def _reading(text: str, scale: float = 1.0) -> float | None:
    """The number at the start of `text`, which may use a comma and carry a unit."""
    try:
        return float(text.split(maxsplit=1)[0].replace(",", ".")) / scale
    except (IndexError, ValueError):
        return None


def read_sensors(settings: Settings) -> tuple[float | None, float | None]:
    """The processor's temperature and watts, None for what is not named or cannot be read."""
    named = (settings.temperature_sensor, settings.watts_sensor)
    if not any(named):
        return None, None
    if settings.sensor_url:
        found: dict[str, str] = {}
        if settings.sensor_url.startswith(("http://", "https://")):
            url = settings.sensor_url
            with contextlib.suppress(OSError, ValueError), urllib.request.urlopen(url, timeout=2) as page:
                found = dict(_sensor_values(json.load(page)))
        temperature, watts = (_reading(found.get(name or "", "")) for name in named)
        return temperature, watts
    values: list[float | None] = []
    for name, scale in zip(named, (1e3, 1e6), strict=True):
        value = None
        if name:
            with contextlib.suppress(OSError):
                value = _reading(Path(name).read_text(encoding="utf-8"), scale)
        values.append(value)
    return values[0], values[1]


# -- who holds what: files, and the operating system's locks on them --------------------------------

# Windows' locks also stop readers, so the byte that is locked lies far behind anything written.
_FAR = 1 << 30
# How long to wait for the one lock under which leases are looked at and written.
_MUTEX_SECONDS = 30.0
# A lease or a place in line that is this long past its end belongs to a holder that hangs.
_GRACE = 60.0


def _try_lock(handle: "IO[bytes]") -> bool:
    """Take the operating system's lock on an open file, which lasts until the file is closed or its
    process ends, however it ends."""
    try:
        if sys.platform == "win32":
            import msvcrt  # noqa: PLC0415  (only Windows has it)

            handle.seek(_FAR)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl  # noqa: PLC0415  (only POSIX has it)

            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


class _Owned:
    """A file this process holds the lock of: a lease, or a place in line."""

    def __init__(self, path: Path, data: dict[str, object]) -> None:
        self.path = path
        self.data = data
        self._handle = path.open("w+b")
        if not _try_lock(self._handle):
            self._handle.close()
            raise OSError(f"cannot lock {path}")
        self.write()

    def write(self, **more: object) -> None:
        self.data.update(more)
        self._handle.seek(0)
        self._handle.truncate()
        self._handle.write(json.dumps(self.data).encode())
        self._handle.flush()

    def close(self) -> None:
        if not self._handle.closed:
            self._handle.close()
            with contextlib.suppress(OSError):
                self.path.unlink()


def _number_of(data: dict[str, object], key: str) -> float:
    value = data.get(key)
    return float(value) if isinstance(value, int | float) else 0.0


class Store:
    """The leases and the line of one machine, as files in `directory`. Every method but `mutex` is to
    be called inside it, so that looking, subtracting and writing are one step."""

    def __init__(self, directory: Path, *, clock: Callable[[], float] = time.time) -> None:
        self.directory = directory
        self.clock = clock

    @contextlib.contextmanager
    def mutex(self) -> Generator[None]:
        (self.directory / "queue").mkdir(parents=True, exist_ok=True)
        with (self.directory / "mutex").open("a+b") as handle:
            deadline = time.monotonic() + _MUTEX_SECONDS
            while not _try_lock(handle):
                if time.monotonic() > deadline:
                    raise TimeoutError(f"{self.directory / 'mutex'} has been locked for {_MUTEX_SECONDS:.0f} s")
                time.sleep(0.005)
            yield

    def _live(self, path: Path) -> dict[str, object] | None:
        """What the file at `path` says, when somebody holds its lock and its end has not passed. A
        file nobody holds is removed."""
        data: object = None
        try:
            with path.open("r+b") as handle:
                abandoned = _try_lock(handle)
                if not abandoned:
                    handle.seek(0)
                    data = json.loads(handle.read())
        except (OSError, ValueError):
            return None
        if abandoned:
            with contextlib.suppress(OSError):
                path.unlink()
                if path.name.startswith("lease-"):
                    (self.directory / f"report-{path.stem.removeprefix('lease-')}").unlink()  # its run's
            return None
        if not isinstance(data, dict) or self.clock() > _number_of(data, "ends") + _GRACE:  # pyright: ignore[reportUnknownArgumentType]
            return None
        return data  # pyright: ignore[reportUnknownVariableType]

    def leases(self) -> list[dict[str, object]]:
        read = (self._live(path) for path in sorted(self.directory.glob("lease-*.json")))
        return [data for data in read if data is not None]

    def queue(self) -> list[Path]:
        """The places in line that are taken, first come first."""
        return [path for path in sorted((self.directory / "queue").glob("*.json")) if self._live(path) is not None]

    def join(self, ident: str, ends: float) -> _Owned:
        name = f"{int(self.clock() * 1e9):020d}-{ident}.json"
        return _Owned(self.directory / "queue" / name, {"ends": ends})

    def add(self, ident: str, data: dict[str, object]) -> _Owned:
        return _Owned(self.directory / f"lease-{ident}.json", data)


def held_by(leases: Sequence[dict[str, object]], usage: Callable[[dict[str, str]], tuple[int, int]]) -> list[Held]:
    found: list[Held] = []
    for one in leases:
        where = one.get("where")
        used, committed = usage(where) if isinstance(where, dict) else (0, 0)  # pyright: ignore[reportUnknownArgumentType]
        found.append(Held(int(_number_of(one, "limit_mb")), int(_number_of(one, "workers")), used, committed))
    return found


# How often one who waits looks again, and says so.
_POLL = 0.5
_REPORT_EVERY = 20.0
_WATTS_WINDOW = 30.0


class NotRunError(Exception):
    """No lease, so nothing was started."""


class Watts:
    """The mean of the watts read over the last 30 s, since watts lead and temperature follows."""

    def __init__(self) -> None:
        self._seen: list[tuple[float, float]] = []

    def mean(self, now: float, watts: float | None) -> float | None:
        if watts is not None:
            self._seen.append((now, watts))
        self._seen = [(at, value) for at, value in self._seen if now - at <= _WATTS_WINDOW]
        return sum(value for _, value in self._seen) / len(self._seen) if self._seen else None


@dataclass(frozen=True)
class Asking:
    """What `acquire` looks through: the settings, and how the machine is read."""

    store: Store
    settings: Settings
    facts: Callable[[], Facts] = read_facts
    sensors: Callable[[Settings], tuple[float | None, float | None]] = read_sensors
    usage: Callable[[dict[str, str]], tuple[int, int]] = lambda where: usage_mb(where)  # noqa: PLW0108  (defined below)
    sleep: Callable[[float], object] = time.sleep
    say: Callable[[str], object] = lambda line: print(line, file=sys.stderr, flush=True)
    stopped: Callable[[], str] = lambda: ""


def acquire(asking: Asking, request: Request, *, ident: str, minutes: float, wait_minutes: float) -> _Owned:
    """A lease for `request`: granted now, or after waiting in line, or `NotRunError`. Its `workers`
    are in its data."""
    store, settings = asking.store, asking.settings
    if refusal := never_fits(request, asking.facts(), settings):
        raise NotRunError(refusal)
    started = store.clock()
    deadline = started + wait_minutes * 60
    place: _Owned | None = None
    watts, said_at = Watts(), -_REPORT_EVERY
    try:
        while True:
            temperature, now_watts = asking.sensors(settings)
            heat = heat_of(temperature, watts.mean(store.clock(), now_watts), settings)
            with store.mutex():
                place = place or store.join(ident, deadline + _GRACE)
                line = store.queue()
                ahead = line.index(place.path) if place.path in line else 0
                answer = Answer(None, f"{ahead} ahead in line")
                if not ahead:
                    held = held_by(store.leases(), asking.usage)
                    answer = decide(request, asking.facts(), held, settings, others_wait=len(line) > 1, heat=heat)
                if answer.workers is not None:
                    now = store.clock()
                    return store.add(
                        ident,
                        {
                            "id": ident,
                            "pid": os.getpid(),
                            "limit_mb": request.memory_mb,
                            "workers": answer.workers,
                            "since": now,
                            "ends": now + minutes * 60,
                        },
                    )
            waited = store.clock() - started
            if reason := asking.stopped():
                raise NotRunError(reason)
            if store.clock() >= deadline:
                raise NotRunError(f"waited {waited:.0f} s: {answer.reason}")
            if waited - said_at >= _REPORT_EVERY:
                said_at = waited
                asking.say(f"[lease] waiting: {answer.reason}")
            asking.sleep(_POLL)
    finally:
        if place is not None:
            place.close()


# -- the limit: a systemd scope on Linux, a job object on Windows ----------------------------------

_WINDOWS = os.name == "nt"
# How long the process that is to run the command has to say that its limit holds.
_START_SECONDS = 60.0
_CGROUPS = Path("/sys/fs/cgroup")


class LimitError(Exception):
    """The limit could not be put in place, so nothing was started."""


@dataclass(frozen=True)
class Ended:
    """How a limited command ended. `code` is None where it did not come to its own end."""

    code: int | None
    limit_hit: bool
    peak_mb: int | None


def _read_report(path: Path) -> dict[str, object]:
    """What the process inside the limit has said so far, later lines winning."""
    found: dict[str, object] = {}
    with contextlib.suppress(OSError):
        for line in path.read_text(encoding="utf-8").splitlines():
            with contextlib.suppress(ValueError):
                found.update(json.loads(line))  # pyright: ignore[reportAny]
    return found


def _say(path: Path, **what: object) -> None:
    with path.open("a", encoding="utf-8") as report:
        report.write(json.dumps(what) + "\n")


class LimitedRun:
    """One command under a memory limit of the operating system.

    The command is not started here but by a second process of this file, which first puts itself
    under the limit (Windows) or is started under it (Linux), reads back that it holds, says so, and
    waits for `go`. It ends everything when this process lets go of its stdin, so a holder that is
    killed takes its command with it; on Windows the job does that by itself as well."""

    def __init__(
        self, command: Sequence[str], memory_mb: int, *, ident: str, seconds: float, report: Path, env: dict[str, str]
    ) -> None:
        self.command = list(command)
        self.memory = memory_mb * MB
        self.ident = ident
        self.seconds = seconds
        self.report = report
        self.env = env
        self._job: _Job | None = None
        self._process: subprocess.Popen[bytes] | None = None

    def start(self) -> dict[str, str]:
        """Put the limit in place. Returns where the run's memory can be read, for other leases; raises
        `LimitError` where it does not hold, with nothing left running."""
        self.report.unlink(missing_ok=True)
        name = f"repo-tasks-lease-{self.ident}"
        shim = [sys.executable, "-I", str(Path(__file__).resolve()), "_child", str(self.report), str(self.memory)]
        shim += [str(self.seconds), name, "--", *self.command]
        if _WINDOWS:
            self._job = _Job.create(f"Global\\{name}", self.memory)
            self._process = subprocess.Popen(shim, stdin=subprocess.PIPE, env=self.env)
        else:
            self._start_scope(name, shim)
        deadline = time.monotonic() + _START_SECONDS
        while True:
            said = _read_report(self.report)
            if said.get("ready"):
                break
            if "error" in said or self.poll() or time.monotonic() > deadline:
                self.close()
                raise LimitError(str(said.get("error", "the process under the limit did not start")))
            time.sleep(0.01)
        return {"job": f"Global\\{name}"} if _WINDOWS else {"cgroup": str(said.get("cgroup"))}

    def _start_scope(self, name: str, shim: list[str]) -> None:
        if not shutil.which("systemd-run"):
            raise LimitError("no systemd-run on this machine, so no limit can be set")
        env = dict(self.env)
        runtime = Path(f"/run/user/{os.getuid()}")
        if "XDG_RUNTIME_DIR" not in env and runtime.is_dir():
            env["XDG_RUNTIME_DIR"] = str(runtime)  # not set in every non-login ssh session
        scope = ["systemd-run", "--user", "--scope", "--quiet", "--collect", f"--unit={name}"]
        for prop in (f"MemoryMax={self.memory}", "MemorySwapMax=0", f"RuntimeMaxSec={int(self.seconds) + 30}"):
            scope += ["-p", prop]
        # A scope would otherwise be stopped whole at the first process the kernel ends, before
        # anybody has read why. Versions of systemd that do not know the property do not do that.
        check = subprocess.run(
            ["systemd-run", "--user", "--scope", "--quiet", "--collect", "-p", "OOMPolicy=continue", "true"],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
        )
        if check.returncode == 0:
            scope += ["-p", "OOMPolicy=continue"]
        self._process = subprocess.Popen([*scope, "--", *shim], stdin=subprocess.PIPE, env=env)

    def go(self) -> None:
        process = self._process
        if process is not None and process.stdin is not None:
            with contextlib.suppress(OSError):
                process.stdin.write(b"go\n")
                process.stdin.flush()

    def poll(self) -> bool:
        """Whether the run is over."""
        return self._process is None or self._process.poll() is not None

    def stop(self) -> None:
        """End the command and all it started."""
        process = self._process
        if process is None:
            return
        if process.stdin is not None:
            with contextlib.suppress(OSError):
                process.stdin.close()
        if self._job is not None:
            self._job.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()

    def ended(self) -> Ended:
        """What happened, once `poll` says the run is over."""
        said = _read_report(self.report)
        code = said.get("code")
        code = code if isinstance(code, int) else None
        if self._job is not None:
            peak = self._job.peak()
            # A refused allocation is reported by the job; the peak catches a report that was not sent.
            hit = self._job.limit_was_hit() or (code != 0 and peak >= self.memory * 0.97)
            return Ended(code, hit and code != 0, peak // MB)
        peak = said.get("peak")
        kills = said.get("oom_kill")
        # Without the last line the process inside was itself ended: by the kernel or by the scope.
        hit = code is None or (isinstance(kills, int) and kills > 0)
        return Ended(code, hit, peak // MB if isinstance(peak, int) else None)

    def close(self) -> None:
        self.stop()
        if self._job is not None:
            self._job.close()
            self._job = None


def usage_mb(where: dict[str, str]) -> tuple[int, int]:
    """What a lease uses now, as (held memory, promised by the system), 0 for what cannot be read, so
    that a lease nobody can look into counts with all it was promised."""
    with contextlib.suppress(OSError, ValueError, LimitError):
        if "job" in where:
            used, committed = _job_usage(where["job"])
            return used // MB, committed // MB
        if "cgroup" in where:
            return _stat(Path(where["cgroup"]) / "memory.stat", "anon") // MB, 0
    return 0, 0


def _stat(path: Path, key: str) -> int:
    for line in path.read_text(encoding="utf-8").splitlines():
        name, _, value = line.partition(" ")
        if name == key:
            return int(value)
    return 0


# -- the process inside the limit ------------------------------------------------------------------


def _own_cgroup() -> Path:
    line = Path("/proc/self/cgroup").read_text(encoding="utf-8").splitlines()[0]
    return _CGROUPS / line.split(":", 2)[2].lstrip("/")


def _verify_scope(cgroup: Path, memory: int) -> None:
    try:
        limit = (cgroup / "memory.max").read_text(encoding="utf-8").strip()
    except OSError as error:
        raise LimitError(f"the scope has no memory controller ({error})") from error
    if limit == "max" or int(limit) > memory:
        raise LimitError(f"the scope's limit is {limit}, not {memory}")
    swap = cgroup / "memory.swap.max"
    if swap.exists() and swap.read_text(encoding="utf-8").strip() != "0":
        raise LimitError("the scope may still swap")


def _others(cgroup: Path) -> list[int]:
    listed = (cgroup / "cgroup.procs").read_text(encoding="utf-8").split()
    return [int(pid) for pid in listed if int(pid) != os.getpid()]


def _kill_others(cgroup: Path) -> None:
    for _ in range(50):
        left = _others(cgroup)
        if not left:
            return
        for pid in left:
            with contextlib.suppress(OSError):
                os.kill(pid, signal.SIGKILL)
        time.sleep(0.02)


def _child(argv: list[str]) -> int:
    """`_child <report> <bytes> <seconds> <name> -- <command>`: see `LimitedRun`."""
    report, memory, seconds, name = Path(argv[0]), int(argv[1]), float(argv[2]), argv[3]
    command = argv[5:]
    try:
        cgroup, executable = _under_the_limit(name, memory, command[0])
    except (LimitError, OSError, ValueError) as error:
        _say(report, error=str(error))
        return NOT_RUN_EXIT
    _say(report, ready=True, cgroup=str(cgroup or ""))
    if os.read(0, 3) != b"go\n":
        return NOT_RUN_EXIT
    _end_with_the_holder(cgroup, name, seconds)
    process = _start_marked([executable, *command[1:]], marked=cgroup is not None)
    if cgroup is None:
        _say(report, code=process.wait())
    else:
        _follow_scope(report, cgroup, process)
    return 0


def _under_the_limit(name: str, memory: int, command: str) -> tuple[Path | None, str]:
    """Put or find this process under the limit and read that back. Returns the scope's cgroup (None
    on Windows) and the command's executable."""
    cgroup = None
    if _WINDOWS:
        _join_job(f"Global\\{name}", memory)
    else:
        cgroup = _own_cgroup()
        _verify_scope(cgroup, memory)
    executable = shutil.which(command)
    if executable is None:
        raise LimitError(f"no such command: {command}")
    return cgroup, executable


def _end_with_the_holder(cgroup: Path | None, name: str, seconds: float) -> None:
    """End everything when the holder lets go of stdin, or some time after the lease's end where the
    holder hangs."""

    def end_everything() -> None:
        if cgroup is not None:
            _kill_others(cgroup)
        else:
            _terminate_job(f"Global\\{name}")
        os._exit(LIMIT_EXIT)

    def watch_holder() -> None:
        while os.read(0, 1024):
            pass
        end_everything()

    threading.Thread(target=watch_holder, daemon=True).start()
    timer = threading.Timer(seconds + 15, end_everything)
    timer.daemon = True
    timer.start()


def _start_marked(command: list[str], *, marked: bool) -> "subprocess.Popen[bytes]":
    """Start the command. On Linux it is marked as the first the kernel should end when the whole
    machine runs out: set on this process, inherited, and taken back, since this one has the report
    to write."""
    score = Path("/proc/self/oom_score_adj")
    before = ""
    if marked:
        with contextlib.suppress(OSError):
            before = score.read_text(encoding="utf-8")
            score.write_text("500", encoding="utf-8")
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL)
    if before:
        with contextlib.suppress(OSError):
            score.write_text(before, encoding="utf-8")
    return process


def _follow_scope(report: Path, cgroup: Path, process: "subprocess.Popen[bytes]") -> None:
    events = cgroup / "memory.events"
    while process.poll() is None:
        if _stat(events, "oom_kill"):
            _kill_others(cgroup)  # one process is gone, so the run's result is already worth nothing
            break
        time.sleep(0.1)
    code = process.wait()
    peak = None
    with contextlib.suppress(OSError, ValueError):
        peak = int((cgroup / "memory.peak").read_text(encoding="utf-8"))
    _say(report, code=code, oom_kill=_stat(events, "oom_kill"), peak=peak)
    _kill_others(cgroup)  # what it left running holds memory nobody has promised


# -- Windows job objects ---------------------------------------------------------------------------


class _BasicLimits(ctypes.Structure):
    _fields_ = [
        ("process_time", ctypes.c_int64),
        ("job_time", ctypes.c_int64),
        ("flags", wintypes.DWORD),
        ("min_working_set", ctypes.c_size_t),
        ("max_working_set", ctypes.c_size_t),
        ("active_processes", wintypes.DWORD),
        ("affinity", ctypes.c_size_t),
        ("priority", wintypes.DWORD),
        ("scheduling", wintypes.DWORD),
    ]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("basic", _BasicLimits),
        ("io", ctypes.c_uint64 * 6),
        ("process_memory", ctypes.c_size_t),
        ("job_memory", ctypes.c_size_t),
        ("peak_process_memory", ctypes.c_size_t),
        ("peak_job_memory", ctypes.c_size_t),
    ]


class _Port(ctypes.Structure):
    _fields_ = [("key", ctypes.c_void_p), ("port", wintypes.HANDLE)]


class _ProcessIds(ctypes.Structure):
    _fields_ = [("assigned", wintypes.DWORD), ("listed", wintypes.DWORD), ("ids", ctypes.c_size_t * 4096)]


class _MemoryCounters(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("faults", wintypes.DWORD),
        *[(f"usage_{index}", ctypes.c_size_t) for index in range(8)],
        ("private_commit", ctypes.c_size_t),
        ("private_working_set", ctypes.c_size_t),
        ("shared_commit", ctypes.c_uint64),
    ]


_LIMIT_FLAGS = 0x200 | 0x2000  # JOB_MEMORY | KILL_ON_JOB_CLOSE
_EXTENDED, _PIDS, _PORT = 9, 3, 7  # JOBOBJECTINFOCLASS
_ASSIGN, _QUERY, _TERMINATE = 0x1, 0x4, 0x8  # job object access rights
_MEMORY_LIMIT_MESSAGES = frozenset({9, 10})  # PROCESS_MEMORY_LIMIT, JOB_MEMORY_LIMIT


def _kernel32() -> "ctypes.CDLL":
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # pyrefly: ignore[missing-attribute]
    handle, dword, pointer = wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p
    signatures: dict[str, tuple[object, list[object]]] = {
        "CreateJobObjectW": (handle, [pointer, wintypes.LPCWSTR]),
        "OpenJobObjectW": (handle, [dword, wintypes.BOOL, wintypes.LPCWSTR]),
        "SetInformationJobObject": (wintypes.BOOL, [handle, ctypes.c_int, pointer, dword]),
        "QueryInformationJobObject": (wintypes.BOOL, [handle, ctypes.c_int, pointer, dword, pointer]),
        "AssignProcessToJobObject": (wintypes.BOOL, [handle, handle]),
        "IsProcessInJob": (wintypes.BOOL, [handle, handle, ctypes.POINTER(wintypes.BOOL)]),
        "TerminateJobObject": (wintypes.BOOL, [handle, wintypes.UINT]),
        "GetCurrentProcess": (handle, []),
        "OpenProcess": (handle, [dword, wintypes.BOOL, dword]),
        "CloseHandle": (wintypes.BOOL, [handle]),
        "CreateIoCompletionPort": (handle, [handle, handle, ctypes.c_size_t, dword]),
        "GetQueuedCompletionStatus": (
            wintypes.BOOL,
            [handle, ctypes.POINTER(dword), ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(pointer), dword],
        ),
        "K32GetProcessMemoryInfo": (wintypes.BOOL, [handle, pointer, dword]),
    }
    for name, (result, arguments) in signatures.items():
        function = getattr(kernel32, name)  # pyright: ignore[reportAny]
        function.restype, function.argtypes = result, arguments
    return kernel32


def _failed(what: str) -> LimitError:
    return LimitError(f"{what} failed with Windows error {ctypes.get_last_error()}")  # pyrefly: ignore[missing-attribute]


class _Job:
    """The job object a lease's holder keeps open. Closing it, or dying, ends every process in it."""

    def __init__(self, handle: int, port: int) -> None:
        self.handle = handle
        self.port = port
        self._hit = False

    @classmethod
    def create(cls, name: str, memory: int) -> "_Job":
        kernel32 = _kernel32()
        handle = kernel32.CreateJobObjectW(None, name)
        if not handle:
            raise _failed("CreateJobObjectW")
        port = kernel32.CreateIoCompletionPort(wintypes.HANDLE(-1), None, 0, 1)
        job = cls(handle, port)
        limits = _ExtendedLimits()
        limits.basic.flags = _LIMIT_FLAGS
        limits.job_memory = memory
        told = _Port(None, port)
        if not (
            port
            and kernel32.SetInformationJobObject(handle, _EXTENDED, ctypes.byref(limits), ctypes.sizeof(limits))
            and kernel32.SetInformationJobObject(handle, _PORT, ctypes.byref(told), ctypes.sizeof(told))
        ):
            error = _failed("setting the job's limit")
            job.close()
            raise error
        return job

    def limit_was_hit(self) -> bool:
        kernel32 = _kernel32()
        message, key, overlapped = wintypes.DWORD(), ctypes.c_size_t(), ctypes.c_void_p()
        while kernel32.GetQueuedCompletionStatus(
            self.port, ctypes.byref(message), ctypes.byref(key), ctypes.byref(overlapped), 0
        ):
            self._hit = self._hit or message.value in _MEMORY_LIMIT_MESSAGES
        return self._hit

    def peak(self) -> int:
        limits = _ExtendedLimits()
        ok = _kernel32().QueryInformationJobObject(
            self.handle, _EXTENDED, ctypes.byref(limits), ctypes.sizeof(limits), None
        )
        return int(limits.peak_job_memory) if ok else 0

    def terminate(self) -> None:
        _kernel32().TerminateJobObject(self.handle, LIMIT_EXIT)

    def close(self) -> None:
        kernel32 = _kernel32()
        for handle in (self.handle, self.port):
            if handle:
                kernel32.CloseHandle(handle)
        self.handle = self.port = 0


@contextlib.contextmanager
def _opened_job(name: str, access: int) -> "Generator[tuple[ctypes.CDLL, int]]":
    kernel32 = _kernel32()
    handle = kernel32.OpenJobObjectW(access, False, name)
    if not handle:
        raise _failed("OpenJobObjectW")
    try:
        yield kernel32, handle
    finally:
        kernel32.CloseHandle(handle)


def _join_job(name: str, memory: int) -> None:
    """Put this process into the job and read back that it is in it, under that limit."""
    with _opened_job(name, _ASSIGN | _QUERY) as (kernel32, job):
        me = kernel32.GetCurrentProcess()
        if not kernel32.AssignProcessToJobObject(job, me):
            raise _failed("AssignProcessToJobObject")
        inside = wintypes.BOOL()
        limits = _ExtendedLimits()
        if not (
            kernel32.IsProcessInJob(me, job, ctypes.byref(inside))
            and inside.value
            and kernel32.QueryInformationJobObject(job, _EXTENDED, ctypes.byref(limits), ctypes.sizeof(limits), None)
        ):
            raise _failed("reading the job back")
        if limits.basic.flags & _LIMIT_FLAGS != _LIMIT_FLAGS or limits.job_memory > memory:
            raise LimitError("the job does not hold the limit that was asked")


def _terminate_job(name: str) -> None:
    with contextlib.suppress(LimitError), _opened_job(name, _TERMINATE) as (kernel32, job):
        kernel32.TerminateJobObject(job, LIMIT_EXIT)


def _job_usage(name: str) -> tuple[int, int]:
    """The private working set and the private commit of the job's processes, in bytes."""
    used = committed = 0
    with _opened_job(name, _QUERY) as (kernel32, job):
        ids = _ProcessIds()
        if not kernel32.QueryInformationJobObject(job, _PIDS, ctypes.byref(ids), ctypes.sizeof(ids), None):
            raise _failed("listing the job's processes")
        for pid in ids.ids[: ids.listed]:
            process = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not process:
                continue
            counters = _MemoryCounters()
            counters.size = ctypes.sizeof(counters)
            if kernel32.K32GetProcessMemoryInfo(process, ctypes.byref(counters), counters.size):
                used += counters.private_working_set
                committed += counters.private_commit
            kernel32.CloseHandle(process)
    return used, committed


# -- the record: one file of JSON lines per run ----------------------------------------------------


class Record:
    """`runs/<day>/<run>.jsonl`, written as things happen, so a crash leaves what was known. A record
    that cannot be written never fails a run."""

    def __init__(self, state: Path, ident: str, clock: Callable[[], float] = time.time) -> None:
        self.clock = clock
        self.ident = ident
        self.path = state / "runs" / time.strftime("%Y-%m-%d", time.gmtime(clock())) / f"{ident}.jsonl"

    def line(self, record: str, **what: object) -> None:
        row = {"v": 1, "record": record, "id": self.ident, "t": round(self.clock(), 1), **what}
        with contextlib.suppress(OSError):
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row) + "\n")


def _tree() -> dict[str, str]:
    """The repository and tree the run was asked in, where it was asked in one."""
    # Never this process's stdin: on Windows a child that looks at a pipe somebody is reading waits for it.
    command = ["git", "rev-parse", "--show-toplevel", "HEAD^{tree}"]
    try:
        said = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return {}
    lines = said.stdout.split("\n")
    return {"repo": Path(lines[0]).name, "tree": lines[1]} if said.returncode == 0 else {}


def _machine_line(asking: Asking, held: Sequence[dict[str, object]]) -> dict[str, object]:
    facts = asking.facts()
    temperature, watts = asking.sensors(asking.settings)
    row: dict[str, object] = {
        "available_mb": facts.available_mb,
        "promised_mb": int(sum(_number_of(one, "limit_mb") for one in held)),
        "leases": len(held),
        "temperature_c": temperature,
        "watts": watts,
    }
    if sys.platform != "win32":
        row["load"] = os.getloadavg()[0]
        with contextlib.suppress(OSError, ValueError, IndexError):
            some = Path("/proc/pressure/memory").read_text(encoding="utf-8").split("\n")[0]
            row["memory_pressure"] = float(some.split("avg10=")[1].split()[0])
    return row


# -- who is still asking ---------------------------------------------------------------------------


class Stop:
    """Why a run has to end before its command does: a signal, or a client that has gone silent."""

    def __init__(self, client_alive: float | None = None, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._within = client_alive
        self._heard = clock()
        self._signal = ""

    def heard(self) -> None:
        self._heard = self._clock()

    def gone(self) -> None:
        self._heard = -float("inf")

    def signalled(self, number: int, _frame: object = None) -> None:
        self._signal = f"stopped by signal {number}"

    def client_lost(self) -> str:
        if self._within is None or self._clock() - self._heard <= self._within:
            return ""
        return "the client is gone"

    def __call__(self) -> str:
        return self._signal or self.client_lost()

    def listen(self) -> None:
        """Catch the signals that end a session, and read the client's signs of life from stdin."""
        for name in ("SIGINT", "SIGTERM", "SIGHUP", "SIGBREAK"):
            if number := getattr(signal, name, None):
                signal.signal(number, self.signalled)
        if self._within is None:
            return

        def read() -> None:
            with contextlib.suppress(OSError):
                while os.read(0, 1024):
                    self.heard()
            self.gone()

        self.heard()
        threading.Thread(target=read, daemon=True).start()


# -- the command -----------------------------------------------------------------------------------


def outcome(ended: Ended, stopped: tuple[str, str] | None) -> tuple[str, int, str]:
    """How a run ended, as (ending, exit code, why). `stopped` is (ending, why) where the holder
    ended it. Only a command that came to its own end inside its limits passes its code on."""
    if stopped is not None:
        return stopped[0], LIMIT_EXIT, stopped[1]
    if ended.limit_hit or ended.code is None:
        return "limit", LIMIT_EXIT, "it met its memory limit"
    code = ended.code
    if code < 0:
        code = 128 - code
    if code in (NOT_RUN_EXIT, LIMIT_EXIT):
        code = 1
    return ("passed" if code == 0 else "failed"), code, ""


def newest(leases: Sequence[dict[str, object]], ident: str) -> bool:
    """Whether the lease `ident` is the last one that was granted, the one to end when the machine
    runs short."""
    last = max(leases, key=lambda one: (_number_of(one, "since"), str(one.get("id"))), default=None)
    return last is not None and last.get("id") == ident


@dataclass(frozen=True)
class Order:
    """What `lease run` was asked."""

    command: list[str]
    request: Request
    minutes: float
    wait_minutes: float
    client_alive: float | None


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:  # pyrefly: ignore[missing-override-decorator]  (3.12)
        self.print_usage(sys.stderr)
        self.exit(NOT_RUN_EXIT, f"{self.prog}: error: {message}\n")


def parse_order(args: Sequence[str]) -> Order:
    parser = _Parser(
        prog="lease",
        description="Run one command under a promise of memory, with a hard limit behind it.",
        epilog=f"Exit codes: the command's own; {NOT_RUN_EXIT}, not run; {LIMIT_EXIT}, ended by its limit of memory "
        "or time, or stopped.",
    )
    run = parser.add_subparsers(dest="action", required=True, parser_class=_Parser).add_parser(
        "run", help="ask for a lease and run the command under it", epilog="The command follows `--`."
    )
    run.add_argument("--memory", type=int, required=True, metavar="MB", help="the most the command may hold")
    run.add_argument(
        "--workers", default="1", type=parse_workers, metavar="LEAST-MOST", help="workers it wants (default 1)"
    )
    run.add_argument("--minutes", type=float, required=True, help="the longest it may run")
    run.add_argument(
        "--wait", type=float, default=30.0, metavar="MINUTES", help="the longest to wait in line (default 30)"
    )
    run.add_argument(
        "--client-alive",
        type=float,
        metavar="SECONDS",
        help="end the run when stdin brings nothing for this long, or closes; for a run over ssh, with 45",
    )
    cut = args.index("--") if "--" in args else len(args)
    options = parser.parse_args(list(args[:cut]))
    command = list(args[cut + 1 :])
    if not command:
        parser.error("no command after `--`")
    if options.memory < 1 or options.minutes <= 0 or options.wait < 0:
        parser.error("memory and minutes must be more than nothing, and a wait not less")
    least, most = options.workers
    return Order(command, Request(options.memory, least, most), options.minutes, options.wait, options.client_alive)


def under_the_ledger(request: Request, env: dict[str, str]) -> Request:
    """Inside a slot of the ledger, never more workers than the slot was granted."""
    held = env.get("REPO_TASKS_LEDGER_WORKERS", "")
    if not env.get("REPO_TASKS_LEDGER_HELD") or not held.isdigit() or int(held) < 1:
        return request
    most = min(request.most_workers, int(held))
    return Request(request.memory_mb, min(request.least_workers, most), most)


def command_env(env: dict[str, str], ident: str, memory_mb: int, workers: int) -> dict[str, str]:
    """The environment of the command: its workers, for itself, for `pytest -n auto` and for the
    ledger, which then takes no slot under this run."""
    return {
        **env,
        "REPO_TASKS_LEASE": ident,
        "REPO_TASKS_LEASE_MEMORY_MB": str(memory_mb),
        "REPO_TASKS_LEASE_WORKERS": str(workers),
        "PYTEST_XDIST_AUTO_NUM_WORKERS": str(workers),
        "REPO_TASKS_LEDGER_HELD": str(os.getpid()),
        "REPO_TASKS_LEDGER_WORKERS": str(workers),
    }


_GUARD_EVERY, _SAMPLE_EVERY = 1.0, 5.0


def _watch(
    asking: Asking, run: LimitedRun, record: Record, order: Order, ident: str, stop: Stop
) -> tuple[Ended, tuple[str, str] | None]:
    """Watch a started run to its end: its time, its client, the machine's last memory, and a line of
    the machine every 5 s."""
    deadline = time.monotonic() + order.minutes * 60
    guard_at, sample_at = 0.0, 0.0
    stopped: tuple[str, str] | None = None
    while not run.poll():
        now = time.monotonic()
        if why := stop():
            stopped = ("connection", why)
        elif now >= deadline:
            stopped = ("time", f"it ran for its {order.minutes:g} minutes")
        elif now >= guard_at:
            guard_at = now + _GUARD_EVERY
            with contextlib.suppress(OSError):
                with asking.store.mutex():
                    held = asking.store.leases()
                facts = asking.facts()
                if facts.available_mb < asking.settings.reserve(facts.total_mb) // 2 and newest(held, ident):
                    stopped = ("limit", f"the machine was down to {facts.available_mb} MB, and this run was the newest")
                if now >= sample_at:
                    sample_at = now + _SAMPLE_EVERY
                    record.line("machine", **_machine_line(asking, held))
        if stopped is not None:
            run.stop()
            break
        time.sleep(0.05)
    return run.ended(), stopped


def _inside_a_lease(store: Store, env: dict[str, str]) -> bool:
    ident = env.get("REPO_TASKS_LEASE", "")
    if not ident.replace("-", "").isalnum():
        return False
    with store.mutex():
        return any(one.get("id") == ident for one in store.leases())


def _tell(line: str) -> None:
    print(f"[lease] {line}", file=sys.stderr, flush=True)


def _not_run(record: Record | None, why: str, waited: float = 0.0) -> int:
    _tell(f"not run: {why}")
    if record is not None:
        record.line("run", result="not run", reason=why, waited=round(waited, 1))
    return NOT_RUN_EXIT


def run_order(order: Order, env: dict[str, str], home: Path) -> int:
    state = state_dir(env, home)
    store = Store(state / "leases")
    if _inside_a_lease(store, env):
        # Already under a limit and counted: a second lease would wait for its own parent's memory.
        _tell("inside a lease already; running under that one")
        executable = shutil.which(order.command[0])
        if executable is None:
            return _not_run(None, f"no such command: {order.command[0]}")
        code = subprocess.run([executable, *order.command[1:]], check=False).returncode
        return outcome(Ended(code, False, None), None)[1]
    ident = f"{time.strftime('%Y%m%dT%H%M%S', time.gmtime())}-{os.urandom(3).hex()}"
    record = Record(state, ident)
    try:
        settings = read_settings(config_dir(env, home) / "lease.toml")
    except SettingsError as error:
        return _not_run(None, f"{config_dir(env, home) / 'lease.toml'}: {error}")
    stop = Stop(order.client_alive)
    stop.listen()
    asking = Asking(store, settings, stopped=stop)
    request = under_the_ledger(order.request, env)
    try:
        facts = read_facts()
    except OSError as error:
        return _not_run(record, f"this machine's memory cannot be read: {error}")
    record.line(
        "run",
        start=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        command=order.command,
        folder=str(Path.cwd()),
        system=sys.platform,
        cores=facts.cores,
        memory_total_mb=facts.total_mb,
        asked={"memory_mb": request.memory_mb, "workers": [request.least_workers, request.most_workers]},
        minutes=order.minutes,
        **_tree(),
    )
    asked_at = time.monotonic()
    try:
        lease = acquire(asking, request, ident=ident, minutes=order.minutes, wait_minutes=order.wait_minutes)
    except (NotRunError, OSError) as error:
        return _not_run(record, str(error), time.monotonic() - asked_at)
    try:
        return _run_under(asking, lease, order, env, record, stop, time.monotonic() - asked_at)
    finally:
        lease.close()


def _run_under(
    asking: Asking, lease: _Owned, order: Order, env: dict[str, str], record: Record, stop: Stop, waited: float
) -> int:
    ident, memory = record.ident, order.request.memory_mb
    workers = int(_number_of(lease.data, "workers"))
    run = LimitedRun(
        order.command,
        memory,
        ident=ident,
        seconds=order.minutes * 60,
        report=asking.store.directory / f"report-{ident}",
        env=command_env(env, ident, memory, workers),
    )
    try:
        try:
            where = run.start()
            with asking.store.mutex():
                lease.write(where=where)
        except (LimitError, OSError) as error:
            return _not_run(record, str(error), waited)
        _tell(f"{memory} MB and {workers} worker(s); record: {record.path}")
        started = time.monotonic()
        run.go()
        ended, stopped = _watch(asking, run, record, order, ident, stop)
    finally:
        run.close()
        with contextlib.suppress(OSError):
            run.report.unlink()
    ending, code, why = outcome(ended, stopped)
    seconds = round(time.monotonic() - started, 1)
    record.line(
        "part",
        workers=workers,
        memory_mb=memory,
        peak_mb=ended.peak_mb,
        ending=ending,
        code=ended.code,
        seconds=seconds,
    )
    record.line("run", result=ending, reason=why, seconds=seconds, waited=round(waited, 1))
    if code == LIMIT_EXIT:
        peak = f"; it reached {ended.peak_mb} MB of {memory}" if ended.peak_mb is not None else ""
        _tell(f"ended by its limit: {why}{peak}")
    return code


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["_child"]:
        signal.signal(signal.SIGINT, lambda *_: None)  # Ctrl-C is the command's and the holder's to act on
        return _child(args[1:])
    order = parse_order(args)
    return run_order(order, dict(os.environ), Path.home())


if __name__ == "__main__":
    sys.exit(main())
