"""Tests for repo_tasks.javascript: Biome and `tsc --checkJs` over the roots a consumer declares.

A fake JavaScript project is a folder with a `node_modules/.bin`, so the tier never runs node: the
tasks are asserted on the commands they build, as every other module's are."""

import shutil
from pathlib import Path

import pytest
from invoke import Exit, MockContext

from repo_tasks import javascript, projects, quality


def _declare(tmp_cwd: Path, *roots: str) -> None:
    listed = ", ".join(f'"{root}"' for root in roots)
    (tmp_cwd / "repo-tasks.toml").write_text(f"[javascript]\nroots = [{listed}]\n", encoding="utf-8")


def _root(tmp_cwd: Path, name: str, *, installed: bool = True, tsconfigs: tuple[str, ...] = ()) -> Path:
    """A JavaScript root: a folder with its lockfile, and tools in `node_modules/` unless told otherwise."""
    root = tmp_cwd / name
    root.mkdir(parents=True)
    (root / "package-lock.json").write_text("{}", encoding="utf-8")
    if installed:
        (root / "node_modules" / ".bin").mkdir(parents=True)
    for config in tsconfigs:
        (root / config).write_text("{}", encoding="utf-8")
    return root


@pytest.fixture
def node(monkeypatch: pytest.MonkeyPatch) -> None:
    """node, npx and npm on PATH, whatever this machine has."""
    monkeypatch.setattr(shutil, "which", lambda tool: f"/usr/bin/{tool}")


def _commands(c: MockContext) -> list[str]:
    return [call.args[0] for call in c.run.call_args_list]


def test_roots_are_what_repo_tasks_toml_declares_and_empty_without_it(tmp_cwd):
    assert projects.javascript_roots() == []

    _declare(tmp_cwd, "config/app", "tools/site")

    assert projects.javascript_roots() == ["config/app", "tools/site"]


def test_a_repo_with_no_declared_root_is_checked_and_fixed_by_nothing(tmp_cwd, node, capsys):
    # A package.json lying around is not a declaration: finding one would hold a repo's gate hostage
    # to a vendored tree it does not own.
    (tmp_cwd / "package.json").write_text("{}", encoding="utf-8")
    c = MockContext(run=True)

    javascript.js_check.body(c)
    javascript.js_apply.body(c)

    c.run.assert_not_called()
    out = capsys.readouterr().out
    assert "[quality.js-check] no JavaScript root declared" in out
    assert "[quality.js-apply] no JavaScript root declared" in out


def test_no_declared_root_needs_no_node_at_all(tmp_cwd, monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda tool: None)

    javascript.js_check.body(MockContext(run=True))
    javascript.js_apply.body(MockContext(run=True))
    javascript.install.body(MockContext(run=True))


def test_check_runs_biome_then_each_tsconfig_with_the_plain_one_first(tmp_cwd, node):
    _declare(tmp_cwd, "app")
    _root(tmp_cwd, "app", tsconfigs=("tsconfig.strict.json", "tsconfig.json", "tsconfig.node.json"))
    c = MockContext(run=True)

    javascript.js_check.body(c)

    assert _commands(c) == [
        "npx --no-install biome check .",
        "npx --no-install tsc -p tsconfig.json",
        "npx --no-install tsc -p tsconfig.node.json",
        "npx --no-install tsc -p tsconfig.strict.json",
    ]
    assert all(call.kwargs == {"echo": True, "in_stream": False} for call in c.run.call_args_list)


def test_a_root_without_a_tsconfig_is_only_linted(tmp_cwd, node):
    _declare(tmp_cwd, "app")
    _root(tmp_cwd, "app")
    c = MockContext(run=True)

    javascript.js_check.body(c)

    assert _commands(c) == ["npx --no-install biome check ."]


def test_check_covers_every_declared_root_in_order(tmp_cwd, node):
    _declare(tmp_cwd, "second", "first")
    _root(tmp_cwd, "first")
    _root(tmp_cwd, "second", tsconfigs=("tsconfig.json",))
    c = MockContext(run=True)

    javascript.js_check.body(c)

    assert _commands(c) == [
        "npx --no-install biome check .",
        "npx --no-install tsc -p tsconfig.json",
        "npx --no-install biome check .",
    ]


def test_apply_only_formats_and_never_touches_types(tmp_cwd, node):
    _declare(tmp_cwd, "app")
    _root(tmp_cwd, "app", tsconfigs=("tsconfig.json",))
    c = MockContext(run=True)

    javascript.js_apply.body(c)

    assert _commands(c) == ["npx --no-install biome check --write ."]


@pytest.mark.parametrize("step", [javascript.js_check, javascript.js_apply])
def test_tools_not_installed_stops_with_the_command_that_installs_them(tmp_cwd, node, capsys, step):
    _declare(tmp_cwd, "app")
    _root(tmp_cwd, "app", installed=False)
    c = MockContext(run=True)

    with pytest.raises(Exit):
        step.body(c)

    c.run.assert_not_called()
    assert "inv javascript.install" in capsys.readouterr().out


@pytest.mark.parametrize("step", [javascript.js_check, javascript.js_apply])
def test_node_missing_is_reported_before_anything_runs(tmp_cwd, monkeypatch, capsys, step):
    monkeypatch.setattr(shutil, "which", lambda tool: None)
    _declare(tmp_cwd, "app")
    _root(tmp_cwd, "app")
    c = MockContext(run=True)

    with pytest.raises(Exit):
        step.body(c)

    c.run.assert_not_called()
    assert "node and npx are not on PATH" in capsys.readouterr().out


def test_a_declared_root_that_is_not_a_folder_is_an_error_naming_it(tmp_cwd, node):
    _declare(tmp_cwd, "no-such-folder")

    with pytest.raises(Exit, match="no-such-folder"):
        javascript.js_check.body(MockContext(run=True))


def test_install_runs_a_locked_ci_in_each_root(tmp_cwd, node):
    _declare(tmp_cwd, "one", "two")
    _root(tmp_cwd, "one", installed=False)
    _root(tmp_cwd, "two", installed=False)
    c = MockContext(run=True)

    javascript.install.body(c)

    # `ci`, not `install`: the lockfile decides, and a package.json it disagrees with is an error.
    assert _commands(c) == ["npm ci --ignore-scripts --no-audit --no-fund"] * 2


def test_install_without_a_lockfile_stops_and_says_how_to_make_one(tmp_cwd, node, capsys):
    _declare(tmp_cwd, "app")
    (tmp_cwd / "app").mkdir()
    c = MockContext(run=True)

    with pytest.raises(Exit):
        javascript.install.body(c)

    c.run.assert_not_called()
    assert "no package-lock.json" in capsys.readouterr().out


def test_the_gate_carries_both_steps(tmp_cwd):
    assert javascript.js_check in quality.check.pre
    assert javascript.js_check in quality.precommit.pre
    assert javascript.js_apply in quality.fix.pre
    # precommit is fix then every check, so it gets js_apply through fix and is not listed twice.
    assert javascript.js_apply not in quality.precommit.pre
