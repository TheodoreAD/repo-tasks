"""Tests for repo_tasks.doctor and `projects.mode`: what each finding says in each direction, so a
check that cannot fail is caught here and not by a user trusting a green line."""

import json
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
from invoke import Context, Exit, MockContext, Result
from invoke.config import Config

from repo_tasks import doctor, projects
from repo_tasks.configs import Drift
from repo_tasks.layering import Inactive
from repo_tasks.layering_probes import Probe
from repo_tasks.ledger import Ledger, Machine
from repo_tasks.runner import FailureNoteLocal, ReportingLocal

_CLEAN = Drift(config_files=[], missing_deps=[], unconstrained_deps=[], skipped_self=None)


@pytest.fixture(autouse=True)
def clean_drift(monkeypatch: pytest.MonkeyPatch) -> None:
    """Drift reads the tree's configs and its dev group, and the layering probes run each tool;
    what is being tested here is how they are reported, so both are fixed answers unless a test says
    otherwise."""
    monkeypatch.setattr(doctor, "drift_summary", lambda: _CLEAN)
    monkeypatch.setattr(doctor, "layering_probes", lambda c, which: [])


def _context(runner_class: type | None = FailureNoteLocal, *, lock_ok: bool = True) -> MockContext:
    c = MockContext(run={"uv lock --check": Result(exited=0 if lock_ok else 1)})
    if runner_class is not None:
        c.config = Config(overrides={"runners": {"local": runner_class}})
    return c


def _run(c: Context, capsys: pytest.CaptureFixture[str]) -> tuple[str, int]:
    """The doctor's output and its exit code."""
    code = 0
    try:
        doctor.doctor.body(c)
    except Exit as stopped:
        code = stopped.code or 0
    return capsys.readouterr().out, code


def _repo(tmp_cwd: Path, write_pyproject: Callable[..., Path], *, venv: bool = True) -> None:
    write_pyproject(tmp_cwd, name="consumer")
    if venv:
        (tmp_cwd / ".venv").mkdir()
        (tmp_cwd / ".venv" / "pyvenv.cfg").write_text("version_info = 3.12.1\n", encoding="utf-8")


def test_a_repo_with_a_pyproject_is_in_repo_mode_and_one_without_is_global(tmp_cwd, write_pyproject):
    assert projects.mode() == "global"

    write_pyproject(tmp_cwd)

    assert projects.mode() == "repo"


def test_the_mode_is_derived_from_the_project_and_not_from_a_setting(tmp_cwd, write_pyproject):
    # A `[mode]` in repo-tasks.toml is ignored: the file either exists or it does not.
    (tmp_cwd / "repo-tasks.toml").write_text('[mode]\nname = "global"\n', encoding="utf-8")
    write_pyproject(tmp_cwd)

    assert projects.mode() == "repo"


def test_a_repo_without_python_is_global_and_asked_for_nothing_a_venv_would_hold(tmp_cwd, capsys):
    out, code = _run(_context(), capsys)

    assert code == 0
    assert "mode: global" in out
    assert "uv.lock" not in out
    assert ".venv" not in out.replace("no venv", "")


def test_a_python_repo_with_no_venv_fails_and_names_the_command(tmp_cwd, write_pyproject, capsys):
    _repo(tmp_cwd, write_pyproject, venv=False)

    out, code = _run(_context(), capsys)

    assert code == 1
    assert "FAIL no .venv" in out
    assert "inv venv.sync" in out


def test_a_python_repo_with_a_venv_and_a_matching_lock_is_fine(tmp_cwd, write_pyproject, capsys):
    _repo(tmp_cwd, write_pyproject)
    (tmp_cwd / "uv.lock").write_text("", encoding="utf-8")

    out, code = _run(_context(), capsys)

    assert code == 0
    assert "mode: repo" in out
    assert "uv.lock matches pyproject.toml" in out
    assert "shipped configs and the dev group are current" in out


