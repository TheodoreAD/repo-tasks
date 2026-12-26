"""The lease against the real operating system: real processes, a real limit, small amounts of memory
really allocated. Runs beside other work: nothing here takes more than a few hundred MB.

On Linux it needs a systemd user manager, which a plain container has none of.
"""

import os
import shutil
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

import repo_tasks_lease as lease


def _can_limit() -> bool:
    if os.name == "nt":
        return True
    if not shutil.which("systemd-run"):
        return False
    probe = ["systemd-run", "--user", "--scope", "--quiet", "--collect", "-p", "MemoryMax=64M", "true"]
    return subprocess.run(probe, capture_output=True, check=False).returncode == 0


pytestmark = [
    pytest.mark.skipif(not _can_limit(), reason="no systemd user manager to set a limit with"),
    pytest.mark.timeout(120),
]

# Allocates in steps of 10 MB, touching every page, then says how far it came.
EAT = """
import sys, time
kept = []
for _ in range(int(sys.argv[1]) // 10):
    kept.append(bytearray(b"x") * (10 << 20))
time.sleep(float(sys.argv[2]) if len(sys.argv) > 2 else 0)
print("took", len(kept) * 10)
"""


def eat(megabytes: int, seconds: float = 0) -> list[str]:
    return [sys.executable, "-c", EAT, str(megabytes), str(seconds)]


@pytest.fixture
def limited(tmp_path: Path) -> Iterator[Callable[..., lease.LimitedRun]]:
    runs: list[lease.LimitedRun] = []

    def make(command: list[str], megabytes: int, seconds: float = 60) -> lease.LimitedRun:
        ident = uuid.uuid4().hex[:12]
        run = lease.LimitedRun(
            command, megabytes, ident=ident, seconds=seconds, report=tmp_path / ident, env=dict(os.environ)
        )
        runs.append(run)
        return run

    yield make
    for run in runs:
        run.close()


def wait(run: lease.LimitedRun, seconds: float = 60) -> lease.Ended:
    deadline = time.monotonic() + seconds
    while not run.poll():
        assert time.monotonic() < deadline, "the run did not end"
        time.sleep(0.02)
    return run.ended()


def started(run: lease.LimitedRun) -> dict[str, str]:
    where = run.start()
    run.go()
    return where


def test_a_command_inside_its_limit_ends_with_its_own_code(limited: Callable[..., lease.LimitedRun]):
    run = limited([sys.executable, "-c", "raise SystemExit(5)"], 200)
    started(run)
    ended = wait(run)
    assert (ended.code, ended.limit_hit) == (5, False)


@pytest.mark.parametrize("megabytes", [400, 2000], ids=["step-by-step", "far-over"])
def test_a_command_that_outgrows_its_limit_is_told_apart(limited: Callable[..., lease.LimitedRun], megabytes: int):
    run = limited(eat(megabytes), 150)
    started(run)
    ended = wait(run)
    assert ended.limit_hit
    assert ended.code != 0


def test_one_large_allocation_that_is_refused_counts_as_the_limit(limited: Callable[..., lease.LimitedRun]):
    """The peak stays far under the limit here, so only the system's own report can tell."""
    run = limited([sys.executable, "-c", "x = bytearray(b'x') * (1 << 30)"], 150)
    started(run)
    assert wait(run).limit_hit


def test_what_the_command_starts_is_under_the_same_limit(limited: Callable[..., lease.LimitedRun]):
    grandchild = f"import subprocess, sys; sys.exit(subprocess.run({eat(400)!r}).returncode != 0)"
    run = limited([sys.executable, "-c", grandchild], 150)
    started(run)
    assert wait(run).limit_hit


def test_nothing_starts_before_go(limited: Callable[..., lease.LimitedRun], tmp_path: Path):
    mark = tmp_path / "ran"
    run = limited([sys.executable, "-c", f"open({str(mark)!r}, 'w').close()"], 200)
    run.start()
    time.sleep(0.5)
    assert not mark.exists()
    run.go()
    assert wait(run).code == 0
    assert mark.exists()


def test_the_memory_of_a_run_can_be_read_from_outside(limited: Callable[..., lease.LimitedRun]):
    run = limited(eat(100, seconds=30), 300)
    where = started(run)
    deadline = time.monotonic() + 30
    while (used := lease.usage_mb(where))[0] < 90:
        assert time.monotonic() < deadline, f"read {used}"
        time.sleep(0.05)
    assert used[0] < 300


def test_stopping_a_run_ends_what_it_started(limited: Callable[..., lease.LimitedRun], tmp_path: Path):
    mark = tmp_path / "beat"
    beat = f"import time\nwhile True:\n    open({str(mark)!r}, 'a').write('x')\n    time.sleep(0.05)"
    parent = f"import subprocess, sys; subprocess.run([sys.executable, '-c', {beat!r}])"
    run = limited([sys.executable, "-c", parent], 200)
    started(run)
    deadline = time.monotonic() + 30
    while not mark.exists():
        assert time.monotonic() < deadline
        time.sleep(0.02)
    run.stop()
    time.sleep(0.5)
    size = mark.stat().st_size
    time.sleep(0.5)
    assert mark.stat().st_size == size


def test_a_command_that_does_not_exist_is_not_run(limited: Callable[..., lease.LimitedRun]):
    with pytest.raises(lease.LimitError, match="no such command"):
        limited(["no-such-command-here"], 200).start()
