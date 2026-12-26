"""The lease's decisions, with no machine behind them: what may be granted, how many workers, heat,
and the settings file."""

import dataclasses
from collections.abc import Callable
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

import repo_tasks_lease as lease

SETTINGS = lease.Settings(reserve_mb=1000, max_workers=8)
FACTS = lease.Facts(total_mb=16000, available_mb=10000, cores=10)

sizes = st.integers(min_value=0, max_value=200_000)
helds = st.lists(
    st.builds(lease.Held, limit_mb=sizes, workers=st.integers(0, 32), used_mb=sizes, committed_mb=sizes), max_size=5
)
facts_st = st.builds(
    lease.Facts,
    total_mb=sizes,
    available_mb=sizes,
    cores=st.integers(1, 128),
    commit_available_mb=st.none() | sizes,
)
settings_st = st.builds(
    lease.Settings,
    reserve_mb=st.none() | sizes,
    max_workers=st.none() | st.integers(1, 64),
    max_memory_mb=st.none() | sizes,
)
requests_st = st.tuples(st.integers(1, 200_000), st.integers(1, 32), st.integers(0, 32)).map(
    lambda drawn: lease.Request(drawn[0], drawn[1], drawn[1] + drawn[2])
)


@pytest.mark.parametrize(
    ("facts", "held", "free"),
    [
        (FACTS, [], 9000),
        (FACTS, [lease.Held(4000, 2)], 5000),
        (FACTS, [lease.Held(4000, 2, used_mb=3000)], 8000),
        (FACTS, [lease.Held(4000, 2, used_mb=5000)], 9000),
        (lease.Facts(16000, 10000, 10, commit_available_mb=3000), [], 2000),
        (lease.Facts(16000, 10000, 10, commit_available_mb=9000), [lease.Held(4000, 2, 4000, 1000)], 5000),
    ],
    ids=["empty", "promised", "partly-used", "over-its-limit", "commit-is-smaller", "not-yet-committed"],
)
def test_grantable_counts_what_is_promised_and_not_used(facts: lease.Facts, held: list[lease.Held], free: int):
    assert lease.grantable_mb(facts, held, SETTINGS) == free


def test_a_ceiling_on_all_leases_together_counts_their_whole_limits():
    settings = lease.Settings(reserve_mb=1000, max_memory_mb=600)
    assert lease.grantable_mb(FACTS, [lease.Held(400, 1, used_mb=400)], settings) == 200


@given(facts=facts_st, held=helds, settings=settings_st)
def test_a_grant_never_reaches_into_the_reserve_or_another_promise(
    facts: lease.Facts, held: list[lease.Held], settings: lease.Settings
):
    free = lease.grantable_mb(facts, held, settings)
    reserve = settings.reserve(facts.total_mb)
    assert free >= 0
    assert free == 0 or free + reserve + sum(max(0, one.limit_mb - one.used_mb) for one in held) <= facts.available_mb


@given(facts=facts_st, held=helds, settings=settings_st, more=st.builds(lease.Held, sizes, st.integers(0, 8)))
def test_one_more_lease_never_leaves_more_to_grant(
    facts: lease.Facts, held: list[lease.Held], settings: lease.Settings, more: lease.Held
):
    assert lease.grantable_mb(facts, [*held, more], settings) <= lease.grantable_mb(facts, held, settings)


@given(
    request=requests_st,
    facts=facts_st,
    held=helds,
    settings=settings_st,
    others_wait=st.booleans(),
    heat=st.sampled_from(["cool", "warm", "hot"]),
)
def test_an_answer_stays_inside_the_request_and_the_machine(
    request: lease.Request,
    facts: lease.Facts,
    held: list[lease.Held],
    settings: lease.Settings,
    others_wait: bool,
    heat: str,
):
    answer = lease.decide(request, facts, held, settings, others_wait=others_wait, heat=heat)
    if answer.workers is None:
        assert answer.reason
        return
    assert request.memory_mb <= lease.grantable_mb(facts, held, settings)
    assert request.least_workers <= answer.workers <= request.most_workers
    if held:
        assert answer.workers + sum(one.workers for one in held) <= settings.workers(facts.cores)


@given(request=requests_st, facts=facts_st, settings=settings_st)
def test_what_can_never_fit_is_never_granted(request: lease.Request, facts: lease.Facts, settings: lease.Settings):
    if lease.never_fits(request, facts, settings) is None:
        return
    assert lease.decide(request, facts, [], settings, others_wait=False, heat="cool").workers is None or (
        facts.available_mb > facts.total_mb
    )


