"""Tests for repo_tasks.typecheck, and for the two tasks that now branch on it: `quality.type_check`
runs the checker whose config the repo has, and `configs.check_include` reads that checker's list."""

from pathlib import Path

import pytest
from invoke import Exit, MockContext, Result

from repo_tasks import configs, quality, typecheck

_BASE = "# shipped\n"


def _adopted(root: Path, floor: str | None = None, extra: str = "") -> None:
    """A repo that has adopted pyrefly: the shipped base in `.repo-tasks/` and its own `pyrefly.toml`."""
    (root / typecheck.PYREFLY_BASE).parent.mkdir(exist_ok=True)
    (root / typecheck.PYREFLY_BASE).write_text(_BASE, encoding="utf-8")
    lines = [
        f'extends = "{typecheck.PYREFLY_BASE}"',
        'project-includes = ["src*", "tests*"]',
        'python-platform = "linux"',
    ]
    if floor is not None:
        lines.append(f'python-version = "{floor}"')
    (root / typecheck.PYREFLY_CONFIG).write_text("\n".join(lines) + "\n" + extra, encoding="utf-8")


def test_a_repo_without_a_pyrefly_toml_has_not_adopted(tmp_cwd):
    assert typecheck.uses_pyrefly() is False
    (tmp_cwd / "pyrefly.toml").write_text("", encoding="utf-8")
    assert typecheck.uses_pyrefly() is True


def test_the_seed_extends_the_base_and_takes_its_trees_and_floor_from_what_the_repo_declares(tmp_cwd, write_pyproject):
    write_pyproject(tmp_cwd, version=None, requires_python=">=3.13")
    (tmp_cwd / "repo-tasks.toml").write_text('[pyright]\nextra-include = ["template*"]\n', encoding="utf-8")
    text = typecheck.seed_text()
    assert 'extends = ".repo-tasks/pyrefly-base.toml"' in text
    assert 'project-includes = ["src*", "tests*", "tasks*", "template*"]' in text
    assert 'python-version = "3.13"' in text


def test_the_seed_omits_the_floor_when_the_repo_declares_none(tmp_cwd, write_pyproject):
    write_pyproject(tmp_cwd, version=None)
    assert "python-version" not in typecheck.seed_text().replace("# The floor", "").replace("`python-version`", "")


def test_the_seed_does_not_repeat_a_tree_the_shipped_list_already_has(tmp_cwd):
    (tmp_cwd / "repo-tasks.toml").write_text('[pyright]\nextra-include = ["src*", "docs*"]\n', encoding="utf-8")
    assert 'project-includes = ["src*", "tests*", "tasks*", "docs*"]' in typecheck.seed_text()


def test_the_seed_is_itself_a_sound_config(tmp_cwd, write_pyproject):
    write_pyproject(tmp_cwd, version=None, requires_python=">=3.12")
    (tmp_cwd / typecheck.PYREFLY_BASE).parent.mkdir()
    (tmp_cwd / typecheck.PYREFLY_BASE).write_text(_BASE, encoding="utf-8")
    (tmp_cwd / "pyrefly.toml").write_text(typecheck.seed_text(), encoding="utf-8")
    assert typecheck.config_problems() == []


def test_a_sound_config_has_no_problems(tmp_cwd, write_pyproject):
    write_pyproject(tmp_cwd, version=None, requires_python=">=3.13")
    _adopted(tmp_cwd, floor="3.13")
    assert typecheck.config_problems() == []


@pytest.mark.parametrize(
    ("floor", "expect"),
    [
        (None, "no `python-version`"),
        ("3.11", "python-version = '3.11'"),
    ],
)
def test_a_floor_that_disagrees_with_requires_python_is_reported(tmp_cwd, write_pyproject, floor, expect):
    write_pyproject(tmp_cwd, version=None, requires_python=">=3.13")
    _adopted(tmp_cwd, floor=floor)
    (problem,) = typecheck.config_problems()
    assert "requires-python says 3.13" in problem
    assert expect in problem


def test_a_repo_with_no_requires_python_is_not_held_to_a_floor(tmp_cwd, write_pyproject):
    write_pyproject(tmp_cwd, version=None)
    _adopted(tmp_cwd, floor=None)
    assert typecheck.config_problems() == []


def test_the_seed_checks_for_cis_platform_not_the_machines(tmp_cwd):
    assert 'python-platform = "linux"' in typecheck.seed_text()


def test_a_config_that_names_no_platform_is_reported(tmp_cwd):
    # Measured: a suppression needed for one platform is an unused-ignore error on the other.
    _adopted(tmp_cwd)
    path = tmp_cwd / "pyrefly.toml"
    path.write_text(path.read_text(encoding="utf-8").replace('python-platform = "linux"\n', ""), encoding="utf-8")
    (problem,) = typecheck.config_problems()
    assert "no `python-platform`" in problem


