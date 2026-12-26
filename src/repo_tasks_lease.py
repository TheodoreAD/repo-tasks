"""`lease run`: one command under a promise of memory, with a hard limit of the operating system behind
it and a line in a record for what it did.

One file that needs nothing but the standard library, so it can be copied to another machine and
started there with that machine's own Python. `contributing/lease.md` has the reasons.
"""

import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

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
