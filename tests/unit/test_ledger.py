"""Tests for repo_tasks.ledger: the shared record of how many workers runs on one machine may use.

Every test builds a `Ledger` on a directory under `tmp_path` with a stepped clock, a liveness probe it
controls and a machine it names, so nothing sleeps, nothing reads the real home and no real process is
asked about. What only real processes can show (an `O_EXCL` race between two of them, a holder that
really died) is `tests/integration/test_ledger_integration.py`."""

import json
import os
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from repo_tasks import ledger
from repo_tasks.ledger import (
    Grant,
    Ledger,
    Machine,
    SlotTimeoutError,
    ask_again,
    grant_for,
    held_workers,
    hold,
    hold_for_the_run,
    on_timeout,
    slot,
)


class _Clock:
    """A clock the test steps. It starts at the real time so a file's own mtime, which the OS sets,
    is about now on it."""

    def __init__(self) -> None:
        self.now = time.time()

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class _Alive:
    """A liveness probe: every pid is alive until the test says it died."""

    def __init__(self) -> None:
        self.dead: set[int] = set()

    def __call__(self, pid: int) -> bool:
        return pid not in self.dead


_MACHINE = Machine(cores=10, memory=64 << 30)  # a budget of 8 workers


@pytest.fixture
def clock() -> _Clock:
    return _Clock()


@pytest.fixture
def alive() -> _Alive:
    return _Alive()


@pytest.fixture
def make(tmp_path: Path, clock: _Clock, alive: _Alive):
    """A factory of ledgers on one shared directory, one per pretend process."""

    def build(pid: int, *, env: dict[str, str] | None = None, machine: Machine | None = _MACHINE) -> Ledger:
        return Ledger(tmp_path / "ledger", clock=clock, alive=alive, machine=machine, env=env or {}, pid=pid)

    return build


@pytest.mark.parametrize("busy", ["reap.lock", "slot-0.json"])
def test_a_file_windows_is_still_deleting_counts_as_taken(make, monkeypatch, busy):
    """Windows answers PermissionError there. Let through, the run went on without a slot."""
    real_open = os.open

    def deleting(path, flags, *rest):
        if Path(path).name == busy:
            raise PermissionError(13, "Access is denied", str(path))
        return real_open(path, flags, *rest)

    monkeypatch.setattr(ledger.os, "open", deleting)
    first = make(1)
    _ = first.enqueue("run")
    grant = first.acquire("run", 1)
    assert grant is not None
    assert grant.path.name == ("slot-1.json" if busy == "slot-0.json" else "slot-0.json")


# -- where it lives and how big the budget is -------------------------------------------------


def test_the_state_directory_follows_xdg_state_home(tmp_path):
    env = {"XDG_STATE_HOME": str(tmp_path / "state")}
    assert ledger.state_dir(env, tmp_path / "home") == tmp_path / "state" / "repo-tasks" / "ledger"


def test_without_xdg_state_home_it_is_under_dot_local_state_in_the_home(tmp_path):
    assert ledger.state_dir({}, tmp_path / "home") == tmp_path / "home" / ".local" / "state" / "repo-tasks" / "ledger"


def test_an_explicit_directory_beats_both(tmp_path):
    env = {"REPO_TASKS_LEDGER_DIR": str(tmp_path / "here"), "XDG_STATE_HOME": str(tmp_path / "state")}
    assert ledger.state_dir(env, tmp_path / "home") == tmp_path / "here"


def test_the_default_ledger_reads_the_home_when_asked_and_not_before(monkeypatch, tmp_path):
    # The fixture points HOME and USERPROFILE at a fake home and removes XDG_STATE_HOME.
    found = ledger.default_ledger()
    assert found.directory == Path.home() / ".local" / "state" / "repo-tasks" / "ledger"
    assert not found.directory.exists()