def test_a_stale_lock_fails_and_names_the_fix(tmp_cwd, write_pyproject, capsys):
    _repo(tmp_cwd, write_pyproject)
    (tmp_cwd / "uv.lock").write_text("", encoding="utf-8")

    out, code = _run(_context(lock_ok=False), capsys)

    assert code == 1
    assert "FAIL uv.lock does not match pyproject.toml" in out
    assert "inv deps.lock" in out


def test_drift_is_a_warning_with_its_fix_and_does_not_fail_the_run(tmp_cwd, write_pyproject, monkeypatch, capsys):
    _repo(tmp_cwd, write_pyproject)
    behind = Drift(config_files=["ruff.toml"], missing_deps=["zizmor"], unconstrained_deps=[], skipped_self=None)
    monkeypatch.setattr(doctor, "drift_summary", lambda: behind)

    out, code = _run(_context(), capsys)

    assert code == 0
    assert "warn shipped configs behind: ruff.toml" in out
    assert "warn dev group lacks: zizmor" in out
    assert "inv configs.pull" in out


def test_a_file_that_does_not_extend_its_base_is_a_warning_naming_the_migration(
    tmp_cwd, write_pyproject, monkeypatch, capsys
):
    _repo(tmp_cwd, write_pyproject)
    inactive = Drift([], [], [], None, [Inactive("ruff", "ruff.toml", ".repo-tasks/ruff-base.toml")])
    monkeypatch.setattr(doctor, "drift_summary", lambda: inactive)

    out, code = _run(_context(), capsys)

    assert code == 0
    assert "warn layering inactive for ruff: ruff.toml does not extend .repo-tasks/ruff-base.toml" in out
    assert "inv configs.migrate" in out


def test_each_layered_tool_gets_its_own_line_and_a_failed_load_fails_the_run(
    tmp_cwd, write_pyproject, monkeypatch, capsys
):
    _repo(tmp_cwd, write_pyproject)
    probes = [
        Probe("ok", "ruff loads .repo-tasks/ruff-base.toml (resolved: line-length = 120)"),
        Probe(
            "fail",
            "pyrefly reads pyrefly.toml but not what .repo-tasks/pyrefly-base.toml sets: the tests tier",
            "inv configs.pull",
        ),
    ]
    monkeypatch.setattr(doctor, "layering_probes", lambda c, which: probes)

    out, code = _run(_context(), capsys)

    assert code == 1
    assert "ok   ruff loads .repo-tasks/ruff-base.toml" in out
    assert "FAIL pyrefly reads pyrefly.toml but not what" in out
    assert "inv configs.pull" in out


def test_a_gitignore_that_hides_the_dot_directory_is_a_warning_with_the_line_to_add(tmp_cwd, write_pyproject, capsys):
    _repo(tmp_cwd, write_pyproject)
    (tmp_cwd / ".repo-tasks").mkdir()
    c = MockContext(
        run={
            "uv lock --check": Result(exited=0),
            "git check-ignore -q -- .repo-tasks/ruff-base.toml": Result(exited=0),
        }
    )
    c.config = Config(overrides={"runners": {"local": FailureNoteLocal}})

    out, code = _run(c, capsys)

    assert code == 0
    assert "warn .gitignore hides new files in .repo-tasks/" in out
    assert "!/.repo-tasks/" in out


def test_doctor_does_not_ask_git_about_a_dot_directory_that_is_not_there(tmp_cwd, write_pyproject, capsys):
    """The context answers nothing but `uv lock --check`: an unexpected command raises."""
    _repo(tmp_cwd, write_pyproject)

    _out, code = _run(_context(), capsys)

    assert code == 0


