"""The slowest tests and files, printed at the end of a run of 50 tests or more, where the repo asks
with `repo-tasks.toml`'s `[test] slowest = true`. So a test that grows slow is seen by whoever ran
it. It informs and never fails a run: wall times stretch several-fold on a busy machine.

A `>` marks a unit test over a second, or a file over ten in all; a file on `[test] heavy` is
expected to be slow and is never marked. `heavy.py` reads the file, importing nothing of
`repo_tasks`."""

from collections import defaultdict
from collections.abc import Mapping
from pathlib import Path, PurePosixPath

import pytest

from . import heavy
from .repo_toml import read_test_table

SHOWN = 10
# A run of a few tests is someone looking at them: their times are in `--durations`.
FEWEST = 50
UNIT_TEST_SECONDS = 1.0
FILE_SECONDS = 10.0


def table(seconds: Mapping[str, float], listed_heavy: tuple[str, ...] = ()) -> list[str]:
    """The lines to print for `seconds` (test node id -> its setup, call and teardown together); none
    for a run under `FEWEST` tests."""
    if len(seconds) < FEWEST:
        return []
    files: defaultdict[str, float] = defaultdict(float)
    for node, took in seconds.items():
        files[node.split("::", 1)[0]] += took
    lines = ["slowest tests (wall seconds, so a busy machine inflates them):"]
    for node, took in sorted(seconds.items(), key=lambda item: -item[1])[:SHOWN]:
        over = node.startswith("tests/unit/") and took > UNIT_TEST_SECONDS
        lines.append(f"  {'>' if over else ' '} {took:6.1f}  {node}")
    lines.append("slowest files:")
    for path, took in sorted(files.items(), key=lambda item: -item[1])[:SHOWN]:
        listed = any(PurePosixPath(path).match(pattern) for pattern in listed_heavy)
        lines.append(f"  {'>' if took > FILE_SECONDS and not listed else ' '} {took:6.1f}  {path}")
    return lines


class Slowest:
    """Adds up each test's time from the reports, which reach the controller from every xdist worker."""

    def __init__(self, heavy: tuple[str, ...]) -> None:
        self.heavy = heavy
        self.seconds: defaultdict[str, float] = defaultdict(float)

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        self.seconds[report.nodeid] += report.duration

    def pytest_terminal_summary(self, terminalreporter: pytest.TerminalReporter) -> None:
        for line in table(self.seconds, self.heavy):
            terminalreporter.write_line(line)


def declared(root: Path) -> tuple[str, ...] | None:
    """The repo's heavy list where it asks for the table, else None."""
    if read_test_table(root).get("slowest") is not True:
        return None
    return tuple(path for path, _ in heavy.declared(root))


def register(config: pytest.Config) -> None:
    listed = declared(config.rootpath)
    if listed is not None:
        config.pluginmanager.register(Slowest(listed), "repo_tasks_slowest")