@pytest.mark.parametrize(
    ("machine", "expected"),
    [
        (Machine(cores=10, memory=64 << 30), 8),  # 80% of the cores
        (Machine(cores=64, memory=8 << 30), 6),  # memory is the lower: 80% of 8 GiB at 1 GiB a worker
        (Machine(cores=10, memory=None), 8),  # the OS would not say: the cores decide
        (Machine(cores=1, memory=1 << 30), 1),  # never below one
    ],
    ids=["cpu-bound", "memory-bound", "memory-unknown", "tiny"],
)
def test_the_budget_is_the_lower_of_the_cpu_and_memory_share(machine, expected):
    assert ledger.budget(machine) == expected


def test_capacity_prefers_the_environment_then_the_file_then_the_machine(make, tmp_path):
    assert make(1).capacity() == 8
    (tmp_path / "ledger").mkdir()
    (tmp_path / "ledger" / "capacity").write_text("5\n", encoding="utf-8")
    assert make(1).capacity() == 5
    assert make(1, env={"REPO_TASKS_LEDGER_CAPACITY": "3"}).capacity() == 3


@pytest.mark.parametrize("junk", ["", "abc", "0", "-2"])
def test_a_junk_capacity_is_ignored(make, tmp_path, junk):
    (tmp_path / "ledger").mkdir()
    (tmp_path / "ledger" / "capacity").write_text(junk, encoding="utf-8")
    assert make(1).capacity() == 8


def test_a_run_may_ask_for_half_the_budget_unless_told_otherwise(make):
    assert make(1).worker_cap() == 4
    assert make(1, env={"REPO_TASKS_MAX_WORKERS": "6"}).worker_cap() == 6
    assert make(1, env={"REPO_TASKS_MAX_WORKERS": "99"}).worker_cap() == 8


# -- what a run is granted ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("want", "claimed", "total", "expected"),
    [
        (4, [], 8, 4),  # alone: what it asked for
        (12, [], 8, 8),  # alone, asking for more than there is
        (4, [4], 8, 4),  # room for all of it
        (4, [6], 8, 2),  # what is left, which is at least a quarter of what it wants
        (4, [7], 8, 1),  # exactly the floor
        (8, [7], 8, None),  # one worker left is under a quarter of eight
        (4, [8], 8, None),  # nothing left
        (4, [0], 8, 4),  # a holder that never said counts as one
    ],
)
def test_the_grant_is_what_is_left_and_waits_below_a_quarter_of_the_wish(want, claimed, total, expected):
    assert ledger.grant_for(want, claimed, total) == expected


# -- taking and releasing slots -----------------------------------------------------------------


def test_a_lone_run_takes_what_it_asked_for_and_the_slot_is_a_file(make, tmp_path):
    grant = make(10).acquire("test.unit", 4)
    assert grant == Grant(tmp_path / "ledger" / "slot-0.json", 4)
    record = json.loads(grant.path.read_text(encoding="utf-8"))
    assert (record["pid"], record["label"], record["workers"]) == (10, "test.unit", 4)


def test_the_next_run_takes_what_is_left_and_the_one_after_waits(make):
    first, second, third = make(1), make(2), make(3)
    assert first.acquire("a", 4).workers == 4
    assert second.acquire("b", 4).workers == 4
    assert third.acquire("c", 4) is None
    assert third.claimed() == [4, 4]


def test_releasing_frees_the_workers_for_the_next_run(make):
    first, second = make(1), make(2)
    grant = first.acquire("a", 8)
    assert second.acquire("b", 4) is None
    first.release(grant)
    assert second.acquire("b", 4).workers == 4


def test_a_second_release_is_harmless(make):
    ledger_ = make(1)
    grant = ledger_.acquire("a", 2)
    ledger_.release(grant)
    ledger_.release(grant)


def test_a_holder_whose_process_died_is_reaped_and_does_not_block(make, alive):
    dead, living = make(1), make(2)
    dead.acquire("a", 8)
    alive.dead.add(1)
    assert living.acquire("b", 4).workers == 4
    assert [holder["pid"] for holder in living.holders()] == [2]


def test_a_holder_that_has_held_for_over_six_hours_is_taken_for_a_reused_pid(make, clock):
    old, new = make(1), make(2)
    old.acquire("a", 8)
    clock.now += ledger.MAX_AGE + 1
    assert new.acquire("b", 4).workers == 4


