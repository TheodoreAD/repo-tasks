"""Tests for repo_tasks_pytest.heavy: longest files first where the heavy list records seconds."""

from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from repo_tasks import projects
from repo_tasks.refusal import Refusal
from repo_tasks_pytest import heavy

_TOML = """[test]
heavy = [
    "tests/unit/test_plain.py",
    {path = "tests/unit/test_long.py", seconds = 90, reason = "whole games"},
    {path = "tests/unit/test_s*.py", seconds = 20},
]
"""


def _repo(root: Path, toml: str) -> None:
    (root / "repo-tasks.toml").write_text(toml, encoding="utf-8")
    (root / "tests/unit").mkdir(parents=True)
    for name in ("test_a", "test_long", "test_plain", "test_slow"):
        (root / "tests/unit" / f"{name}.py").write_text("", encoding="utf-8")


def test_an_entry_is_a_string_or_a_table_and_both_readers_see_its_path(tmp_path):
    _repo(tmp_path, _TOML)
    paths = ["tests/unit/test_plain.py", "tests/unit/test_long.py", "tests/unit/test_s*.py"]
    assert projects.heavy_tests(tmp_path) == paths
    assert [path for path, _ in heavy.declared(tmp_path)] == paths


@pytest.mark.parametrize(
    "entry",
    ["{seconds = 1}", '{path = "a.py", seconds = "1"}', '{path = "a.py", why = "x"}', "3"],
    ids=["no-path", "seconds-text", "unknown-key", "number"],
)
def test_a_malformed_entry_is_refused(tmp_path, entry):
    (tmp_path / "repo-tasks.toml").write_text(f"[test]\nheavy = [{entry}]\n", encoding="utf-8")
    with pytest.raises(Refusal, match=r"\[test\] heavy"):
        projects.heavy_tests(tmp_path)


def test_recorded_files_are_collected_first_longest_first_and_the_rest_keep_their_order(tmp_path):
    _repo(tmp_path, _TOML)
    names = ("test_a", "test_plain", "test_slow", "test_long")
    items = [SimpleNamespace(path=tmp_path / "tests/unit" / f"{name}.py") for name in names]
    order = heavy.LongestFirst(heavy.seconds_by_file(tmp_path))
    order.pytest_collection_modifyitems(cast("list[pytest.Item]", items))
    assert [item.path.stem for item in items] == ["test_long", "test_slow", "test_a", "test_plain"]


def test_a_list_recording_no_seconds_leaves_pytests_order_alone(tmp_path):
    _repo(tmp_path, '[test]\nheavy = ["tests/unit/test_plain.py"]\n')
    assert heavy.seconds_by_file(tmp_path) == {}