@pytest.mark.parametrize(
    ("request_", "expected"),
    [
        (lease.Request(15000), None),
        (lease.Request(15001), "15001 MB is more than this machine ever gives a lease (15000 MB)"),
        (lease.Request(1, 9, 9), "9 workers are more than this machine's 8"),
    ],
    ids=["all-but-the-reserve", "too-much-memory", "too-many-workers"],
)
def test_a_request_larger_than_the_machine_is_named(request_: lease.Request, expected: str | None):
    assert lease.never_fits(request_, FACTS, SETTINGS) == expected


@pytest.mark.parametrize(
    ("held_workers", "others_wait", "heat", "granted"),
    [
        (0, False, "cool", 6),
        (4, False, "cool", 4),
        (7, False, "cool", None),
        (0, True, "cool", 4),
        (0, False, "warm", 2),
        (0, False, "hot", None),
    ],
    ids=["alone", "what-is-left", "less-than-the-least", "half-while-others-wait", "warm-takes-its-least", "hot"],
)
def test_workers(held_workers: int, others_wait: bool, heat: str, granted: int | None):
    held = [lease.Held(100, held_workers)] if held_workers else []
    assert lease.workers_for(lease.Request(1, 2, 6), 8, held, others_wait=others_wait, heat=heat) == granted


@pytest.mark.parametrize(
    ("least", "held", "granted"),
    [(1, [], 1), (2, [], None), (1, [lease.Held(100, 1)], None)],
    ids=["one-worker-alone", "needs-two", "beside-another"],
)
def test_a_hot_machine_still_moves_the_queue_by_one_worker(least: int, held: list[lease.Held], granted: int | None):
    assert lease.workers_for(lease.Request(1, least, 6), 8, held, others_wait=False, heat="hot") == granted


@pytest.mark.parametrize(
    ("temperature", "watts", "add_below", "heat"),
    [
        (71.0, 10.0, 40.0, "hot"),
        (70.0, 10.0, 40.0, "cool"),
        (60.0, 40.0, 40.0, "warm"),
        (60.0, None, 40.0, "warm"),
        (None, 10.0, 40.0, "warm"),
        (60.0, 90.0, None, "cool"),
    ],
    ids=["over-the-line", "on-the-line", "watts-not-below", "watts-unread", "temperature-unread", "no-watt-figure"],
)
def test_heat(temperature: float | None, watts: float | None, add_below: float | None, heat: str):
    settings = lease.Settings(heat_line_c=70, heat_add_below_watts=add_below)
    assert lease.heat_of(temperature, watts, settings) == heat


def test_a_machine_without_a_heat_line_is_never_hot():
    assert lease.heat_of(99.0, 200.0, lease.Settings()) == "cool"


def test_the_defaults_are_an_eighth_with_a_floor_and_most_of_the_cores():
    assert lease.Settings().reserve(64000) == 8000
    assert lease.Settings().reserve(8000) == lease.RESERVE_FLOOR_MB
    assert lease.Settings().workers(10) == 8
    assert lease.Settings().workers(1) == 1


def test_a_missing_settings_file_means_the_defaults(tmp_path: Path):
    assert lease.read_settings(tmp_path / "lease.toml") == lease.Settings()


def test_settings_are_read_from_the_file(tmp_path: Path):
    path = tmp_path / "lease.toml"
    path.write_text(
        'reserve-mb = 5000\nmax-workers = 4\n[heat]\nline-c = 70\nadd-below-watts = 40.5\ntemperature = "/t"\n',
        encoding="utf-8",
    )
    assert lease.read_settings(path) == lease.Settings(
        reserve_mb=5000, max_workers=4, heat_line_c=70, heat_add_below_watts=40.5, temperature_sensor="/t"
    )


@pytest.mark.parametrize(
    "text",
    ["reserve = 5000", 'reserve-mb = "5000"', "reserve-mb = -1", "max-workers = true", "[heat]\nline = 70", "a ="],
    ids=["misspelled", "a-string", "negative", "a-bool", "unknown-in-a-table", "not-toml"],
)
def test_a_setting_that_cannot_be_obeyed_is_refused(text: str):
    with pytest.raises(lease.SettingsError):
        lease.parse_settings(text)


@pytest.mark.parametrize(("text", "expected"), [("4", (4, 4)), ("1-4", (1, 4))])
def test_a_count_or_a_range_of_workers(text: str, expected: tuple[int, int]):
    assert lease.parse_workers(text) == expected


@pytest.mark.parametrize("text", ["0", "4-1", "a", "1-", "-2"])
def test_a_count_of_workers_that_means_nothing_is_refused(text: str):
    with pytest.raises(ValueError, match=r"not a count|invalid literal"):
        lease.parse_workers(text)