def test_a_file_never_finished_being_written_is_reaped_after_the_grace_period(make, clock, tmp_path):
    (tmp_path / "ledger").mkdir()
    half = tmp_path / "ledger" / "slot-0.json"
    half.write_text("", encoding="utf-8")
    os.utime(half, (clock.now, clock.now))
    # Inside the grace period it might be mid-write, so it is neither read as a holder nor removed.
    assert make(1).holders() == []
    make(1).reap()
    assert half.exists()
    clock.now += ledger.GRACE + 1
    make(1).reap()
    assert not half.exists()


def test_a_corrupt_slot_does_not_stop_a_run_from_taking_another(make, clock, tmp_path):
    (tmp_path / "ledger").mkdir()
    bad = tmp_path / "ledger" / "slot-0.json"
    bad.write_text("{not json", encoding="utf-8")
    os.utime(bad, (clock.now - 60, clock.now - 60))
    assert make(1).acquire("a", 4).path.name == "slot-0.json"


def test_the_first_in_the_queue_is_served_first(make, clock):
    early, late = make(1), make(2)
    early.enqueue("a")
    clock.now += 1
    late.enqueue("b")
    assert late.acquire("b", 4) is None
    assert early.acquire("a", 4) is not None


def test_a_waiter_that_died_does_not_hold_the_queue(make, clock, alive):
    ghost, live = make(1), make(2)
    ghost.enqueue("a")
    clock.now += 1
    live.enqueue("b")
    alive.dead.add(1)
    assert live.acquire("b", 4) is not None


def test_there_are_never_more_slots_than_workers(make):
    env = {"REPO_TASKS_LEDGER_CAPACITY": "2"}
    runs = [make(pid, env=env) for pid in (1, 2, 3)]
    assert runs[0].acquire("a", 1).workers == 1
    assert runs[1].acquire("b", 1).workers == 1
    assert runs[2].acquire("c", 1) is None


def test_status_lists_who_holds_what_and_who_waits(make, clock):
    first = make(1)
    first.acquire("test.unit", 4)
    make(2).enqueue("test.related")
    clock.now += 30
    lines = first.status_lines()
    assert "capacity: 4 of 8 workers spent" in lines
    assert "  holding: pid 1 test.unit 4 worker(s) for 30 s" in lines
    assert "  waiting: 1" in lines


# -- holding one around a run ---------------------------------------------------------------------


def _hold(ledger_: Ledger, env: dict[str, str], clock: _Clock, lines: list[str], **kwargs):
    return hold("test.unit", ledger=ledger_, sleep=clock.sleep, out=lines.append, environ=env, **kwargs)


def test_hold_gives_the_body_its_grant_and_the_children_what_to_know(make, clock):
    env: dict[str, str] = {}
    lines: list[str] = []
    with _hold(make(1), env, clock, lines, want=3) as grant:
        assert grant is not None
        assert grant.workers == 3
        assert env["REPO_TASKS_LEDGER_WORKERS"] == "3"
        assert "REPO_TASKS_LEDGER_HELD" in env
        assert grant.path.exists()
    assert env == {}
    assert not grant.path.exists()
    assert lines == []


def test_hold_with_no_wish_asks_for_the_per_run_cap(make, clock):
    with _hold(make(1), {}, clock, []) as grant:
        assert grant is not None
        assert grant.workers == 4


def test_hold_restores_the_environment_it_found(make, clock):
    env = {"REPO_TASKS_LEDGER_WORKERS": "9"}
    with _hold(make(1), env, clock, [], want=2):
        pass
    assert env == {"REPO_TASKS_LEDGER_WORKERS": "9"}


def test_a_run_inside_a_holder_takes_nothing_and_does_not_wait(make, clock, tmp_path):
    env = {"REPO_TASKS_LEDGER_HELD": "123"}
    with _hold(make(1), env, clock, []) as grant:
        assert grant is None
    assert not (tmp_path / "ledger").exists()