def test_a_missing_base_is_reported(tmp_cwd):
    _adopted(tmp_cwd)
    (tmp_cwd / typecheck.PYREFLY_BASE).unlink()
    assert any(".repo-tasks/pyrefly-base.toml is missing" in p for p in typecheck.config_problems())


def test_a_config_that_does_not_extend_the_base_is_reported(tmp_cwd):
    _adopted(tmp_cwd)
    (tmp_cwd / "pyrefly.toml").write_text('project-includes = ["src*"]\n', encoding="utf-8")
    assert any("does not say" in p for p in typecheck.config_problems())


def test_a_config_still_extending_the_old_root_level_base_is_reported_with_the_fix(tmp_cwd):
    _adopted(tmp_cwd)
    (tmp_cwd / "pyrefly.toml").write_text(
        'extends = "pyrefly-base.toml"\nproject-includes = ["src*"]\n', encoding="utf-8"
    )
    (problem,) = [p for p in typecheck.config_problems() if "does not say" in p]
    assert "inv configs.migrate" in problem


def test_a_dot_slash_extends_is_the_same_path(tmp_cwd):
    _adopted(tmp_cwd)
    (tmp_cwd / "pyrefly.toml").write_text(
        'extends = "./.repo-tasks/pyrefly-base.toml"\nproject-includes = ["src*"]\npython-platform = "linux"\n',
        encoding="utf-8",
    )
    assert typecheck.config_problems() == []


def test_a_config_without_project_includes_is_reported(tmp_cwd):
    _adopted(tmp_cwd)
    (tmp_cwd / "pyrefly.toml").write_text('extends = "pyrefly-base.toml"\n', encoding="utf-8")
    assert any("no `project-includes`" in p for p in typecheck.config_problems())


def test_a_sub_config_without_the_tests_tier_is_reported(tmp_cwd):
    # Measured in tests/unit/test_pyrefly_profile.py: a child's [[sub-config]] replaces the base's
    # list, so the tests tier goes and every untyped fixture becomes an error.
    _adopted(tmp_cwd, extra='\n[[sub-config]]\nmatches = "scripts/**"\n')
    (problem,) = typecheck.config_problems()
    assert "drops the tests tier" in problem


def test_a_sub_config_that_restates_the_tests_tier_is_sound(tmp_cwd):
    _adopted(tmp_cwd, extra='\n[[sub-config]]\nmatches = "tests/**"\n')
    assert typecheck.config_problems() == []


def test_an_unparseable_config_is_one_problem_not_a_traceback(tmp_cwd):
    (tmp_cwd / "pyrefly.toml").write_text("extends = = =\n", encoding="utf-8")
    (problem,) = typecheck.config_problems()
    assert "cannot be read" in problem


def test_adopt_writes_the_seed_and_names_what_to_do_next(c, tmp_cwd, write_pyproject, capsys):
    write_pyproject(tmp_cwd, version=None, requires_python=">=3.13")
    (tmp_cwd / ".repo-tasks").mkdir()
    (tmp_cwd / typecheck.PYREFLY_BASE).write_text(_BASE, encoding="utf-8")
    typecheck.adopt.body(c)
    assert (tmp_cwd / "pyrefly.toml").read_text(encoding="utf-8") == typecheck.seed_text(tmp_cwd)
    out = capsys.readouterr().out
    assert "pyrefly suppress" in out
    assert "Next steps:" in out


def test_adopt_writes_lf_line_endings_whatever_the_platform(c, tmp_cwd):
    (tmp_cwd / ".repo-tasks").mkdir()
    (tmp_cwd / typecheck.PYREFLY_BASE).write_text(_BASE, encoding="utf-8")
    typecheck.adopt.body(c)
    assert b"\r" not in (tmp_cwd / "pyrefly.toml").read_bytes()


def test_adopt_never_overwrites_a_config_the_repo_owns(c, tmp_cwd):
    (tmp_cwd / "pyrefly.toml").write_text("# mine\n", encoding="utf-8")
    typecheck.adopt.body(c)
    assert (tmp_cwd / "pyrefly.toml").read_text(encoding="utf-8") == "# mine\n"


def test_adopt_stops_when_the_base_has_not_been_pulled(c, tmp_cwd):
    with pytest.raises(Exit) as stopped:
        typecheck.adopt.body(c)
    assert "configs.pull" in str(stopped.value)
    assert not (tmp_cwd / "pyrefly.toml").exists()


