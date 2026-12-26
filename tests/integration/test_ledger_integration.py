"""The capacity ledger between real processes.

The unit tier steps a fake clock and a fake liveness probe, which is the right way to test the rules
and cannot say two things: that `O_EXCL` really lets exactly as many processes take a slot as there
are slots when they all try at once, and that a holder which really died is seen as dead by the
platform's own probe (on Windows a different code path from POSIX, and the one where `os.kill(pid, 0)`
would have terminated the process). Needs neither Docker nor a network; the children are this
interpreter, started and stopped by the test.
"""

import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from repo_tasks.ledger import Ledger, Machine

_ENV_CAPACITY = "REPO_TASKS_LEDGER_CAPACITY"

# A process that tries once, says whether it got a slot, and keeps it until it is stopped.
_CHILD = textwrap.dedent(
    """
    import sys, time
    from pathlib import Path
    from repo_tasks.ledger import Ledger

    ledger = Ledger(Path(sys.argv[1]))
    grant = ledger.acquire("child", 1)
    print("granted" if grant else "refused", flush=True)
    time.sleep(60)
    """
)


def _start(directory: Path, capacity: int) -> subprocess.Popen[str]:
    env = {**os.environ, _ENV_CAPACITY: str(capacity)}
    return subprocess.Popen(
        [sys.executable, "-c", _CHILD, str(directory)],
        stdout=subprocess.PIPE,
        text=True,
        env=env,
    )


def _answer(child: subprocess.Popen[str]) -> str:
    assert child.stdout is not None
    return child.stdout.readline().strip()


def test_processes_that_all_try_at_once_take_exactly_as_many_slots_as_there_are(tmp_path):
    directory = tmp_path / "ledger"
    children = [_start(directory, capacity=2) for _ in range(6)]
    try:
        answers = [_answer(child) for child in children]
    finally:
        for child in children:
            child.kill()
            child.wait()
    assert sorted(answers).count("granted") == 2
    assert sorted(answers).count("refused") == 4


# A gate that holds what it is granted and, at each line on its input, asks again as it does between
# two commands, then runs a command on what it may start now.
_GATE = textwrap.dedent(
    """
    import os, subprocess, sys
    from pathlib import Path
    from repo_tasks.ledger import Ledger, ask_again, hold

    ledger = Ledger(Path(sys.argv[1]))
    with hold("gate", ledger=ledger, want=4) as grant:
        print(grant.workers, flush=True)
        for _ in sys.stdin:
            workers = ask_again(4, ledger=ledger)
            subprocess.run([sys.executable, "-c", "pass"], check=True)
            print(workers, flush=True)
    """
)

# A merge: first in line, wanting three, saying what it got and keeping it until its input closes.
_MERGE = textwrap.dedent(
    """
    import sys
    from pathlib import Path
    from repo_tasks.ledger import Ledger, hold

    ledger = Ledger(Path(sys.argv[1]))
    with hold("merge", ledger=ledger, want=3, poll=0.05, first=True, out=lambda line: None) as grant:
        print(grant.workers, flush=True)
        sys.stdin.read()
    """
)


def test_a_first_run_gets_its_workers_at_the_holders_next_command_and_the_holder_ends_green(tmp_path):
    directory = tmp_path / "ledger"
    env = {name: value for name, value in os.environ.items() if not name.startswith("REPO_TASKS_LEDGER")}
    env[_ENV_CAPACITY] = "4"
    watched = Ledger(directory, env=env)

    def start(script: str) -> subprocess.Popen[str]:
        command = [sys.executable, "-c", script, str(directory)]
        return subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env)

    gate = start(_GATE)
    merge = None
    try:
        assert _answer(gate) == "4"
        merge = start(_MERGE)
        deadline = time.monotonic() + 30
        while not watched.waiting():
            assert time.monotonic() < deadline, "the merge never queued"
            time.sleep(0.05)
        assert gate.stdin is not None
        print("next", file=gate.stdin, flush=True)
        assert _answer(gate) == "1"
        assert _answer(merge) == "3"
        merge.communicate(timeout=30)
        gate.communicate(timeout=30)
    finally:
        for child in (gate, merge):
            if child is not None and child.poll() is None:
                child.kill()
                child.wait()
    assert merge is not None
    assert (gate.returncode, merge.returncode) == (0, 0)


@pytest.fixture
def parent(tmp_path, monkeypatch) -> Ledger:
    monkeypatch.setenv(_ENV_CAPACITY, "1")
    return Ledger(tmp_path / "ledger", machine=Machine(cores=2, memory=None))


def test_a_pytest_started_by_hand_holds_a_slot_for_as_long_as_it_runs(tmp_path):
    directory = tmp_path / "ledger"
    (tmp_path / "test_holds.py").write_text(
        "from pathlib import Path\n\n\ndef test_holds():\n"
        f"    assert [p.name for p in Path({str(directory)!r}).glob('slot-*.json')] == ['slot-0.json']\n",
        encoding="utf-8",
    )
    env = {
        **{name: value for name, value in os.environ.items() if not name.startswith("REPO_TASKS_LEDGER")},
        "REPO_TASKS_LEDGER": "1",
        "REPO_TASKS_LEDGER_DIR": str(directory),
    }
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_holds.py"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert list(directory.glob("slot-*.json")) == []


def test_a_holder_that_was_killed_is_seen_as_dead_and_its_slot_is_taken_over(tmp_path, parent):
    child = _start(tmp_path / "ledger", capacity=1)
    try:
        assert _answer(child) == "granted"
        assert parent.acquire("parent", 1) is None  # the one slot is really held
    finally:
        child.kill()
        child.wait()
    grant = parent.acquire("parent", 1)
    assert grant is not None
    assert grant.workers == 1