def test_hold_releases_the_slot_when_the_body_raises(make, clock):
    ledger_ = make(1)
    with pytest.raises(RuntimeError, match="boom"), _hold(ledger_, {}, clock, [], want=2):
        raise RuntimeError("boom")
    assert ledger_.holders() == []
    assert ledger_.waiting() == []


def test_hold_waits_its_turn_reports_it_and_never_sleeps_for_real(make, clock):
    blocker = make(1)
    blocker.acquire("other", 8)
    lines: list[str] = []
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        clock.sleep(seconds)
        if len(slept) == 25:  # the blocker finishes after 25 polls
            blocker.release(Grant(blocker.directory / "slot-0.json", 8))

    waiter = make(2)
    with hold("test.unit", ledger=waiter, want=4, poll=1.0, sleep=sleep, out=lines.append, environ={}) as grant:
        assert grant is not None
        assert grant.workers == 4
    assert len(slept) == 25
    assert any("waiting for a slot (8 of 8 workers spent) [test.unit]; held by pid " in line for line in lines)
    assert len([line for line in lines if "waiting" in line]) == 2  # at 0 s and at 20 s, not every poll


def test_a_run_asked_to_run_past_the_timeout_says_so_and_runs_anyway(make, clock):
    make(1).acquire("other", 8)
    lines: list[str] = []
    with _hold(make(2), {}, clock, lines, want=4, timeout=60.0, then="run") as grant:
        assert grant is None
    assert any('no slot in 60 s; running anyway, as on-timeout = "run" asks' in line for line in lines)
    assert make(2).waiting() == []


def test_a_run_asked_to_run_goes_ahead_at_once_where_the_directory_cannot_be_written(make, clock, tmp_path):
    (tmp_path / "ledger").write_text("a file where the directory should be", encoding="utf-8")
    lines: list[str] = []
    ran = False
    with _hold(make(1), {}, clock, lines, want=2, then="run") as grant:
        ran = True
        assert grant is None
    assert ran
    assert any(line.startswith("[ledger] unavailable (") and line.endswith("running without a slot") for line in lines)


def test_a_timeout_in_the_environment_is_read(make, clock):
    make(1).acquire("other", 8)
    lines: list[str] = []
    env = {"REPO_TASKS_LEDGER_TIMEOUT": "7", "REPO_TASKS_LEDGER_ON_TIMEOUT": "run"}
    with _hold(make(2), env, clock, lines, want=4) as grant:
        assert grant is None
    assert any("no slot in 7 s" in line for line in lines)


@pytest.mark.parametrize(("value", "expected"), [("1", True), ("true", True), ("ON", True), ("0", False), ("", False)])
def test_the_ledger_is_off_unless_the_environment_asks_for_it(value, expected):
    assert ledger.enabled({"REPO_TASKS_LEDGER": value}) is expected


def test_the_ledger_is_off_by_default():
    assert ledger.enabled({}) is False


def test_this_process_is_alive_to_the_probe_and_a_nonsense_pid_is_not():
    assert ledger.pid_alive(os.getpid())
    assert not ledger.pid_alive(0)
    assert not ledger.pid_alive(-5)


# -- first in line, a whole gate, a repo's own task -------------------------------------------------


def test_a_first_in_line_waiter_is_served_before_one_that_came_earlier(make, clock):
    early, merge = make(1), make(2)
    early.enqueue("test.unit")
    clock.sleep(5)
    merge.enqueue("merge", first=True)
    assert [pid for _, pid in early.waiting()] == [2, 1]
    assert early.acquire("test.unit", 2) is None
    assert merge.acquire("merge", 2, first=True) is not None


@pytest.mark.parametrize(
    ("claimed", "least", "expected"),
    [([7], 2, None), ([6], 2, 2), ([7], 1, 1), ([], 2, 4)],
    ids=["below-its-share", "its-share", "an-ordinary-run", "alone"],
)
def test_a_run_first_in_line_does_not_start_on_less_than_its_share(claimed, least, expected):
    assert grant_for(4, claimed, 8, least) == expected