class Machine:
    """A pretended machine for `acquire`: a clock that only `sleep` moves, and 16 GB of which 10 are
    free. `after` runs once, at the first sleep, for what another run does meanwhile."""

    def __init__(self, directory: Path) -> None:
        self.now = 1000.0
        self.slept = 0
        self.after: Callable[[], object] = lambda: None
        self.said: list[str] = []
        self.store = lease.Store(directory, clock=lambda: self.now)
        self.asking = lease.Asking(
            self.store,
            SETTINGS,
            facts=lambda: FACTS,
            sensors=lambda _: (None, None),
            usage=lambda _: (0, 0),
            sleep=self.sleep,
            say=self.said.append,
        )

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        self.slept += 1
        once, self.after = self.after, lambda: None
        once()

    def ask(self, ident: str, memory_mb: int, *, wait_minutes: float = 0, minutes: float = 10):
        return lease.acquire(
            self.asking, lease.Request(memory_mb), ident=ident, minutes=minutes, wait_minutes=wait_minutes
        )

    def leases(self) -> list[object]:
        with self.store.mutex():
            return [one["id"] for one in self.store.leases()]

    def waiting(self) -> int:
        with self.store.mutex():
            return len(self.store.queue())


@pytest.fixture
def machine(tmp_path: Path) -> Machine:
    return Machine(tmp_path / "leases")


def test_the_last_memory_is_granted_once(machine: Machine):
    first = machine.ask("a", 8000)
    with pytest.raises(lease.NotRunError, match="8000 MB asked, 1000 MB free, 1 lease"):
        machine.ask("b", 8000)
    assert machine.leases() == ["a"]
    assert machine.waiting() == 0
    first.close()


def test_who_waits_gets_the_lease_when_the_other_lets_go(machine: Machine):
    first = machine.ask("a", 8000)
    machine.after = first.close
    second = machine.ask("b", 8000, wait_minutes=1)
    assert machine.leases() == ["b"]
    assert machine.said == ["[lease] waiting: 8000 MB asked, 1000 MB free, 1 lease(s) out"]
    second.close()


def test_a_wait_past_its_limit_ends(machine: Machine):
    first = machine.ask("a", 8000)
    with pytest.raises(lease.NotRunError, match="waited 60 s"):
        machine.ask("b", 8000, wait_minutes=1)
    first.close()


def test_a_request_larger_than_the_machine_is_refused_without_waiting(machine: Machine):
    with pytest.raises(lease.NotRunError, match="more than this machine ever gives"):
        machine.ask("a", 20000, wait_minutes=60)
    assert machine.slept == 0


def test_a_holder_that_is_gone_holds_nothing(machine: Machine):
    """Closing the file without removing it is what a killed process leaves: the file, unlocked."""
    first = machine.ask("a", 8000)
    first._handle.close()  # pyright: ignore[reportPrivateUsage]
    assert first.path.exists()
    machine.ask("b", 8000).close()
    assert not first.path.exists()


def test_a_lease_past_its_end_is_not_counted(machine: Machine):
    hung = machine.ask("a", 8000, minutes=1)
    machine.now += 60 + lease._GRACE + 1  # pyright: ignore[reportPrivateUsage]
    machine.ask("b", 8000).close()
    hung.close()


def test_a_later_request_does_not_overtake_one_that_waits(machine: Machine):
    with machine.store.mutex():
        ahead = machine.store.join("first", machine.now + 600)
    with pytest.raises(lease.NotRunError, match="1 ahead in line"):
        machine.ask("small", 1)
    ahead.close()
    machine.ask("small", 1).close()


def test_a_run_that_is_told_to_stop_waits_no_longer(machine: Machine):
    first = machine.ask("a", 8000)
    asking = dataclasses.replace(machine.asking, stopped=lambda: "the client is gone")
    with pytest.raises(lease.NotRunError, match="the client is gone"):
        lease.acquire(asking, lease.Request(8000), ident="b", minutes=1, wait_minutes=60)
    first.close()


def test_watts_are_the_mean_of_the_last_half_minute():
    watts = lease.Watts()
    assert watts.mean(0, None) is None
    assert watts.mean(1, 10.0) == 10.0
    assert watts.mean(2, 30.0) == 20.0
    assert watts.mean(31.5, None) == 30.0
    assert watts.mean(100, None) is None


