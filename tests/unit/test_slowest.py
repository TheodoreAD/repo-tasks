"""Tests for repo_tasks_pytest.slowest: the slowest tests and files a run prints where a repo asks."""

import pytest

from repo_tasks_pytest import slowest


def _times(count: int, seconds: float = 0.1) -> dict[str, float]:
    return {f"tests/unit/test_{index % 3}.py::test_{index}": seconds for index in range(count)}


def test_a_small_run_prints_nothing():
    assert slowest.table(_times(49)) == []


def test_the_slowest_are_listed_and_the_slow_marked():
    seconds = {**_times(60), "tests/unit/test_slow.py::test_it": 12.0, "tests/integration/test_big.py::test_it": 30.0}
    lines = slowest.table(seconds, listed_heavy=("tests/integration/test_big.py",))
    assert "  >   12.0  tests/unit/test_slow.py::test_it" in lines
    assert "  >   12.0  tests/unit/test_slow.py" in lines
    # A heavy file is expected to be slow, and only a unit test is marked on its own.
    assert "      30.0  tests/integration/test_big.py" in lines
    assert "      30.0  tests/integration/test_big.py::test_it" in lines
    # Ten tests, and the five files there are.
    assert len(lines) == 2 + slowest.SHOWN + 5


@pytest.mark.parametrize(
    ("toml", "expected"),
    [
        (None, None),
        ("[test]\nheavy = []\n", None),
        ("[test]\nslowest = true\n", ()),
        ('[test]\nslowest = true\nheavy = ["tests/unit/test_a.py"]\n', ("tests/unit/test_a.py",)),
        ("[test\n", None),
    ],
    ids=["no-file", "not-asked", "asked", "with-heavy", "unreadable"],
)
def test_only_a_repo_that_asks_gets_the_table(tmp_path, toml, expected):
    if toml is not None:
        (tmp_path / "repo-tasks.toml").write_text(toml, encoding="utf-8")
    assert slowest.declared(tmp_path) == expected