def test_python_on_a_different_version_than_declared_is_a_warning(tmp_cwd, write_pyproject, capsys):
    write_pyproject(tmp_cwd, requires_python=">=3.11")
    (tmp_cwd / ".venv").mkdir()
    (tmp_cwd / ".venv" / "pyvenv.cfg").write_text("version_info = 3.14.0\n", encoding="utf-8")

    out, _code = _run(_context(), capsys)

    assert ".venv is on Python 3.14, but requires-python declares 3.11" in out
    assert "inv venv.recreate" in out


def test_a_run_from_another_copy_of_repo_tasks_is_called_out_in_repo_mode(tmp_cwd, write_pyproject, capsys):
    # The venv here is the tmp one, and the running copy is this repo's own source tree.
    _repo(tmp_cwd, write_pyproject)

    out, _code = _run(_context(), capsys)

    assert "warn this run is not the project's own repo-tasks" in out


@pytest.mark.parametrize(
    ("runner_class", "expected"),
    [
        (ReportingLocal, "report mode (REPO_TASKS_RUN_REPORT is set)"),
        (FailureNoteLocal, "plus a last line naming a command that failed"),
    ],
)
def test_the_output_line_says_which_runner_the_namespace_installed(tmp_cwd, capsys, runner_class, expected):
    out, _code = _run(_context(runner_class), capsys)

    assert expected in out
    assert "warn output" not in out


def test_a_namespace_that_never_called_configure_is_a_warning_naming_the_call(tmp_cwd, capsys):
    out, code = _run(Context(), capsys)  # invoke's own `Local`

    assert code == 0
    assert "warn output: stock invoke; this namespace never called `runner.configure`" in out
    assert "runner.configure(namespace)" in out


def test_the_variable_set_where_nothing_reads_it_is_said_so(tmp_cwd, monkeypatch, capsys):
    monkeypatch.setenv("REPO_TASKS_RUN_REPORT", "1")

    out, _code = _run(Context(), capsys)

    assert "REPO_TASKS_RUN_REPORT is set, which does nothing here" in out


def test_a_declared_javascript_root_with_no_tools_fails_and_names_the_install(tmp_cwd, monkeypatch, capsys):
    monkeypatch.setattr(shutil, "which", lambda tool: f"/usr/bin/{tool}")
    (tmp_cwd / "repo-tasks.toml").write_text('[javascript]\nroots = ["app"]\n', encoding="utf-8")
    (tmp_cwd / "app").mkdir()

    out, code = _run(_context(), capsys)

    assert code == 1
    assert "FAIL JavaScript root app: tools not installed" in out
    assert "inv javascript.install" in out


def _lock(root, *, manifest_dependencies, locked_dependencies):
    """A root's package.json and lockfile, as `npm install --package-lock-only` would leave them."""
    root.mkdir(parents=True, exist_ok=True)
    manifest = {"name": "app", "devDependencies": manifest_dependencies}
    lock = {"lockfileVersion": 3, "packages": {"": {"name": "app", "devDependencies": locked_dependencies}}}
    (root / "package.json").write_text(json.dumps(manifest), encoding="utf-8")
    (root / "package-lock.json").write_text(json.dumps(lock), encoding="utf-8")


def test_a_javascript_root_with_its_tools_is_fine(tmp_cwd, monkeypatch, capsys):
    monkeypatch.setattr(shutil, "which", lambda tool: f"/usr/bin/{tool}")
    (tmp_cwd / "repo-tasks.toml").write_text('[javascript]\nroots = ["app"]\n', encoding="utf-8")
    (tmp_cwd / "app" / "node_modules" / ".bin").mkdir(parents=True)
    _lock(tmp_cwd / "app", manifest_dependencies={"biome": "2.6.11"}, locked_dependencies={"biome": "2.6.11"})

    out, code = _run(_context(), capsys)

    assert code == 0
    assert "JavaScript root app: tools installed" in out
    assert "JavaScript root app: package.json and package-lock.json agree" in out


