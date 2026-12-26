"""The lease against the real operating system: real processes, a real limit, small amounts of memory
really allocated. Runs beside other work: nothing here takes more than a few hundred MB.

On Linux it needs a systemd user manager, which a plain container has none of.
"""

import json
import os
import shutil
import signal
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


# -- `lease run`, as it is started ------------------------------------------------------------------

# Waits for the file `release`, adding to `beat` while it does, so that a test can see it live.
HOLD = """
import pathlib, sys, time
beat, release = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
while not release.exists():
    with beat.open("a") as handle:
        handle.write("x")
    time.sleep(0.05)
"""
# The first to get here takes more than it was promised, any later one stays inside.
RACE = """
import os, sys
try:
    os.close(os.open(sys.argv[1], os.O_CREAT | os.O_EXCL))
    megabytes = 700
except FileExistsError:
    megabytes = 300
kept = [bytearray(b"x") * (10 << 20) for _ in range(megabytes // 10)]
"""


class Box:
    """A machine of its own for `lease run`: its state and settings in a folder, and 600 MB to give."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        config = folder / "config" / "repo-tasks"
        config.mkdir(parents=True)
        (config / "lease.toml").write_text("reserve-mb = 0\nmax-memory-mb = 600\nmax-workers = 4\n", encoding="utf-8")
        inherited = {
            name: value for name, value in os.environ.items() if not name.startswith(("REPO_TASKS_", "PYTEST_XDIST"))
        }
        self.env = {**inherited, "XDG_CONFIG_HOME": str(folder / "config"), "XDG_STATE_HOME": str(folder / "state")}
        self.started: list[subprocess.Popen[str]] = []

    def command(self, *options: str, memory: int = 100, run: list[str]) -> list[str]:
        limits = ["--memory", str(memory), "--minutes", "2", *options]
        return [sys.executable, str(Path(lease.__file__)), "run", *limits, "--", *run]

    def start(self, *options: str, memory: int = 100, run: list[str]) -> "subprocess.Popen[str]":
        process = subprocess.Popen(
            self.command(*options, memory=memory, run=run),
            env=self.env,
            cwd=self.folder,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        self.started.append(process)
        return process

    def hold(self, name: str, *options: str, memory: int = 100) -> "subprocess.Popen[str]":
        """A run that stays until `release(name)`, started and seen to be running."""
        beat = self.folder / f"beat-{name}"
        process = self.start(
            *options, memory=memory, run=[sys.executable, "-c", HOLD, str(beat), str(self.folder / f"release-{name}")]
        )
        deadline = time.monotonic() + 60
        while not beat.exists():
            assert process.poll() is None, process.communicate()[1]
            assert time.monotonic() < deadline
            time.sleep(0.02)
        return process

    def release(self, name: str) -> None:
        (self.folder / f"release-{name}").touch()

    def beats(self, name: str) -> int:
        return (self.folder / f"beat-{name}").stat().st_size

    def records(self) -> list[list[dict[str, object]]]:
        found = sorted((self.folder / "state" / "repo-tasks" / "runs").rglob("*.jsonl"))
        return [[json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] for path in found]

    def holder_pid(self) -> int:
        (path,) = (self.folder / "state" / "repo-tasks" / "leases").glob("lease-*.json")
        return int(json.loads(path.read_bytes()[:4096])["pid"])


@pytest.fixture
def box(tmp_path: Path) -> Iterator[Box]:
    box = Box(tmp_path)
    yield box
    for process in box.started:
        if process.poll() is None:
            process.kill()
        if process.stdin is not None and process.stdin.closed:
            process.stdin = None  # a test that closed it; communicate would flush it
        process.communicate(timeout=30)


def finish(process: "subprocess.Popen[str]", seconds: float = 90) -> tuple[int, str]:
    process.wait(timeout=seconds)
    assert process.stderr is not None
    return process.returncode, process.stderr.read()


def test_a_run_passes_its_code_on_and_leaves_a_record(box: Box):
    code, said = finish(box.start(run=[sys.executable, "-c", "raise SystemExit(3)"]))
    assert code == 3, said
    (record,) = box.records()
    assert [line["record"] for line in record] == ["run", "machine", "part", "run"]
    assert record[2]["ending"] == "failed"
    assert record[-1]["result"] == "failed"


@pytest.mark.parametrize("own", [75, 76])
def test_a_commands_own_75_or_76_is_not_taken_for_the_leases(box: Box, own: int):
    code, said = finish(box.start(run=[sys.executable, "-c", f"raise SystemExit({own})"]))
    assert code == 1, said


def test_the_command_is_told_its_workers(box: Box):
    show = "import os; print(os.environ['REPO_TASKS_LEASE_WORKERS'], os.environ['PYTEST_XDIST_AUTO_NUM_WORKERS'])"
    process = box.start("--workers", "1-3", run=[sys.executable, "-c", show])
    assert process.communicate(timeout=90)[0].split() == ["3", "3"]


def test_a_lease_inside_a_lease_runs_under_it_and_does_not_wait(box: Box):
    inner = box.command("--wait", "0", memory=600, run=[sys.executable, "-c", "raise SystemExit(4)"])
    code, said = finish(box.start(memory=600, run=inner))
    assert code == 4, said
    assert len(box.records()) == 1


@pytest.mark.parametrize("attempt", range(5))
def test_two_that_ask_at_once_for_the_last_memory_get_it_once(box: Box, attempt: int):
    release = str(box.folder / "release-both")
    two = [
        box.start("--wait", "0", memory=400, run=[sys.executable, "-c", HOLD, str(box.folder / f"b{n}"), release])
        for n in (1, 2)
    ]
    deadline = time.monotonic() + 60
    while all(process.poll() is None for process in two):
        assert time.monotonic() < deadline, "both got it, or neither came to an answer"
        time.sleep(0.02)
    box.release("both")
    codes = sorted(finish(process)[0] for process in two)
    assert codes == [0, lease.NOT_RUN_EXIT]


@pytest.mark.parametrize("attempt", range(5))
def test_the_one_that_outgrows_its_lease_ends_alone(box: Box, attempt: int):
    small = box.hold("small", memory=150)
    marker = str(box.folder / "raced")
    two = [box.start("--wait", "2", memory=400, run=[sys.executable, "-c", RACE, marker]) for _ in range(2)]
    codes = sorted(finish(process)[0] for process in two)
    assert codes == [0, lease.LIMIT_EXIT]
    before = box.beats("small")
    time.sleep(0.2)
    assert small.poll() is None
    assert box.beats("small") > before
    box.release("small")
    assert finish(small)[0] == 0
    endings = sorted(str(record[-1]["result"]) for record in box.records())
    assert endings == ["limit", "passed", "passed"]


def test_a_killed_holder_frees_its_lease_and_ends_its_command(box: Box):
    box.hold("victim", memory=500)
    os.kill(box.holder_pid(), signal.SIGTERM if os.name == "nt" else signal.SIGKILL)
    code, said = finish(box.start("--wait", "0.5", memory=500, run=[sys.executable, "-c", "pass"]))
    assert code == 0, said
    time.sleep(0.5)
    before = box.beats("victim")
    time.sleep(0.5)
    assert box.beats("victim") == before


@pytest.mark.parametrize("closes", [True, False], ids=["closed", "silent"])
def test_a_lost_client_ends_the_run(box: Box, closes: bool):
    process = box.hold("client", "--client-alive", "3")
    assert process.stdin is not None
    if closes:
        process.stdin.close()
    code, said = finish(process, seconds=60)
    assert code == lease.LIMIT_EXIT, said
    assert "the client is gone" in said
    assert box.records()[0][-1]["result"] == "connection"


def test_a_client_that_gives_signs_of_life_keeps_its_run(box: Box):
    process = box.hold("client", "--client-alive", "3")
    assert process.stdin is not None
    for _ in range(10):
        process.stdin.write("\n")
        process.stdin.flush()
        time.sleep(0.5)
    assert process.poll() is None
    box.release("client")
    assert finish(process)[0] == 0


def test_a_run_ends_at_its_time(box: Box):
    started_at = time.monotonic()
    code, said = finish(box.start("--minutes", "0.05", run=[sys.executable, "-c", "import time; time.sleep(60)"]))
    assert code == lease.LIMIT_EXIT, said
    assert time.monotonic() - started_at < 30
    assert box.records()[0][-1]["result"] == "time"


def test_more_than_the_machine_has_is_refused_at_once(box: Box):
    started_at = time.monotonic()
    code, said = finish(box.start("--wait", "10", memory=601, run=[sys.executable, "-c", "pass"]))
    assert code == lease.NOT_RUN_EXIT, said
    assert time.monotonic() - started_at < 30
    assert box.records()[0][-1]["result"] == "not run"


@pytest.mark.parametrize(
    "args",
    [["run", "--memory", "10", "--minutes", "1"], ["run", "--", "true"], ["run", "--memory", "x", "--", "true"]],
    ids=["no-command", "no-limits", "not-a-number"],
)
def test_a_request_that_means_nothing_is_not_run(args: list[str]):
    with pytest.raises(SystemExit) as ended:
        lease.parse_order(args)
    assert ended.value.code == lease.NOT_RUN_EXIT