def test_check_config_says_so_for_a_repo_still_on_basedpyright(c, tmp_cwd, capsys):
    typecheck.check_config.body(c)
    assert "still on basedpyright" in capsys.readouterr().out


def test_check_config_exits_nonzero_with_the_finding(c, tmp_cwd, write_pyproject, capsys):
    write_pyproject(tmp_cwd, version=None, requires_python=">=3.13")
    _adopted(tmp_cwd, floor="3.11")
    with pytest.raises(Exit) as stopped:
        typecheck.check_config.body(c)
    assert stopped.value.code == 1
    assert "requires-python says 3.13" in capsys.readouterr().out


def test_check_config_is_quiet_about_a_sound_config(c, tmp_cwd, write_pyproject, capsys):
    write_pyproject(tmp_cwd, version=None, requires_python=">=3.13")
    _adopted(tmp_cwd, floor="3.13")
    typecheck.check_config.body(c)
    assert "is sound" in capsys.readouterr().out


# --- quality.type_check chooses by config


def test_type_check_runs_pyrefly_where_the_repo_has_a_pyrefly_toml(c, tmp_cwd, write_pyproject):
    write_pyproject(tmp_cwd, version=None, requires_python=">=3.13")
    _adopted(tmp_cwd, floor="3.13")
    quality.type_check.body(c)
    c.run.assert_called_once_with("pyrefly check", echo=True)


def test_type_check_forwards_a_python_version_to_pyrefly_by_its_own_flag(c, tmp_cwd, write_pyproject):
    write_pyproject(tmp_cwd, version=None, requires_python=">=3.13")
    _adopted(tmp_cwd, floor="3.13")
    quality.type_check.body(c, python_version="3.14")
    c.run.assert_called_once_with("pyrefly check --python-version 3.14", echo=True)


def test_type_check_stops_before_running_on_a_floor_that_disagrees(c, tmp_cwd, write_pyproject, capsys):
    write_pyproject(tmp_cwd, version=None, requires_python=">=3.13")
    _adopted(tmp_cwd, floor="3.11")
    with pytest.raises(Exit):
        quality.type_check.body(c)
    c.run.assert_not_called()
    out = capsys.readouterr().out
    assert "requires-python says 3.13" in out
    assert "inv typecheck.check-config" in out


# --- configs.check_include reads the list in effect


def _tracked(*files: str) -> MockContext:
    return MockContext(run=Result(stdout="".join(f"{f}\n" for f in files), exited=0))


def test_check_include_reads_pyrefly_tomls_list_for_an_adopted_repo(tmp_cwd, capsys):
    _adopted(tmp_cwd)
    configs.check_include.body(_tracked("src/a.py", "tests/t.py"))
    assert "covered by ['src*', 'tests*']" in capsys.readouterr().out


def test_check_include_names_the_one_edit_for_an_adopted_repo_not_a_pull(tmp_cwd, capsys):
    _adopted(tmp_cwd)
    with pytest.raises(Exit):
        configs.check_include.body(_tracked("src/a.py", "scripts/x.py"))
    out = capsys.readouterr().out
    assert "scripts: 1 tracked .py file(s), never checked" in out
    assert 'add ["scripts*"] to project-includes in pyrefly.toml' in out
    assert "configs.pull" not in out


def test_check_include_honours_a_declared_waiver_for_an_adopted_repo(tmp_cwd, capsys):
    _adopted(tmp_cwd)
    (tmp_cwd / "repo-tasks.toml").write_text('[pyright]\nunchecked = ["plans*"]\n', encoding="utf-8")
    configs.check_include.body(_tracked("src/a.py", "plans/p/probe.py"))
    assert "plans: 1 tracked .py file(s), unchecked by declaration" in capsys.readouterr().out


def test_check_include_fails_on_a_pyrefly_toml_with_no_list_to_read(tmp_cwd):
    (tmp_cwd / "pyrefly.toml").write_text('extends = "pyrefly-base.toml"\n', encoding="utf-8")
    with pytest.raises(Exit):
        configs.check_include.body(_tracked("src/a.py"))


def test_pull_writes_lf_line_endings_whatever_the_platform(c, tmp_cwd):
    configs.pull.body(c, source=None)
    written = [
        *configs._CONFIG_FILES,
        "ruff.toml",
        "dprint.json",
        *(f".repo-tasks/{name}" for name in configs.base_files()),
    ]
    assert all(b"\r" not in (tmp_cwd / name).read_bytes() for name in written)


def test_pull_ships_the_base_but_never_the_repo_owned_config(c, tmp_cwd):
    configs.pull.body(c, source=None)
    assert (tmp_cwd / ".repo-tasks" / "pyrefly-base.toml").is_file()
    assert not (tmp_cwd / "pyrefly.toml").exists()
