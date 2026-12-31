"""The temperature's say in the ledger's number of workers, on a stepped clock and a made-up sensor."""

from collections.abc import Callable
from pathlib import Path

import pytest

from repo_tasks import ledger, warmth
from repo_tasks.ledger import Ledger, Machine
from repo_tasks.warmth import Settings, Warmth

_MACHINE = Machine(cores=20, memory=64 << 30)  # a budget of 16 workers


class _World:
    """The clock and the processor, both set by the test."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.directory.mkdir()
        (directory / "capacity").write_text("4", encoding="utf-8")
        self.now = 1_000_000.0
        self.temperature: float | None = 50.0

    def ledger(self, pid: int = 1, *, env: dict[str, str] | None = None) -> Ledger:
        return Ledger(
            self.directory,
            clock=lambda: self.now,
            alive=lambda _: True,
            machine=_MACHINE,
            env=env or {},
            pid=pid,
            warmth=Warmth(Settings("sensor"), read=lambda _: self.temperature),
        )

    def watch(self, seconds: int, at: float | None) -> int:
        """Look every 5 s, as a waiter would, and return the number at the end."""
        self.temperature = at
        looking = self.ledger()
        capacity = looking.capacity()
        for _ in range(seconds // 5):
            self.now += 5
            capacity = looking.capacity()
        return capacity


@pytest.fixture
def world(tmp_path: Path) -> _World:
    return _World(tmp_path / "ledger")


def test_it_starts_at_the_fixed_number_and_adds_one_for_each_cool_minute(world):
    assert world.ledger().capacity() == 4
    assert world.watch(55, 60) == 4
    assert world.watch(5, 60) == 5
    assert world.watch(600, 60) == 8


@pytest.mark.parametrize("temperature", [65.0, 67.9], ids=["at-the-adding-line", "under-taking-back"])
def test_a_warm_processor_neither_adds_nor_takes(world, temperature):
    assert world.watch(120, 50) == 6
    assert world.watch(120, temperature) == 6


def test_it_takes_back_one_at_a_time_and_stops_at_half_the_fixed_number(world):
    assert world.watch(240, 50) == 8
    world.now += 5
    world.temperature = 68.0
    assert world.ledger().capacity() == 7
    assert world.watch(10, 68) == 7
    assert world.watch(600, 68) == 2


def test_no_reading_is_the_fixed_number(world):
    assert world.watch(240, 50) == 8
    assert world.watch(5, None) == 4
    assert world.watch(5, 50) == 4


def test_what_was_seen_is_forgotten_after_a_minute_without_a_look(world):
    assert world.watch(240, 50) == 8
    world.now += 61
    assert world.ledger().capacity() == 4


def test_a_forced_capacity_is_not_moved(world):
    world.temperature = 90.0
    assert world.ledger(env={"REPO_TASKS_LEDGER_CAPACITY": "3"}).capacity() == 3


def test_at_the_line_an_idle_ledger_still_starts_a_run_on_one_worker_and_no_other(world):
    world.temperature = 70.0
    first, second = world.ledger(1), world.ledger(2)
    _ = first.enqueue("a")
    grant = first.acquire("a", 4)
    assert grant is not None
    assert grant.workers == 1
    _ = second.enqueue("b")
    (world.directory / "waiting" / "1.json").unlink()
    assert second.acquire("b", 4) is None
    assert "processor at 70 C, nothing new at its line" in ledger._waiting_for(second, "b", None)  # pyright: ignore[reportPrivateUsage]


def test_a_holder_gives_up_what_the_warmth_no_longer_allows(world):
    assert world.watch(240, 50) == 8
    holder = world.ledger(1)
    _ = holder.enqueue("a")
    grant = holder.acquire("a", 8)
    assert grant is not None
    assert grant.workers == 8
    (world.directory / "waiting" / "1.json").unlink()
    world.watch(35, 69)  # three steps of 15 s
    assert holder.top_up(8) == 5


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", None),
        ("[warmth]\nline-c = 70\n", None),
        ('[warmth]\ntemperature = "/t"\nurl = "http://x"\n', Settings("/t", "http://x")),
        ('[warmth]\ntemperature = "/t"\nline-c = 65\nmax-workers = 6\n', Settings("/t", None, 65.0, 6)),
    ],
    ids=["empty", "no-sensor", "defaults", "all"],
)
def test_the_settings_file(text, expected):
    assert warmth.parse_settings(text) == expected


@pytest.mark.parametrize(
    "text",
    ["[heat]\nline-c = 1\n", "[warmth]\nline = 70\n", "[warmth]\ntemperature = 1\n", "[warmth"],
    ids=["table", "key", "type", "syntax"],
)
def test_a_settings_file_that_cannot_be_obeyed_is_said_and_keeps_the_fixed_number(tmp_path, text):
    said: list[str] = []
    out: Callable[[str], object] = said.append
    path = tmp_path / ".config" / "repo-tasks" / "ledger.toml"
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    assert warmth.default_warmth({}, tmp_path, out) is None
    assert "keeping the fixed number" in said[0]


def test_without_a_settings_file_the_temperature_has_no_say(tmp_path):
    assert warmth.default_warmth({}, tmp_path) is None


def test_a_hwmon_file_is_read_in_millidegrees(tmp_path):
    sensor = tmp_path / "temp1_input"
    sensor.write_text("54000\n", encoding="utf-8")
    looked = Warmth(Settings(str(sensor))).look(tmp_path, 1000.0, 4, 16)
    assert looked.temperature == 54.0
