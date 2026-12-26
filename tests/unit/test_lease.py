"""The lease's decisions, with no machine behind them: what may be granted, how many workers, heat,
and the settings file."""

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


@pytest.mark.parametrize(
    ("directory", "variable", "default"),
    [(lease.config_dir, "XDG_CONFIG_HOME", ".config"), (lease.state_dir, "XDG_STATE_HOME", ".local/state")],
    ids=["config", "state"],
)
def test_the_directories_follow_xdg_on_every_system(directory, variable: str, default: str, tmp_path: Path):
    assert directory({}, tmp_path) == tmp_path / default / "repo-tasks"
    assert directory({variable: str(tmp_path / "x")}, tmp_path) == tmp_path / "x" / "repo-tasks"