def test_a_javascript_root_whose_lock_has_drifted_fails_and_names_the_fix(tmp_cwd, monkeypatch, capsys):
    monkeypatch.setattr(shutil, "which", lambda tool: f"/usr/bin/{tool}")
    (tmp_cwd / "repo-tasks.toml").write_text('[javascript]\nroots = ["app"]\n', encoding="utf-8")
    (tmp_cwd / "app" / "node_modules" / ".bin").mkdir(parents=True)
    _lock(tmp_cwd / "app", manifest_dependencies={"biome": "2.7.0"}, locked_dependencies={"biome": "2.6.11"})

    out, code = _run(_context(), capsys)

    assert code == 1
    assert "FAIL JavaScript root app: devDependencies.biome: package.json says 2.7.0, the lock says 2.6.11" in out
    assert "npm install --package-lock-only" in out


def test_javascript_roots_without_node_fail(tmp_cwd, monkeypatch, capsys):
    monkeypatch.setattr(shutil, "which", lambda tool: None)
    (tmp_cwd / "repo-tasks.toml").write_text('[javascript]\nroots = ["app"]\n', encoding="utf-8")

    out, code = _run(_context(), capsys)

    assert code == 1
    assert "node and npx are not on PATH" in out


def _heavy_repo(tmp_cwd: Path, heavy: str) -> None:
    (tmp_cwd / "repo-tasks.toml").write_text(f"[test]\nheavy = {heavy}\n", encoding="utf-8")
    (tmp_cwd / "tests" / "unit").mkdir(parents=True)
    (tmp_cwd / "tests" / "unit" / "test_big.py").write_text("def test_big():\n    pass\n", encoding="utf-8")


def test_a_heavy_entry_that_names_a_test_is_fine(tmp_cwd, capsys):
    _heavy_repo(tmp_cwd, '["tests/unit/test_big.py"]')

    out, code = _run(_context(), capsys)

    assert code == 0
    assert "heavy tests: 1 entry in repo-tasks.toml, each naming a unit-tier test" in out


def test_a_heavy_entry_that_matches_nothing_is_a_warning_naming_it_and_the_fix(tmp_cwd, capsys):
    _heavy_repo(tmp_cwd, '["tests/unit/test_big.py", "tests/unit/test_gone.py"]')

    out, code = _run(_context(), capsys)

    assert code == 0
    assert 'warn `[test] heavy` entry "tests/unit/test_gone.py"' in out
    assert "fix or remove that entry in repo-tasks.toml" in out


def test_a_malformed_heavy_list_fails_the_run(tmp_cwd, capsys):
    (tmp_cwd / "repo-tasks.toml").write_text('[test]\nheavy = "tests/unit/test_big.py"\n', encoding="utf-8")

    out, code = _run(_context(), capsys)

    assert code == 1
    assert "FAIL repo-tasks.toml: [test] heavy must be a list" in out


def test_no_heavy_list_says_nothing(tmp_cwd, capsys):
    out, _ = _run(_context(), capsys)

    assert "heavy" not in out


def test_the_ledger_is_silent_until_a_machine_switches_it_on(tmp_cwd, capsys):
    out, _ = _run(_context(), capsys)

    assert "ledger" not in out


def test_a_machine_with_the_ledger_on_sees_the_budget_and_who_holds_it(tmp_cwd, monkeypatch, capsys):
    shared = Ledger(tmp_cwd / "state", machine=Machine(cores=10, memory=None), env={})
    monkeypatch.setenv("REPO_TASKS_LEDGER", "1")
    monkeypatch.setattr(doctor, "default_ledger", lambda: shared)
    shared.acquire("test.unit", 3)

    out, code = _run(_context(), capsys)

    assert code == 0
    assert "capacity ledger on: 3 of 8 workers spent, 1 holding; test.unit (pid " in out


def test_doctor_is_published_unnested_beside_configure():
    from repo_tasks import ns  # noqa: PLC0415  (the root collection is built by importing the package)

    assert "doctor" in ns.task_names
