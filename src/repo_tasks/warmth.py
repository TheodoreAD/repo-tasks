"""How many workers the processor's temperature allows the ledger (`repo_tasks.ledger`) right now.

Off unless this machine's `~/.config/repo-tasks/ledger.toml` (or under `$XDG_CONFIG_HOME`) names a
sensor:

    [warmth]
    url = "http://127.0.0.1:8085/data.json"    # a sensor server's JSON; without it, a file (hwmon)
    temperature = "/intelcpu/0/temperature/16"
    line-c = 70                                # the default
    max-workers = 8                            # the default

The number starts at the ledger's fixed one. It goes up by one after a full minute under `line-c` - 5,
down by one at `line-c` - 2 (at most every 15 s, never under half the fixed number), and at `line-c`
nothing new is granted. A sensor that cannot be read leaves the fixed number. The processes of one
machine share what they saw through `warmth.json` in the ledger's directory.
`contributing/related-tests.md` has the reasons.
"""

import contextlib
import json
import os
import tomllib
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from repo_tasks_lease import Settings as SensorSettings
from repo_tasks_lease import config_dir, read_sensors

LINE_C = 70.0
MAX_WORKERS = 8
ADD_BELOW = 5.0  # degrees under the line
BACK_AT = 2.0  # degrees under the line
COOL_FOR = 60.0
BACK_EVERY = 15.0
# A reading is used this long before the sensor is asked again.
FRESH = 5.0
# Nobody looked for this long, so what was seen says nothing about now.
FORGET = 60.0
_STATE_FILE = "warmth.json"
_KEYS = frozenset({"url", "temperature", "line-c", "max-workers"})


class SettingsError(ValueError):
    """`ledger.toml` says something that cannot be obeyed."""


@dataclass(frozen=True)
class Settings:
    temperature: str
    url: str | None = None
    line_c: float = LINE_C
    max_workers: int = MAX_WORKERS


@dataclass(frozen=True)
class Seen:
    """What the machine's runs last saw and settled on, as `warmth.json` holds it."""

    level: int
    at: float
    temperature: float | None
    cool_since: float | None = None
    stepped: float = 0.0


@dataclass(frozen=True)
class Look:
    """The workers all runs may spend, and whether the processor is at its line."""

    level: int
    temperature: float | None
    hot: bool


def parse_settings(text: str) -> Settings | None:
    """The `[warmth]` table of `ledger.toml`, None where it names no sensor. Raises ValueError for
    anything it cannot obey, an unknown key included."""
    document = tomllib.loads(text)  # its error is a ValueError
    if unknown := sorted(set(document) - {"warmth"}):
        raise SettingsError(f"unknown setting {unknown[0]}")
    table = document.get("warmth", {})
    if not isinstance(table, dict):
        raise SettingsError("warmth must be a table")
    if unknown := sorted(set(table) - _KEYS):
        raise SettingsError(f"unknown setting [warmth] {unknown[0]}")
    temperature, url = table.get("temperature"), table.get("url")
    line, most = table.get("line-c", LINE_C), table.get("max-workers", MAX_WORKERS)
    if temperature is None:
        return None
    if not isinstance(temperature, str) or not isinstance(url, str | None):
        raise SettingsError("[warmth] temperature and url must be strings")
    if not isinstance(line, int | float) or not isinstance(most, int) or most < 1:
        raise SettingsError("[warmth] line-c must be a number and max-workers a whole number from 1")
    return Settings(temperature, url, float(line), most)


def step(seen: Seen | None, now: float, temperature: float, base: int, ceiling: int, line_c: float) -> Seen:
    """What one new reading makes of what was seen before."""
    if seen is None or not 0 <= now - seen.at <= FORGET:
        seen = Seen(base, now, None, stepped=now - BACK_EVERY)
    floor = max(1, base // 2)
    level = min(max(seen.level, floor), ceiling)
    cool_since, stepped = None, seen.stepped
    if temperature < line_c - ADD_BELOW:
        cool_since = seen.cool_since if seen.cool_since is not None else now
        if now - cool_since >= COOL_FOR and level < ceiling:
            level, cool_since = level + 1, now
    elif temperature >= line_c - BACK_AT and level > floor and now - stepped >= BACK_EVERY:
        level, stepped = level - 1, now
    return Seen(level, now, temperature, cool_since, stepped)


def _load(path: Path) -> Seen | None:
    try:
        return Seen(**json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return None


def _store(path: Path, seen: Seen) -> None:
    """Whole or not at all. Two runs writing at once read the same past, so the last one does."""
    partial = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    with contextlib.suppress(OSError):
        partial.write_text(json.dumps(asdict(seen)), encoding="utf-8")
        partial.replace(path)


def _read_temperature(settings: Settings) -> float | None:
    return read_sensors(SensorSettings(sensor_url=settings.url, temperature_sensor=settings.temperature))[0]


@dataclass(frozen=True)
class Warmth:
    """The settings and the way the sensor is read, which a test replaces."""

    settings: Settings
    read: Callable[[Settings], float | None] = _read_temperature

    def look(self, directory: Path, now: float, base: int, budget: int) -> Look:
        """The workers allowed now. `base` is the fixed number, which stands while the sensor cannot
        be read; `budget` is what the machine's cores and memory allow."""
        ceiling = max(base, min(self.settings.max_workers, budget))
        path = directory / _STATE_FILE
        seen = _load(path)
        if seen is None or not 0 <= now - seen.at < FRESH:
            temperature = self.read(self.settings)
            if temperature is None:
                seen = Seen(base, now, None)
            else:
                seen = step(seen, now, temperature, base, ceiling, self.settings.line_c)
            _store(path, seen)
        if seen.temperature is None:
            return Look(base, None, hot=False)
        return Look(min(seen.level, ceiling), seen.temperature, hot=seen.temperature >= self.settings.line_c)


def default_warmth(env: dict[str, str], home: Path, out: Callable[[str], object] = print) -> Warmth | None:
    """This machine's warmth rule, or None where its settings file names no sensor. A file that
    cannot be obeyed is said and the fixed number kept."""
    path = config_dir(env, home) / "ledger.toml"
    try:
        settings = parse_settings(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        out(f"[ledger] {path}: {error}; keeping the fixed number of workers")
        return None
    return Warmth(settings) if settings else None
