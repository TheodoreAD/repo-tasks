"""Tests for repo_tasks_pytest.plugin: the slot a directly started pytest takes. The configuration
object is a stand-in; `tests/integration/test_ledger_integration.py` runs a real one."""

from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar, cast

import pytest

from repo_tasks import ledger
from repo_tasks_pytest import plugin


class _Config:
    def __init__(self, workers: int | None = None, *, collect_only: bool = False) -> None:
        self.option = SimpleNamespace(numprocesses=workers, tx=["popen"] * (workers or 0))
        self._collect_only = collect_only

    rootpath = Path()
    pluginmanager = SimpleNamespace(register=lambda plugin, name: None)

    def getoption(self, name: str) -> bool:
        return self._collect_only


class _Worker(_Config):
    workerinput: ClassVar[dict[str, str]] = {}


@pytest.fixture
def directory(monkeypatch, tmp_path):
    monkeypatch.setenv("REPO_TASKS_LEDGER", "1")
    monkeypatch.setenv("REPO_TASKS_LEDGER_DIR", str(tmp_path / "ledger"))
    monkeypatch.setenv("REPO_TASKS_LEDGER_CAPACITY", "4")
    monkeypatch.setattr(ledger, "lower_priority", lambda: None)
    yield tmp_path / "ledger"
    plugin.pytest_unconfigure()


def _configure(config: _Config) -> None:
    plugin.pytest_configure(cast(pytest.Config, config))


def _slots(directory) -> list[str]:
    return sorted(path.name for path in directory.glob("slot-*.json"))


def test_it_does_nothing_on_a_machine_that_has_not_asked(monkeypatch, tmp_path):
    monkeypatch.setenv("REPO_TASKS_LEDGER_DIR", str(tmp_path / "ledger"))
    config = _Config(8)
    _configure(config)
    assert config.option.numprocesses == 8
    assert not (tmp_path / "ledger").exists()


def test_it_holds_a_slot_until_pytest_ends_and_cuts_the_workers_to_the_grant(directory, capsys):
    config = _Config(8)
    _configure(config)
    assert (config.option.numprocesses, config.option.tx) == (2, ["popen", "popen"])
    assert "2 of the 8 workers" in capsys.readouterr().out
    assert _slots(directory) == ["slot-0.json"]
    plugin.pytest_unconfigure()
    assert _slots(directory) == []


def test_fewer_workers_than_the_grant_are_left_as_asked(directory):
    config = _Config(1)
    _configure(config)
    assert config.option.numprocesses == 1


def test_a_serial_run_takes_one_workers_worth(directory):
    config = _Config()
    _configure(config)
    assert ledger.default_ledger().claimed() == [1]
    assert config.option.numprocesses is None


def test_a_collection_only_run_takes_nothing(directory):
    _configure(_Config(8, collect_only=True))
    assert _slots(directory) == []


def test_an_xdist_worker_takes_nothing(directory):
    _configure(_Worker(8))
    assert _slots(directory) == []


def test_under_a_holder_it_takes_nothing_and_starts_no_more_than_the_holder_has(directory, monkeypatch):
    monkeypatch.setenv("REPO_TASKS_LEDGER_HELD", "1")
    monkeypatch.setenv("REPO_TASKS_LEDGER_WORKERS", "3")
    config = _Config(8)
    _configure(config)
    assert config.option.numprocesses == 3
    assert _slots(directory) == []


def test_a_run_that_stops_on_a_timeout_ends_pytest_with_the_ledgers_exit_code(directory, monkeypatch):
    other = ledger.default_ledger()
    assert other.acquire("other", 4) is not None
    monkeypatch.setenv("REPO_TASKS_LEDGER_ON_TIMEOUT", "fail")
    monkeypatch.setenv("REPO_TASKS_LEDGER_TIMEOUT", "1")
    with pytest.raises(pytest.exit.Exception) as stopped:
        _configure(_Config(8))
    assert stopped.value.returncode == 3
