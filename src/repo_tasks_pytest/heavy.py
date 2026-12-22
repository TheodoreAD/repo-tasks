"""`repo-tasks.toml`'s `[test] heavy` as the plugin reads it: the paths, and the seconds an entry
records. A file with recorded seconds is collected first, longest first, so under xdist it starts at
minute zero instead of being the tail the other workers wait for. A repo recording none keeps
pytest's order. Lenient where the file is wrong: the tasks that read it say what is wrong."""

import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import cast

import pytest


def table(root: Path) -> dict[str, object]:
    """The `[test]` table, empty where there is none."""
    try:
        data = tomllib.loads((root / "repo-tasks.toml").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    test = data.get("test")
    return cast(dict[str, object], test) if isinstance(test, dict) else {}


def declared(root: Path) -> list[tuple[str, float]]:
    """(path glob, seconds) of each heavy entry; 0 where it records none."""
    entries = table(root).get("heavy")
    found: list[tuple[str, float]] = []
    for entry in cast(list[object], entries) if isinstance(entries, list) else []:
        fields = cast(dict[str, object], entry) if isinstance(entry, dict) else {"path": entry}
        path, seconds = fields.get("path"), fields.get("seconds", 0)
        if isinstance(path, str) and path:
            found.append((path, float(seconds) if isinstance(seconds, int | float) else 0.0))
    return found


def seconds_by_file(root: Path) -> dict[Path, float]:
    """Each file an entry with seconds names, the longest where two name it."""
    found: dict[Path, float] = {}
    for pattern, seconds in declared(root):
        if seconds <= 0:
            continue
        try:
            files = list(root.glob(pattern))
        except (ValueError, NotImplementedError):
            continue
        for path in files:
            found[path.resolve()] = max(seconds, found.get(path.resolve(), 0.0))
    return found


class LongestFirst:
    """Reorders collection. A pure function of the file names, and the sort is stable, so every
    xdist worker computes the same order, which xdist requires."""

    def __init__(self, seconds: Mapping[Path, float]) -> None:
        self.seconds = seconds

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(self, items: list[pytest.Item]) -> None:
        items.sort(key=lambda item: -self.seconds.get(item.path.resolve(), 0.0))


def register(config: pytest.Config) -> None:
    if seconds := seconds_by_file(config.rootpath):
        config.pluginmanager.register(LongestFirst(seconds), "repo_tasks_longest_first")