def test_a_nested_run_learns_what_the_holder_was_granted():
    assert held_workers({"REPO_TASKS_LEDGER_HELD": "1", "REPO_TASKS_LEDGER_WORKERS": "3"}) == 3
    assert held_workers({"REPO_TASKS_LEDGER_WORKERS": "3"}) is None
    assert held_workers({"REPO_TASKS_LEDGER_HELD": "1"}) is None


def _for_the_run(ledger_: Ledger, env: dict[str, str], want: int | None = 3):
    ends: list[Callable[[], object]] = []
    lowered: list[bool] = []
    hold_for_the_run(
        "quality.gate",
        want,
        ledger=ledger_,
        environ=env,
        at_exit=ends.append,
        lower=lambda: lowered.append(True),
    )
    return ends, lowered


def test_a_slot_for_the_run_is_kept_until_the_process_ends(make):
    env = {"REPO_TASKS_LEDGER": "1"}
    ledger_ = make(1)
    ends, lowered = _for_the_run(ledger_, env)
    assert ledger_.claimed() == [3]
    assert held_workers(env) == 3
    assert lowered == [True]
    ends[0]()
    assert ledger_.claimed() == []
    assert env == {"REPO_TASKS_LEDGER": "1"}


@pytest.mark.parametrize("env", [{}, {"REPO_TASKS_LEDGER": "1", "REPO_TASKS_LEDGER_HELD": "9"}], ids=["off", "held"])
def test_a_slot_for_the_run_is_not_taken_when_off_or_already_held(make, tmp_path, env):
    ends, lowered = _for_the_run(make(1), dict(env))
    assert (ends, lowered) == ([], [])
    assert not (tmp_path / "ledger").exists()


def test_a_repos_own_task_takes_nothing_where_the_ledger_is_off(monkeypatch, tmp_path):
    monkeypatch.setenv("REPO_TASKS_LEDGER_DIR", str(tmp_path / "ledger"))
    with slot("maps.lint", want=1) as workers:
        assert workers == 1
    assert not (tmp_path / "ledger").exists()


def test_a_repos_own_task_holds_a_slot_for_the_function_it_decorates(monkeypatch, tmp_path):
    directory = tmp_path / "ledger"
    monkeypatch.setenv("REPO_TASKS_LEDGER", "1")
    monkeypatch.setenv("REPO_TASKS_LEDGER_DIR", str(directory))
    monkeypatch.setattr(ledger, "lower_priority", lambda: None)

    @slot("balance", want=1)
    def body() -> list[str]:
        return sorted(path.name for path in directory.glob("slot-*.json"))

    assert body() == ["slot-0.json"]
    assert list(directory.glob("slot-*.json")) == []


def test_a_run_that_stops_on_a_timeout_raises_and_leaves_no_ticket(make, clock, tmp_path):
    assert make(1).acquire("other", 8) is not None
    with (
        pytest.raises(SlotTimeoutError) as stopped,
        _hold(make(2), {}, clock, [], want=2, timeout=5, then="fail"),
    ):
        pass
    assert stopped.value.code == 3
    assert list((tmp_path / "ledger" / "waiting").glob("*.json")) == []


@pytest.mark.parametrize(
    ("env", "toml", "expected"),
    [
        ({}, "", "wait"),
        ({}, '[ledger]\non-timeout = "fail"\n', "fail"),
        ({}, '[ledger]\non-timeout = "wait"\n', "wait"),
        ({"REPO_TASKS_LEDGER_ON_TIMEOUT": "run"}, '[ledger]\non-timeout = "fail"\n', "run"),
        ({}, '[ledger]\non-timeout = "run"\n', "run"),
        ({"REPO_TASKS_LEDGER_ON_TIMEOUT": "fail"}, "", "fail"),
        ({"REPO_TASKS_LEDGER_ON_TIMEOUT": "nonsense"}, '[ledger]\non-timeout = "run"\n', "wait"),
    ],
    ids=["default", "repo-fail", "repo-wait", "environment-over-repo", "repo-run", "environment", "unknown-waits"],
)
def test_what_a_run_does_about_no_slot_is_the_environments_then_the_repos(tmp_path, env, toml, expected):
    (tmp_path / "repo-tasks.toml").write_text(toml, encoding="utf-8")
    assert on_timeout(env, tmp_path) == expected


