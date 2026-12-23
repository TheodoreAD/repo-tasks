"""The scripts beside the shared workflows: what a repository declares, and what the jobs are told."""

import importlib.util
import json
from pathlib import Path

import pytest

_ACTIONS = Path(__file__).parent.parent.parent / ".github" / "actions"


def _load():
    spec = importlib.util.spec_from_file_location("shared_ci_plan", _ACTIONS / "plan" / "plan.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


plan = _load()


def test_a_repository_that_declares_nothing_gets_the_gate_and_its_integration_tier():
    assert plan.outputs(plan.read("")).splitlines() == [
        "history=false",
        "integration=true",
        "unit=[]",
        "before<<END_OF_COMMANDS",
        "END_OF_COMMANDS",
        "after<<END_OF_COMMANDS",
        "END_OF_COMMANDS",
    ]


def test_pythons_and_windows_become_the_legs_of_a_matrix():
    said = plan.outputs(plan.read('[ci]\npython = ["3.11", "3.14"]\nwindows = true\n'))
    unit = next(line for line in said.splitlines() if line.startswith("unit="))
    assert json.loads(unit.removeprefix("unit=")) == [
        {"system": "ubuntu-latest", "python": "3.11"},
        {"system": "ubuntu-latest", "python": "3.14"},
        {"system": "windows-latest", "python": ""},
    ]


def test_commands_keep_their_order_one_on_each_line():
    said = plan.outputs(plan.read('[ci]\nbefore = ["inv a", "inv b --x \\"$BRANCH\\""]\n'))
    assert 'before<<END_OF_COMMANDS\ninv a\ninv b --x "$BRANCH"\nEND_OF_COMMANDS\n' in said


@pytest.mark.parametrize(
    ("table", "named"),
    [
        ("pyhton = []", "no key pyhton"),
        ('windows = "yes"', "windows is true or false"),
        ('before = "inv a"', "before is a list of strings"),
        ("python = [3.11]", "python is a list of strings"),
        ('after = ["a\\nEND_OF_COMMANDS"]', "after is a list of strings"),
    ],
)
def test_what_it_cannot_carry_out_fails_and_is_named(tmp_path, capsys, table, named):
    path = tmp_path / "repo-tasks.toml"
    path.write_text(f"[ci]\n{table}\n", encoding="utf-8")
    assert plan.main(path) == 1
    said = capsys.readouterr()
    assert named in said.err
    assert said.out == ""


def test_the_shared_workflows_use_this_repository_and_not_the_callers_checkout():
    """`./` in a called workflow is whatever the caller has checked out."""
    workflows = _ACTIONS.parent / "workflows"
    for path in workflows.glob("*-reusable.yml"):
        assert "uses: ./" not in path.read_text(encoding="utf-8"), path.name
