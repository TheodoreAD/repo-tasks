"""`--help` prints help and runs nothing, for every task this package ships, driven through a real
`invoke.Program`: the parser is what was wrong, so a test that called the task would prove nothing."""

import subprocess

import pytest
from invoke import Collection, Program, task
from invoke.runners import Local

from repo_tasks import ns, positionals

_TASKS = sorted(ns.task_names)
# A task may own `-h` (`test.coverage --html`); `--help` is every task's.
_OWN_H = {name for name in _TASKS if any("h" in argument.names for argument in ns[name].get_arguments())}
_HELP = [(name, "--help") for name in _TASKS] + [(name, "-h") for name in _TASKS if name not in _OWN_H]


@pytest.fixture(autouse=True)
def nothing_runs(monkeypatch: pytest.MonkeyPatch, tmp_cwd) -> None:
    """Any command a task starts fails the test, by either road, and the working directory is empty."""

    def refuse(*args, **kwargs):
        raise AssertionError(f"a command was run: {args}")

    monkeypatch.setattr(Local, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)


def _inv(namespace: Collection, *argv: str) -> int | str | None:
    """Run `inv <argv>` and hand back the code it exits with; None when it came to an end by itself."""
    try:
        Program(namespace=namespace, name="inv", binary="inv").run(["inv", *argv])
    except SystemExit as stopped:
        return stopped.code
    return None


@pytest.mark.parametrize(("name", "flag"), _HELP)
def test_help_prints_the_tasks_help_and_runs_nothing(name, flag, capsys):
    assert _inv(ns, name, flag) == 0
    out = capsys.readouterr().out
    assert out.startswith(f"Usage: inv [--core-opts] {name} ")
    assert "Docstring:" in out


def test_the_tasks_with_required_arguments_are_among_them():
    """The two that ran, and one with two required arguments, which failed differently."""
    required = {n for n in _TASKS if any(a.positional for a in ns[n].get_arguments())}
    assert {"gitflow.release-start", "gitflow.hotfix-start", "gitflow.support-start"} <= required


@pytest.fixture
def seen() -> list[tuple[str, str]]:
    return []


@pytest.fixture
def namespace(seen: list[tuple[str, str]]) -> Collection:
    @task
    def ship(c, part, where="here"):
        """Ship it."""
        seen.append((part, where))

    collection = Collection(ship)
    positionals.install(collection)
    return collection


@pytest.mark.parametrize("argv", [("minor",), ("--part", "minor"), ("--part=minor",), ("--where", "here", "minor")])
def test_a_value_still_arrives_however_it_is_given(namespace, seen, argv):
    assert _inv(namespace, "ship", *argv) is None
    assert seen == [("minor", "here")]


@pytest.mark.parametrize("argv", [("--help",), ("--where", "there", "--help"), ("minor", "--help"), ("--part", "-h")])
def test_help_is_help_wherever_it_stands(namespace, seen, argv, capsys):
    assert _inv(namespace, "ship", *argv) == 0
    assert "Ship it." in capsys.readouterr().out
    assert seen == []


def test_an_option_the_task_does_not_have_is_refused_and_not_taken_for_the_value(namespace, seen, capsys):
    assert _inv(namespace, "ship", "--dry-run") == 1
    assert "ship has no option --dry-run" in capsys.readouterr().err
    assert seen == []


def test_a_value_that_looks_like_an_option_can_be_given_by_name(namespace, seen):
    assert _inv(namespace, "ship", "--part=--dry-run") is None
    assert seen == [("--dry-run", "here")]


def test_a_missing_value_is_still_invokes_own_message(namespace, capsys):
    assert _inv(namespace, "ship") == 1
    assert "did not receive required positional arguments: 'part'" in capsys.readouterr().err