def test_an_unknown_on_timeout_value_is_refused(tmp_path):
    (tmp_path / "repo-tasks.toml").write_text('[ledger]\non-timeout = "stop"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="on-timeout"):
        on_timeout({}, tmp_path)


def test_a_waiting_run_outlasts_the_timeout_and_a_broken_directory(make, clock, monkeypatch):
    holder, waiter = make(1), make(2)
    taken = holder.acquire("other", 8)
    assert taken is not None
    said: list[str] = []
    calls: list[float] = []
    real = waiter.acquire

    def acquire(label: str, want: int, *, first: bool = False) -> Grant | None:
        calls.append(clock())
        if len(calls) == 1:
            raise PermissionError("reap.lock")
        if len(calls) == 20:
            holder.release(taken)
        return real(label, want, first=first)

    monkeypatch.setattr(waiter, "acquire", acquire)
    with _hold(waiter, {}, clock, said, want=2, timeout=5, then="wait") as grant:
        assert grant is not None
    assert calls[-1] - calls[0] > 5
    assert any("(reap.lock), which no wait" in line for line in said)
    assert not any("; running" in line or "running anyway" in line for line in said)


def test_by_default_a_run_waits_past_the_timeout_and_says_why(make, clock, tmp_cwd):
    holder, earlier, waiter = make(1), make(2), make(3)
    taken = holder.acquire("other", 8)
    assert taken is not None
    earlier.enqueue("earlier")
    clock.sleep(1)
    said: list[str] = []

    def sleep(seconds: float) -> None:
        clock.sleep(seconds)
        if len(said) == 3:  # the explanation and two reports, 20 s apart
            holder.release(taken)
            (earlier.directory / "waiting" / "2.json").unlink(missing_ok=True)

    with hold("test.unit", ledger=waiter, want=4, timeout=5, sleep=sleep, out=said.append, environ={}) as grant:
        assert grant is not None
    assert said[0].startswith("[ledger] not starting without a slot")
    assert "REPO_TASKS_LEDGER_ON_TIMEOUT=run" in said[0]
    assert "(8 of 8 workers spent, 1 ahead in the queue) [test.unit]" in said[1]
    assert sum("not starting without" in line for line in said) == 1


def test_a_run_that_stops_does_not_run_where_the_directory_cannot_be_written(make, clock, tmp_path):
    (tmp_path / "ledger").write_text("a file where the directory should be", encoding="utf-8")
    said: list[str] = []
    with pytest.raises(SlotTimeoutError), _hold(make(1), {}, clock, said, want=2, timeout=5, then="fail"):
        pytest.fail("ran without a slot")
    directory = tmp_path / "ledger"
    assert any(line.startswith(f"[ledger] cannot write {directory} (") for line in said)


# -- asking again between commands ------------------------------------------------------------------


def test_a_holder_takes_what_has_freed_since_it_started(make):
    other, run = make(2), make(1)
    held = other.acquire("other", 6)
    assert held is not None
    grant = run.acquire("merge", 4)
    assert grant is not None
    assert grant.workers == 2
    assert run.top_up(4) == 2
    other.release(held)
    assert run.top_up(4) == 4
    assert run.claimed() == [4]


def test_whoever_waits_is_served_before_a_holder_asks_for_more(make, clock):
    run, waiter = make(1), make(2)
    assert run.acquire("merge", 2) is not None
    waiter.enqueue("test.unit")
    clock.sleep(1)
    assert run.top_up(4) == 2


def test_only_the_holding_process_asks_and_a_child_keeps_its_parents_grant(make):
    run = make(os.getpid())
    env = {"REPO_TASKS_LEDGER_HELD": str(os.getpid()), "REPO_TASKS_LEDGER_WORKERS": "2"}
    assert run.acquire("merge", 2) is not None
    assert ask_again(4, ledger=run, env=env) == 4
    assert env["REPO_TASKS_LEDGER_WORKERS"] == "4"
    child = {"REPO_TASKS_LEDGER_HELD": "1", "REPO_TASKS_LEDGER_WORKERS": "2"}
    assert ask_again(4, ledger=run, env=child) == 2
    assert ask_again(4, ledger=run, env={}) is None


# -- giving way to a run first in line ----------------------------------------------------------


@pytest.mark.parametrize(
    ("held", "wanted", "kept"),
    [(8, 3, 5), (8, 8, 1), (6, 4, 4), (1, 4, 1), (6, 2, 6)],
    ids=["what-it-lacks", "never-below-one", "counting-what-is-free", "one-is-kept", "enough-is-free"],
)
def test_a_holder_gives_a_waiting_first_run_what_it_lacks(make, held, wanted, kept):
    gate, merge = make(1), make(2)
    assert gate.acquire("gate", held) is not None
    merge.enqueue("merge", first=True, want=wanted)
    assert gate.top_up(held) == kept
    assert gate.claimed() == [kept]


def test_a_holder_gives_nothing_to_a_waiter_that_is_not_first(make):
    gate, other = make(1), make(2)
    assert gate.acquire("gate", 8) is not None
    other.enqueue("test.unit", want=4)
    assert gate.top_up(8) == 8


def test_a_first_holder_gives_way_to_nobody(make):
    merge, other = make(1), make(2)
    assert merge.acquire("merge", 8, first=True) is not None
    other.enqueue("another merge", first=True, want=4)
    assert merge.top_up(8) == 8


def test_two_holders_give_a_first_run_no_more_than_it_lacks(make):
    one, two, merge = make(1), make(2), make(3)
    assert one.acquire("a", 4) is not None
    assert two.acquire("b", 4) is not None
    merge.enqueue("merge", first=True, want=3)
    assert one.top_up(4) == 1
    assert two.top_up(4) == 4


def test_a_first_run_short_of_its_wish_is_given_way_to_and_nobody_else_takes_it(make):
    gate, merge, other = make(1), make(2), make(3)
    assert gate.acquire("gate", 6) is not None
    grant = merge.acquire("merge", 4, first=True)
    assert grant is not None
    assert grant.workers == 2
    assert gate.top_up(6) == 4
    assert other.acquire("test.unit", 4) is None
    assert gate.top_up(6) == 4
    assert merge.top_up(4) == 4


def test_a_process_of_a_first_run_takes_what_was_given_way_to_it(make):
    gate, merge, child = make(1), make(2), make(3)
    assert gate.acquire("gate", 6) is not None
    assert merge.acquire("merge", 4, first=True) is not None
    env = {"REPO_TASKS_LEDGER_HELD": "2", "REPO_TASKS_LEDGER_WORKERS": "2"}
    assert gate.top_up(6) == 4
    assert ask_again(None, ledger=child, env=env) == 4
    assert env["REPO_TASKS_LEDGER_WORKERS"] == "4"
    assert sorted(gate.claimed()) == [4, 4]


def test_a_process_of_an_ordinary_holder_leaves_its_slot_alone(make):
    gate, merge, child = make(1), make(2), make(3)
    assert gate.acquire("gate", 8) is not None
    merge.enqueue("merge", first=True, want=4)
    env = {"REPO_TASKS_LEDGER_HELD": "1", "REPO_TASKS_LEDGER_WORKERS": "8"}
    assert ask_again(4, ledger=child, env=env) == 8
    assert gate.claimed() == [8]


@pytest.mark.parametrize(
    ("value", "platform", "lowered"),
    [
        (None, "win32", False),
        (None, "linux", True),
        ("1", "win32", True),
        ("0", "linux", False),
        ("", "win32", False),
    ],
)
def test_priority_is_left_alone_on_windows_unless_asked(value: str | None, platform: str, lowered: bool):
    env = {} if value is None else {ledger.LOWER_PRIORITY_ENV: value}
    assert ledger.lowers_priority(env, platform) is lowered