@pytest.mark.parametrize(
    ("directory", "variable", "default"),
    [(lease.config_dir, "XDG_CONFIG_HOME", ".config"), (lease.state_dir, "XDG_STATE_HOME", ".local/state")],
    ids=["config", "state"],
)
def test_the_directories_follow_xdg_on_every_system(directory, variable: str, default: str, tmp_path: Path):
    assert directory({}, tmp_path) == tmp_path / default / "repo-tasks"
    assert directory({variable: str(tmp_path / "x")}, tmp_path) == tmp_path / "x" / "repo-tasks"


@pytest.mark.parametrize(
    ("ended", "stopped", "expected"),
    [
        (lease.Ended(0, False, 1), None, ("passed", 0)),
        (lease.Ended(2, False, 1), None, ("failed", 2)),
        (lease.Ended(75, False, 1), None, ("failed", 1)),
        (lease.Ended(76, False, 1), None, ("failed", 1)),
        (lease.Ended(-9, False, 1), None, ("failed", 137)),
        (lease.Ended(0, True, 1), None, ("limit", lease.LIMIT_EXIT)),
        (lease.Ended(None, False, 1), None, ("limit", lease.LIMIT_EXIT)),
        (lease.Ended(0, False, 1), ("time", "late"), ("time", lease.LIMIT_EXIT)),
    ],
    ids=["passed", "red", "own-75", "own-76", "by-signal", "limit", "never-finished", "stopped"],
)
def test_only_a_command_that_came_to_its_own_end_passes_its_code_on(
    ended: lease.Ended, stopped: tuple[str, str] | None, expected: tuple[str, int]
):
    assert lease.outcome(ended, stopped)[:2] == expected


@given(code=st.integers(-64, 2**32), limit_hit=st.booleans(), stopped=st.booleans())
def test_a_run_that_was_ended_is_never_green(code: int, limit_hit: bool, stopped: bool):
    exit_code = lease.outcome(lease.Ended(code, limit_hit, None), ("time", "") if stopped else None)[1]
    assert (exit_code == 0) == (code == 0 and not limit_hit and not stopped)
    assert exit_code != lease.NOT_RUN_EXIT
    assert (exit_code == lease.LIMIT_EXIT) == (limit_hit or stopped)


def test_the_newest_lease_is_the_one_to_end():
    leases: list[dict[str, object]] = [{"id": "b", "since": 2.0}, {"id": "a", "since": 1.0}]
    assert lease.newest(leases, "b")
    assert not lease.newest(leases, "a")
    assert not lease.newest([], "a")


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, (2, 8)),
        ({"REPO_TASKS_LEDGER_WORKERS": "3"}, (2, 8)),
        ({"REPO_TASKS_LEDGER_HELD": "1", "REPO_TASKS_LEDGER_WORKERS": "3"}, (2, 3)),
        ({"REPO_TASKS_LEDGER_HELD": "1", "REPO_TASKS_LEDGER_WORKERS": "1"}, (1, 1)),
    ],
    ids=["no-ledger", "no-slot", "capped", "fewer-than-the-least"],
)
def test_inside_a_ledger_slot_a_lease_asks_for_no_more_than_the_slot(env: dict[str, str], expected: tuple[int, int]):
    request = lease.under_the_ledger(lease.Request(100, 2, 8), env)
    assert (request.least_workers, request.most_workers) == expected


def test_the_command_takes_no_ledger_slot_and_knows_its_workers():
    env = lease.command_env({"PATH": "p"}, "x", 500, 3)
    assert env["PATH"] == "p"
    assert env["REPO_TASKS_LEDGER_HELD"]
    assert env["REPO_TASKS_LEDGER_WORKERS"] == env["PYTEST_XDIST_AUTO_NUM_WORKERS"] == "3"
    assert env["REPO_TASKS_LEASE_MEMORY_MB"] == "500"


def test_an_order_is_read_up_to_the_two_dashes_and_the_rest_is_the_command():
    order = lease.parse_order(["run", "--memory", "5", "--minutes", "1", "--", "inv", "--help", "--", "x"])
    assert order.command == ["inv", "--help", "--", "x"]
    assert order.request == lease.Request(5, 1, 1)
    assert (order.wait_minutes, order.client_alive) == (30.0, None)


def test_a_client_is_lost_when_it_is_silent_too_long_or_gone():
    now = [0.0]
    stop = lease.Stop(45, clock=lambda: now[0])
    now[0] = 45
    assert stop() == ""
    now[0] = 46
    assert stop() == "the client is gone"
    stop.heard()
    assert stop() == ""
    stop.gone()
    assert stop() == "the client is gone"


def test_without_a_client_to_hear_from_only_a_signal_stops_a_run():
    stop = lease.Stop()
    stop.gone()
    assert stop() == ""
    stop.signalled(15)
    assert stop() == "stopped by signal 15"
