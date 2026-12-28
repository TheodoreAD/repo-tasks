"""Tests for repo_tasks.testing: the exact command each tier's task builds, the exit-code
contracts, and the no-op-when-absent behaviour of the integration targets.

The `c` fixture from conftest is deliberately not used where a specific exit code is under test —
those cases need `MockContext(run=Result(exited=...))`, which is the split that fixture's docstring
describes."""

import shutil
import subprocess
from pathlib import Path

import pytest
from invoke import Exit, MockContext, Result

from repo_tasks import quality, testing
from repo_tasks.ledger import Ledger, Machine


@pytest.fixture
def integration_dir(tmp_cwd: Path) -> Path:
    """A repo whose tests/integration directory exists, since the integration targets check for it
    before naming it on a command line. Builds on tmp_cwd so the chdir is not repeated here."""
    (tmp_cwd / "tests" / "integration").mkdir(parents=True)
    return tmp_cwd


def test_unit_runs_a_bare_pytest_and_names_no_path():
    """Naming a path would defeat pytest's own testpaths fallback — an explicit path that doesn't
    exist is a hard exit-4 usage error, where a missing testpaths entry is only a warning."""
    c = MockContext(run=Result(exited=0))
    testing.unit.body(c)
    # No `hide`, so report mode may fold it; `warn` because this call site owns the exit code.
    c.run.assert_called_once_with("pytest", echo=True, warn=True)


def test_unit_noops_cleanly_when_no_tests_collected():
    # pytest's own exit code 5 — the same safe-to-run-unconditionally contract shell_check has,
    # needed for a quality-gates-only repo with no python tests at all to pass `check`. Silent
    # rather than announced: it is a pass, and a pass says nothing under stock invoke.
    c = MockContext(run=Result(exited=5))
    testing.unit.body(c)  # must not raise


def test_unit_reraises_real_failures():
    c = MockContext(run=Result(exited=1))
    with pytest.raises(Exit) as exc_info:
        testing.unit.body(c)
    assert exc_info.value.code == 1


def test_integration_runs_the_whole_tier(c, integration_dir):
    testing.integration.body(c)
    # `hide=False` is load-bearing, not redundant: it is what keeps these tiers streaming under
    # REPO_TASKS_RUN_REPORT. They run for minutes with a human watching. Asserted so that deleting
    # it as noise fails here rather than silently folding the output away.
    c.run.assert_called_once_with("pytest tests/integration", echo=True, warn=True, hide=False)


def test_smoke_filters_on_the_marker(c, integration_dir):
    testing.smoke.body(c)
    c.run.assert_called_once_with("pytest tests/integration -m smoke", echo=True, warn=True, hide=False)


def test_regression_is_the_inverse_of_smoke(c, integration_dir):
    testing.regression.body(c)
    c.run.assert_called_once_with('pytest tests/integration -m "not smoke"', echo=True, warn=True, hide=False)


@pytest.mark.parametrize("task_name", ["integration", "smoke", "regression"])
def test_integration_targets_noop_without_a_tier(c, task_name, tmp_cwd, capsys):
    """Not decoration: unlike `unit`, these name a path, and pytest exits 4 on one that isn't
    there. Same contract as quality.shell_check and helm.py in a repo lacking the artifact."""
    getattr(testing, task_name).body(c)  # pyright: ignore[reportAny]
    assert "nothing to do" in capsys.readouterr().out
    c.run.assert_not_called()


@pytest.fixture
def workflows_dir(tmp_cwd: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A repo with a workflows directory *and* act on PATH.

    The `which` patch is not decoration: this tier must not depend on what happens to be installed
    on the machine running it, and act is a real binary the manifest ships rather than something
    every CI runner has. Without it these tests would pass on the dev workstation and fail in CI —
    the exact divergence the preflight itself exists to report."""
    (tmp_cwd / ".github" / "workflows").mkdir(parents=True)
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")
    return tmp_cwd


def test_workflows_runs_act_for_the_push_event_by_default(c, workflows_dir):
    testing.workflows.body(c)
    c.run.assert_called_once_with("act push -P ubuntu-latest=catthehacker/ubuntu:act-latest", echo=True)


def test_workflows_passes_job_event_and_dry_run_through(c, workflows_dir):
    testing.workflows.body(c, job="quality", event="pull_request", dry_run=True)
    c.run.assert_called_once_with(
        "act pull_request -P ubuntu-latest=catthehacker/ubuntu:act-latest -j quality -n", echo=True
    )


def _shared_checkout(folder: Path) -> Path:
    (folder / ".github" / "workflows").mkdir(parents=True, exist_ok=True)
    (folder / ".github" / "workflows" / "check-reusable.yml").write_text(
        "jobs:\n  a:\n    steps:\n      - uses: $/.github/actions/setup\n      - uses: actions/checkout@v7\n",
        encoding="utf-8",
    )
    return folder


def _calls_the_shared_check(root: Path) -> None:
    (root / ".github" / "workflows" / "ci.yml").write_text(
        "jobs:\n  check:\n    uses: TheodoreAD/repo-tasks/.github/workflows/check-reusable.yml@ci-v1\n",
        encoding="utf-8",
    )


def test_workflows_gives_act_a_copy_of_the_shared_ones_that_it_can_follow(c, workflows_dir, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(workflows_dir / "cache"))
    _calls_the_shared_check(workflows_dir)
    checkout = _shared_checkout(workflows_dir / "elsewhere")
    testing.workflows.body(c, shared=str(checkout), offline=True)
    copy = workflows_dir / "cache" / "repo-tasks" / "act" / "shared"
    c.run.assert_called_once_with(
        "act push -P ubuntu-latest=catthehacker/ubuntu:act-latest --action-offline-mode --pull=false"
        f' --local-repository "TheodoreAD/repo-tasks@ci-v1={copy.as_posix()}"',
        echo=True,
    )
    made = (copy / ".github" / "workflows" / "check-reusable.yml").read_text(encoding="utf-8")
    assert "uses: TheodoreAD/repo-tasks/.github/actions/setup@ci-v1\n" in made
    assert "uses: actions/checkout@v7\n" in made
    assert "$/" in (checkout / ".github" / "workflows" / "check-reusable.yml").read_text(encoding="utf-8")


def test_workflows_takes_the_working_tree_where_the_shared_ones_live(c, workflows_dir, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(workflows_dir / "cache"))
    _shared_checkout(workflows_dir)
    testing.workflows.body(c)
    assert not any("git clone" in str(call) for call in c.run.call_args_list)
    assert (workflows_dir / "cache" / "repo-tasks" / "act" / "shared" / ".github").is_dir()


def test_workflows_offline_says_so_when_the_shared_ones_were_never_fetched(c, workflows_dir, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(workflows_dir / "cache"))
    _calls_the_shared_check(workflows_dir)
    with pytest.raises(Exit, match="never fetched"):
        testing.workflows.body(c, offline=True)
    c.run.assert_not_called()


def test_workflows_noops_without_a_workflows_dir(c, tmp_cwd, capsys):
    testing.workflows.body(c)
    assert "nothing to do" in capsys.readouterr().out
    c.run.assert_not_called()


def test_workflows_preflights_act_naming_the_manifest_entry(c, tmp_cwd, monkeypatch, capsys):
    """Without this, a repo whose dev group predates `act-bin` gets the shell's bare exit 127 —
    the same failure `require_tool` was written for after `actionlint` landed and every consumer's
    CI failed for a day with nothing linking the message back to the drift."""
    (tmp_cwd / ".github" / "workflows").mkdir(parents=True)
    (tmp_cwd / ".venv").mkdir()
    monkeypatch.setattr(shutil, "which", lambda name: None)
    with pytest.raises(Exit) as exc_info:
        testing.workflows.body(c)
    assert exc_info.value.code == 1
    assert "act-bin" in capsys.readouterr().out  # the entry to add, which the binary name does not give you
    c.run.assert_not_called()


def test_workflows_does_not_preflight_act_in_a_repo_with_no_workflows(c, tmp_cwd, monkeypatch, capsys):
    # The no-op comes first: a repo with nothing to run must not be told to install anything.
    monkeypatch.setattr(shutil, "which", lambda name: None)
    testing.workflows.body(c)
    assert "nothing to do" in capsys.readouterr().out


def _write_module_and_test(root: Path, module: str, test: str | None) -> None:
    """A src-layout package with one module, and optionally the unit test for it.

    The module carries a real statement, not an empty file: `untested_modules` skips a module with
    no code in it, so an empty one would make every "must report this as missing" case below pass
    for the wrong reason. Tests about that skip overwrite the file themselves."""
    package = root / "src" / "pkg"
    package.mkdir(parents=True, exist_ok=True)
    (package / module).write_text("VALUE = 1\n", encoding="utf-8")
    unit_dir = root / "tests" / "unit"
    unit_dir.mkdir(parents=True, exist_ok=True)
    if test is not None:
        (unit_dir / test).write_text("", encoding="utf-8")


def test_untested_modules_passes_when_every_module_has_a_test(c, tmp_cwd):
    _write_module_and_test(tmp_cwd, "thing.py", "test_thing.py")
    testing.untested_modules.body(c)


def test_untested_modules_names_the_module_and_the_file_it_wants(c, tmp_cwd, capsys):
    _write_module_and_test(tmp_cwd, "thing.py", None)
    with pytest.raises(Exit) as exc_info:
        testing.untested_modules.body(c)
    assert exc_info.value.code == 1
    assert "src/pkg/thing.py has no tests/unit/test_thing.py" in capsys.readouterr().out


def test_untested_modules_maps_dunder_init_to_test_init(c, tmp_cwd):
    # test___init__.py reads badly and nobody writes it; this package and every consumer already
    # call it test_init.py.
    _write_module_and_test(tmp_cwd, "__init__.py", "test_init.py")
    testing.untested_modules.body(c)


@pytest.mark.parametrize(
    "source",
    ['"""Just a description."""\n', "", "\n\n# a comment only\n"],
    ids=["docstring-only", "empty", "comment-only"],
)
def test_untested_modules_skips_a_module_with_no_code(c, tmp_cwd, source: str):
    # A generated project's __init__.py is often exactly its own docstring. Demanding a
    # test_init.py for it buys a placeholder assertion in every repo, not coverage — found by
    # scaffoldapy's e2e tier, where all ten rendered combinations failed on it.
    _write_module_and_test(tmp_cwd, "__init__.py", None)
    (tmp_cwd / "src" / "pkg" / "__init__.py").write_text(source, encoding="utf-8")
    testing.untested_modules.body(c)


def test_untested_modules_still_wants_a_test_for_a_re_exporting_init(c, tmp_cwd):
    # The other side of the same rule: an __all__ or a re-export is a contract someone depends on,
    # which is what this package's own __init__.py is.
    _write_module_and_test(tmp_cwd, "__init__.py", None)
    (tmp_cwd / "src" / "pkg" / "__init__.py").write_text(
        'from .thing import ns\n\n__all__ = ["ns"]\n', encoding="utf-8"
    )
    with pytest.raises(Exit):
        testing.untested_modules.body(c)


def test_untested_modules_treats_an_unparseable_module_as_needing_a_test(c, tmp_cwd):
    # Silently reporting a broken file as "nothing to test" would hide it, and finding syntax
    # errors is the linter's job, not this check's.
    _write_module_and_test(tmp_cwd, "thing.py", None)
    (tmp_cwd / "src" / "pkg" / "thing.py").write_text("def (\n", encoding="utf-8")
    with pytest.raises(Exit):
        testing.untested_modules.body(c)


def test_untested_modules_noops_without_a_src_layout(c, tmp_cwd, capsys):
    # A flat-layout consumer is not doing anything wrong — same safe-to-run-unconditionally
    # contract as shell_check and workflow_check.
    testing.untested_modules.body(c)
    assert "nothing to do" in capsys.readouterr().out


def test_coverage_scopes_to_each_package_under_src(c, tmp_cwd):
    _write_module_and_test(tmp_cwd, "__init__.py", "test_init.py")
    (tmp_cwd / "src" / "other").mkdir()
    (tmp_cwd / "src" / "other" / "__init__.py").write_text("", encoding="utf-8")
    testing.coverage.body(c)
    # Streams (echo, not hide): the term-missing report is the task's whole output, so folding it
    # on success would hide the one thing the task exists to show.
    c.run.assert_called_once_with(
        "pytest --cov=other --cov=pkg --cov-report=term-missing", echo=True, warn=True, hide=False
    )


def test_coverage_falls_back_to_the_working_directory_without_a_src_layout(c, tmp_cwd):
    # A flat project still wants a number; only the scoping differs.
    testing.coverage.body(c)
    c.run.assert_called_once_with("pytest --cov=. --cov-report=term-missing", echo=True, warn=True, hide=False)


def test_coverage_adds_the_html_report_on_request(c, tmp_cwd):
    testing.coverage.body(c, html=True)
    c.run.assert_called_once_with(
        "pytest --cov=. --cov-report=term-missing --cov-report=html", echo=True, warn=True, hide=False
    )


def test_coverage_never_sets_a_threshold(c, tmp_cwd):
    # Report, not gate. This tier asserts on mocked command strings, so the number measures how
    # much mocking got written; test.untested-modules is the half with a true answer, and the half
    # in quality.check.
    testing.coverage.body(c, html=True)
    assert "--cov-fail-under" not in c.run.call_args[0][0]


def test_coverage_is_not_a_gate_step():
    assert testing.coverage not in [step.run for step in quality._CHECKS]


def test_unit_preflights_pytest_itself(monkeypatch):
    # `unit` runs inside quality.check, so a dev group behind the repo-tasks-quality manifest hits
    # this the same way it hits quality.py's tools — and gets the same fix rather than exit 127.
    monkeypatch.setattr(shutil, "which", lambda tool: None)
    c = MockContext(run=Result(exited=0))
    with pytest.raises(Exit):
        testing.unit.body(c)
    c.run.assert_not_called()


def test_integration_dir_constant_matches_the_repos_own_layout():
    assert Path("tests/integration") == testing._INTEGRATION_DIR


def test_all_chains_unit_then_the_integration_tier():
    assert [t.name for t in testing.all.pre] == ["unit", "integration"]


@pytest.mark.parametrize(
    ("lock", "command"),
    [
        ("", "pytest"),
        (
            '[[package]]\nname = "x"\nsource = { virtual = "." }\n'
            '[package.dev-dependencies]\ndev = [{ name = "pytest-xdist" }]\n'
            '[[package]]\nname = "pytest-xdist"\n',
            "pytest -n auto --dist worksteal",
        ),
    ],
)
def test_unit_runs_in_parallel_only_where_the_project_develops_with_xdist(c, tmp_cwd, monkeypatch, lock, command):
    (tmp_cwd / "uv.lock").write_text(lock, encoding="utf-8")
    monkeypatch.setattr(testing, "require_tool", lambda tool: None)

    testing.unit.body(c)

    assert c.run.call_args_list[0].args[0] == command


_GIT = "git -c core.quotepath=off "
_INSIDE = {f"{_GIT}rev-parse --is-inside-work-tree": Result(stdout="true\n")}
_NO_ORIGIN_HEAD = {f"{_GIT}symbolic-ref --quiet --short refs/remotes/origin/HEAD": Result(exited=1)}


def _exists(*refs: str) -> dict[str, Result]:
    """`rev-parse --verify` answers for every ref the base detection may ask about: those named
    exist, the rest do not."""
    every = ("main", "master", "origin/main", "origin/master", "origin/trunk")
    return {
        f"{_GIT}rev-parse --verify --quiet {ref}": Result(stdout="deadbeef\n") if ref in refs else Result(exited=1)
        for ref in every
    }


def _changed(base: str, tracked: str = "", untracked: str = "") -> dict[str, Result]:
    return {
        f"{_GIT}merge-base HEAD {base}": Result(stdout="abc123\n"),
        f"{_GIT}diff --name-only --no-renames abc123": Result(stdout=tracked),
        f"{_GIT}ls-files --others --exclude-standard": Result(stdout=untracked),
    }


def _related_ctx(*answers: dict[str, Result]) -> MockContext:
    """A context answering exactly the commands in the given dictionaries. Anything else raises
    NotImplementedError, so a command the task was not expected to run fails the test instead of
    passing quietly."""
    run: dict[str, Result] = {}
    for answer in answers:
        run.update(answer)
    return MockContext(run=run)


def _pytest_commands(c: MockContext) -> list[str]:
    return [call.args[0] for call in c.run.call_args_list if call.args[0].startswith("pytest")]


@pytest.fixture
def related_tree(tmp_cwd: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A src-layout repo with three unit tests, and the pytest preflight stubbed so the run does not
    depend on what the machine running it has installed."""
    monkeypatch.setattr(testing, "require_tool", lambda tool: None)
    for relative, text in {
        "src/pkg/__init__.py": "",
        "src/pkg/alpha.py": "A = 1\n",
        "src/pkg/beta.py": "B = 1\n",
        "tests/unit/test_alpha.py": "from pkg import alpha\n",
        "tests/unit/test_beta.py": "from pkg import beta\n",
        "tests/unit/test_docs.py": '"README.md"\n',
        "README.md": "",
    }.items():
        (tmp_cwd / relative).parent.mkdir(parents=True, exist_ok=True)
        (tmp_cwd / relative).write_text(text, encoding="utf-8")
    return tmp_cwd


def _with_pytest(ctx_answers: dict[str, Result], *commands: str, exited: int = 0) -> dict[str, Result]:
    return {**ctx_answers, **{f"pytest {command}".strip(): Result(exited=exited) for command in commands}}


def test_related_runs_only_the_tests_the_change_selects(related_tree):
    answers = _with_pytest(
        {**_INSIDE, **_NO_ORIGIN_HEAD, **_exists("main"), **_changed("main", tracked="src/pkg/alpha.py\n")},
        "tests/unit/test_alpha.py",
    )
    c = _related_ctx(answers)
    testing.related.body(c)
    assert _pytest_commands(c) == ["pytest tests/unit/test_alpha.py"]
    # `echo` is what makes it a reported step, `warn` is what lets exit 5 pass.
    assert c.run.call_args_list[-1].kwargs == {"echo": True, "warn": True}


def test_related_counts_an_untracked_file_as_changed(related_tree):
    answers = _with_pytest(
        {**_INSIDE, **_NO_ORIGIN_HEAD, **_exists("main"), **_changed("main", untracked="src/pkg/beta.py\n")},
        "tests/unit/test_beta.py",
    )
    c = _related_ctx(answers)
    testing.related.body(c)
    assert _pytest_commands(c) == ["pytest tests/unit/test_beta.py"]


def test_related_prints_one_line_saying_what_it_selected(related_tree, capsys):
    answers = _with_pytest(
        {**_INSIDE, **_NO_ORIGIN_HEAD, **_exists("main"), **_changed("main", tracked="src/pkg/alpha.py\n")},
        "tests/unit/test_alpha.py",
    )
    testing.related.body(_related_ctx(answers))
    assert capsys.readouterr().out == "[test.related] 1 of 3 test files, for 1 changed file\n"


def test_related_falls_back_to_the_whole_tier_and_names_the_file(related_tree, capsys):
    answers = _with_pytest(
        {**_INSIDE, **_NO_ORIGIN_HEAD, **_exists("main"), **_changed("main", tracked="uv.lock\n")}, ""
    )
    c = _related_ctx(answers)
    testing.related.body(c)
    assert _pytest_commands(c) == ["pytest"]  # exactly what `test.unit` runs
    assert "uv.lock changed" in capsys.readouterr().out


def test_related_uses_the_same_xdist_rule_as_unit(related_tree):
    (related_tree / "uv.lock").write_text(
        '[[package]]\nname = "x"\nsource = { virtual = "." }\n'
        '[package.dev-dependencies]\ndev = [{ name = "pytest-xdist" }]\n'
        '[[package]]\nname = "pytest-xdist"\n',
        encoding="utf-8",
    )
    flags = "-n auto --dist worksteal"
    answers = _with_pytest(
        {**_INSIDE, **_NO_ORIGIN_HEAD, **_exists("main"), **_changed("main", tracked="src/pkg/alpha.py\n")},
        f"{flags} tests/unit/test_alpha.py",
    )
    c = _related_ctx(answers)
    testing.related.body(c)
    assert _pytest_commands(c) == [f"pytest {flags} tests/unit/test_alpha.py"]


def test_related_treats_no_tests_collected_as_a_pass(related_tree):
    answers = _with_pytest(
        {**_INSIDE, **_NO_ORIGIN_HEAD, **_exists("main"), **_changed("main", tracked="src/pkg/alpha.py\n")},
        "tests/unit/test_alpha.py",
        exited=5,
    )
    testing.related.body(_related_ctx(answers))  # must not raise


def test_related_reraises_a_real_failure(related_tree):
    answers = _with_pytest(
        {**_INSIDE, **_NO_ORIGIN_HEAD, **_exists("main"), **_changed("main", tracked="src/pkg/alpha.py\n")},
        "tests/unit/test_alpha.py",
        exited=1,
    )
    with pytest.raises(Exit) as exc_info:
        testing.related.body(_related_ctx(answers))
    assert exc_info.value.code == 1


def test_related_runs_nothing_when_nothing_changed(related_tree, capsys):
    answers = {**_INSIDE, **_NO_ORIGIN_HEAD, **_exists("main"), **_changed("main")}
    c = _related_ctx(answers)
    testing.related.body(c)
    assert _pytest_commands(c) == []
    assert "no changed files, nothing to run" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("exists", "origin_head", "expected"),
    [
        (("main",), None, "main"),
        (("master",), None, "master"),
        (("origin/main",), None, "origin/main"),
        (("main", "master"), "origin/trunk", "origin/trunk"),
    ],
    ids=["main", "master-only", "remote-only", "origin-head-wins"],
)
def test_related_detects_the_base_instead_of_assuming_main(related_tree, exists, origin_head, expected):
    head = (
        {f"{_GIT}symbolic-ref --quiet --short refs/remotes/origin/HEAD": Result(stdout=f"{origin_head}\n")}
        if origin_head
        else _NO_ORIGIN_HEAD
    )
    answers = _with_pytest(
        {**_INSIDE, **head, **_exists(*exists, *([origin_head] if origin_head else [])), **_changed(expected)}, ""
    )
    c = _related_ctx(answers)
    testing.related.body(c, dry_run=True)
    asked = [call.args[0] for call in c.run.call_args_list]
    assert f"{_GIT}merge-base HEAD {expected}" in asked


def test_related_falls_back_to_the_upstream_when_no_named_base_exists(related_tree):
    upstream = f'{_GIT}rev-parse --abbrev-ref --symbolic-full-name "@{{upstream}}"'
    answers = {
        **_INSIDE,
        **_NO_ORIGIN_HEAD,
        **_exists(),
        upstream: Result(stdout="origin/feature\n"),
        **_changed("origin/feature", tracked="src/pkg/beta.py\n"),
    }
    c = _related_ctx(answers)
    testing.related.body(c, dry_run=True)
    assert f"{_GIT}merge-base HEAD origin/feature" in [call.args[0] for call in c.run.call_args_list]


def test_related_never_hardcodes_main_when_the_repo_has_no_base_at_all(related_tree, capsys):
    upstream = f'{_GIT}rev-parse --abbrev-ref --symbolic-full-name "@{{upstream}}"'
    answers = _with_pytest({**_INSIDE, **_NO_ORIGIN_HEAD, **_exists(), upstream: Result(exited=1)}, "")
    c = _related_ctx(answers)
    testing.related.body(c)
    assert _pytest_commands(c) == ["pytest"]
    assert "no base branch found" in capsys.readouterr().out


def test_related_with_an_explicit_base_does_not_detect_one(related_tree):
    answers = _with_pytest(
        {**_INSIDE, **_changed("release/1.0", tracked="src/pkg/alpha.py\n")}, "tests/unit/test_alpha.py"
    )
    c = _related_ctx(answers)
    testing.related.body(c, base="release/1.0")
    assert _pytest_commands(c) == ["pytest tests/unit/test_alpha.py"]
    assert not any("symbolic-ref" in call.args[0] for call in c.run.call_args_list)


def test_related_falls_back_when_there_is_no_merge_base(related_tree, capsys):
    answers = _with_pytest({**_INSIDE, f"{_GIT}merge-base HEAD main": Result(exited=1)}, "")
    c = _related_ctx(answers)
    testing.related.body(c, base="main")
    assert _pytest_commands(c) == ["pytest"]
    assert "no merge base with main" in capsys.readouterr().out


def test_related_falls_back_outside_a_git_checkout(related_tree, capsys):
    answers = _with_pytest({f"{_GIT}rev-parse --is-inside-work-tree": Result(exited=128)}, "")
    c = _related_ctx(answers)
    testing.related.body(c)
    assert _pytest_commands(c) == ["pytest"]
    assert "not a git checkout" in capsys.readouterr().out


def test_related_staged_reads_the_index_and_asks_for_no_merge_base(related_tree):
    answers = _with_pytest(
        {**_INSIDE, f"{_GIT}diff --cached --name-only --no-renames": Result(stdout="src/pkg/beta.py\n")},
        "tests/unit/test_beta.py",
    )
    c = _related_ctx(answers)
    testing.related.body(c, staged=True)
    assert _pytest_commands(c) == ["pytest tests/unit/test_beta.py"]
    assert not any("merge-base" in call.args[0] for call in c.run.call_args_list)


def test_related_dry_run_prints_the_command_and_runs_nothing(related_tree, capsys):
    answers = {**_INSIDE, **_NO_ORIGIN_HEAD, **_exists("main"), **_changed("main", tracked="src/pkg/alpha.py\n")}
    c = _related_ctx(answers)
    testing.related.body(c, dry_run=True)
    assert capsys.readouterr().out == "pytest tests/unit/test_alpha.py\n"
    assert _pytest_commands(c) == []


def test_related_explain_prints_each_file_with_its_tests_and_the_two_lists(related_tree, capsys):
    answers = {
        **_INSIDE,
        **_NO_ORIGIN_HEAD,
        **_exists("main"),
        **_changed("main", tracked="src/pkg/alpha.py\nREADME.md\nsrc/pkg/loose.py\n"),
    }
    (related_tree / "src/pkg/loose.py").write_text("L = 1\n", encoding="utf-8")
    testing.related.body(_related_ctx(answers), explain=True, dry_run=True)
    out = capsys.readouterr().out
    assert "src/pkg/alpha.py\n  tests/unit/test_alpha.py  <- direct import of src/pkg/alpha.py" in out
    assert "README.md\n  tests/unit/test_docs.py  <- text mention of README.md" in out
    assert "unattributed:\n  src/pkg/loose.py" in out
    assert "beyond depth:\n  none" in out
    assert out.rstrip().endswith("pytest tests/unit/test_alpha.py tests/unit/test_docs.py")


def test_related_splits_a_long_selection_across_commands(related_tree):
    names = [f"tests/unit/test_{'x' * 120}_{i:03}.py" for i in range(80)]
    for name in names:
        (related_tree / name).write_text("from pkg import beta\n", encoding="utf-8")
    answers = {**_INSIDE, **_NO_ORIGIN_HEAD, **_exists("main"), **_changed("main", tracked="src/pkg/beta.py\n")}
    c = _related_ctx(answers)
    testing.related.body(c, dry_run=True)
    # nothing is run, but the commands are what would be: ask the same way the task does
    selection_args = testing._related_args(testing.select(related_tree, ["src/pkg/beta.py"]))
    assert len(selection_args) > 1
    assert all(len(args) <= 6000 for args in selection_args)
    joined = " ".join(selection_args)
    assert all(name in joined for name in names)


_ALPHA_CHANGED = {**_INSIDE, **_NO_ORIGIN_HEAD, **_exists("main"), **_changed("main", tracked="src/pkg/alpha.py\n")}
_REST = "-rfE tests/unit/test_beta.py tests/unit/test_docs.py"


def _verify_ctx(selected_exit: int = 0, rest: Result | None = None) -> MockContext:
    answers = _with_pytest(_ALPHA_CHANGED, "tests/unit/test_alpha.py", exited=selected_exit)
    # `Result` is falsy when it failed, so `rest or ...` would swallow the failure under test.
    answers[f"pytest {_REST}"] = Result(stdout="2 passed\n") if rest is None else rest
    return _related_ctx(answers)


def test_verify_runs_the_selection_and_then_everything_outside_it(related_tree, capsys):
    c = _verify_ctx()
    testing.related.body(c, verify=True)
    assert _pytest_commands(c) == ["pytest tests/unit/test_alpha.py", f"pytest {_REST}"]
    assert "verify: ok — the 2 test files outside the selection pass" in capsys.readouterr().out


def test_verify_streams_the_rest_and_reads_its_output(related_tree):
    c = _verify_ctx()
    testing.related.body(c, verify=True)
    assert c.run.call_args_list[-1].kwargs == {"echo": True, "warn": True, "hide": False}


def test_verify_names_the_test_that_failed_outside_the_selection_and_exits_with_its_code(related_tree, capsys):
    rest = Result(stdout="FAILED tests/unit/test_beta.py::test_b - assert 0\n1 failed\n", exited=1)
    with pytest.raises(Exit) as exc_info:
        testing.related.body(_verify_ctx(rest=rest), verify=True)
    assert exc_info.value.code == 1
    out = capsys.readouterr().out
    assert "verify: MISS — 1 test file(s) outside the selection fail:" in out
    assert "  tests/unit/test_beta.py\n    should have been selected by: src/pkg/alpha.py\n" in out
    assert "Next steps:" in out


def test_verify_reads_a_collection_error_as_a_failing_file(related_tree, capsys):
    rest = Result(stdout="ERROR tests\\unit\\test_docs.py - ImportError\n", exited=2)
    with pytest.raises(Exit) as exc_info:
        testing.related.body(_verify_ctx(rest=rest), verify=True)
    assert exc_info.value.code == 2
    assert "  tests/unit/test_docs.py\n" in capsys.readouterr().out


def test_verify_does_not_run_the_rest_when_the_selection_itself_fails(related_tree):
    c = _verify_ctx(selected_exit=1)
    with pytest.raises(Exit):
        testing.related.body(c, verify=True)
    assert _pytest_commands(c) == ["pytest tests/unit/test_alpha.py"]


def test_verify_fails_even_when_it_cannot_read_which_file_failed(related_tree, capsys):
    with pytest.raises(Exit) as exc_info:
        testing.related.body(_verify_ctx(rest=Result(stdout="Interrupted\n", exited=2)), verify=True)
    assert exc_info.value.code == 2
    assert "no failing test file could be read" in capsys.readouterr().out


def test_verify_treats_no_tests_collected_outside_the_selection_as_a_pass(related_tree, capsys):
    testing.related.body(_verify_ctx(rest=Result(stdout="no tests ran\n", exited=5)), verify=True)
    assert "verify: ok" in capsys.readouterr().out


def test_verify_of_a_fallback_has_nothing_outside_it_to_check(related_tree, capsys):
    base = {**_INSIDE, **_NO_ORIGIN_HEAD, **_exists("main"), **_changed("main", tracked="uv.lock\n")}
    c = _related_ctx(_with_pytest(base, ""))
    testing.related.body(c, verify=True)
    assert _pytest_commands(c) == ["pytest"]
    assert "the selection is the whole tier" in capsys.readouterr().out


def test_verify_of_a_selection_that_is_every_file_has_nothing_outside_it(related_tree, capsys):
    (related_tree / "tests/unit/test_docs.py").write_text('"README.md"\nfrom pkg import alpha\n', encoding="utf-8")
    (related_tree / "tests/unit/test_all.py").write_text("from pkg import alpha, beta\n", encoding="utf-8")
    answers = _with_pytest(
        {**_INSIDE, **_NO_ORIGIN_HEAD, **_exists("main"), **_changed("main", tracked="src/pkg/__init__.py\n")},
        "tests/unit/test_all.py tests/unit/test_alpha.py tests/unit/test_beta.py tests/unit/test_docs.py",
    )
    c = _related_ctx(answers)
    testing.related.body(c, verify=True)
    assert "the selection is every test file" in capsys.readouterr().out


def test_verify_dry_run_prints_both_commands_and_runs_neither(related_tree, capsys):
    c = _related_ctx(_ALPHA_CHANGED)
    testing.related.body(c, verify=True, dry_run=True)
    assert capsys.readouterr().out == f"pytest tests/unit/test_alpha.py\npytest {_REST}\n"
    assert _pytest_commands(c) == []


def test_without_verify_nothing_outside_the_selection_runs(related_tree):
    c = _related_ctx(_with_pytest(_ALPHA_CHANGED, "tests/unit/test_alpha.py"))
    testing.related.body(c)
    assert _pytest_commands(c) == ["pytest tests/unit/test_alpha.py"]


def test_the_failing_files_come_from_the_short_summary_once_each_as_posix_paths():
    output = (
        "FAILED tests/unit/test_a.py::test_one - assert 0\n"
        "FAILED tests/unit/test_a.py::test_two[x y] - assert 0\n"
        "ERROR tests\\unit\\test_b.py - ImportError\n"
        "ERROR tests/unit/test_c.py::test_three - setup failed\n"
        "1 passed, 3 failed\n"
    )
    assert testing._failing_files(output) == ["tests/unit/test_a.py", "tests/unit/test_b.py", "tests/unit/test_c.py"]


def _write_heavy_tree(root: Path, heavy: str) -> None:
    """Two tests that import `pkg.alpha`, one declared heavy."""
    (root / "repo-tasks.toml").write_text(f"[test]\nheavy = {heavy}\n", encoding="utf-8")
    (root / "tests/unit/test_slow.py").write_text("from pkg import alpha\n", encoding="utf-8")


def test_related_skips_a_heavy_test_the_change_only_imports(related_tree, capsys):
    _write_heavy_tree(related_tree, '["tests/unit/test_slow.py"]')
    c = _related_ctx(_ALPHA_CHANGED)
    testing.related.body(c, dry_run=True)
    assert capsys.readouterr().out == "pytest tests/unit/test_alpha.py\n"


def test_related_names_the_skipped_heavy_tests_in_the_summary(related_tree, capsys):
    _write_heavy_tree(related_tree, '["tests/unit/test_slow.py"]')
    answers = _with_pytest(_ALPHA_CHANGED, "tests/unit/test_alpha.py")
    testing.related.body(_related_ctx(answers))
    assert "; 1 heavy skipped (--all-heavy runs them)" in capsys.readouterr().out


def test_related_all_heavy_runs_them_anyway(related_tree):
    _write_heavy_tree(related_tree, '["tests/unit/test_slow.py"]')
    answers = _with_pytest(_ALPHA_CHANGED, "tests/unit/test_alpha.py tests/unit/test_slow.py")
    c = _related_ctx(answers)
    testing.related.body(c, all_heavy=True)
    assert _pytest_commands(c) == ["pytest tests/unit/test_alpha.py tests/unit/test_slow.py"]


def test_related_without_a_heavy_list_runs_every_reached_test(related_tree):
    (related_tree / "tests/unit/test_slow.py").write_text("from pkg import alpha\n", encoding="utf-8")
    answers = _with_pytest(_ALPHA_CHANGED, "tests/unit/test_alpha.py tests/unit/test_slow.py")
    c = _related_ctx(answers)
    testing.related.body(c)
    assert _pytest_commands(c) == ["pytest tests/unit/test_alpha.py tests/unit/test_slow.py"]


def test_related_warns_on_every_run_about_an_entry_that_matches_nothing(related_tree, capsys):
    _write_heavy_tree(related_tree, '["tests/unit/test_slow.py", "tests/unit/test_gone.py"]')
    answers = _with_pytest(_ALPHA_CHANGED, "tests/unit/test_alpha.py")
    testing.related.body(_related_ctx(answers))
    out = capsys.readouterr().out
    assert '[test.related] warning: `[test] heavy` entry "tests/unit/test_gone.py" in repo-tasks.toml matches no' in out
    assert 'test_slow.py" in repo-tasks.toml matches' not in out


def test_related_stops_on_a_malformed_heavy_list_naming_the_key(related_tree):
    (related_tree / "repo-tasks.toml").write_text('[test]\nheavy = "tests/unit/test_slow.py"\n', encoding="utf-8")
    with pytest.raises(Exit) as exc_info:
        testing.related.body(_related_ctx(_ALPHA_CHANGED))
    assert exc_info.value.code == 1
    assert "[test] heavy must be a list" in str(exc_info.value)


def test_verify_runs_the_heavy_tests_the_selection_skipped(related_tree):
    _write_heavy_tree(related_tree, '["tests/unit/test_slow.py"]')
    answers = _with_pytest(_ALPHA_CHANGED, "tests/unit/test_alpha.py")
    rest = "pytest -rfE tests/unit/test_beta.py tests/unit/test_docs.py tests/unit/test_slow.py"
    answers[rest] = Result(stdout="3 passed\n")
    c = _related_ctx(answers)
    testing.related.body(c, verify=True)
    assert _pytest_commands(c)[-1].endswith("tests/unit/test_slow.py")


def test_a_fallback_runs_the_heavy_tests_because_it_runs_what_unit_runs(related_tree):
    _write_heavy_tree(related_tree, '["tests/unit/test_slow.py"]')
    base = {**_INSIDE, **_NO_ORIGIN_HEAD, **_exists("main"), **_changed("main", tracked="uv.lock\n")}
    c = _related_ctx(_with_pytest(base, ""))
    testing.related.body(c)
    assert _pytest_commands(c) == ["pytest"]


# -- the capacity ledger, when a machine has asked for it ---------------------------------------

_XDIST_LOCK = (
    '[[package]]\nname = "x"\nsource = { virtual = "." }\n'
    '[package.dev-dependencies]\ndev = [{ name = "pytest-xdist" }]\n[[package]]\nname = "pytest-xdist"\n'
)


@pytest.fixture
def shared_ledger(tmp_cwd, monkeypatch) -> Ledger:
    """The ledger every gate-sized run reaches, on a directory of its own and a machine of ten cores
    (a budget of eight workers), switched on the way a machine switches it on: in the environment."""
    monkeypatch.setattr(testing, "require_tool", lambda tool: None)
    monkeypatch.setenv("REPO_TASKS_LEDGER", "1")
    # The test process must not lower its own priority.
    monkeypatch.setattr(testing, "lower_priority", lambda: None)
    shared = Ledger(tmp_cwd / "ledger-dir", machine=Machine(cores=10, memory=64 << 30), env={})
    monkeypatch.setattr(testing, "default_ledger", lambda: shared)
    (tmp_cwd / "uv.lock").write_text(_XDIST_LOCK, encoding="utf-8")
    return shared


@pytest.mark.parametrize(
    ("args", "workers", "expected"),
    [
        ("-n auto --dist worksteal", 4, "-n 4 --dist worksteal"),
        ("-n 8 --dist worksteal", 3, "-n 3 --dist worksteal"),
        ("-n 2", 6, "-n 2"),  # never more than it asked for
        ("-n auto", 1, "-n 0"),  # one worker is the controller itself
        ("tests/unit/test_a.py", 4, "tests/unit/test_a.py"),  # serial stays serial
    ],
)
def test_a_grant_replaces_the_worker_count_and_never_raises_it(args, workers, expected, tmp_path):
    from repo_tasks.ledger import Grant  # noqa: PLC0415

    assert testing._clamped(args, Grant(tmp_path / "slot-0.json", workers)) == expected


def test_without_a_grant_the_arguments_are_untouched():
    assert testing._clamped("-n auto --dist worksteal", None) == "-n auto --dist worksteal"


def test_unit_takes_a_slot_and_starts_what_it_was_granted(c, shared_ledger):
    testing.unit.body(c)
    assert c.run.call_args_list[0].args[0] == "pytest -n 4 --dist worksteal"  # the per-run cap, half the budget
    assert shared_ledger.holders() == []  # released after the run


def test_unit_starts_fewer_workers_when_others_hold_the_budget_and_says_so(c, shared_ledger, capsys):
    # Another session's slot, held by a process that is alive (this one), with two workers left.
    other = Ledger(shared_ledger.directory, machine=Machine(cores=10, memory=64 << 30), env={})
    other.acquire("someone else", 6)
    testing.unit.body(c)
    assert c.run.call_args_list[0].args[0] == "pytest -n 2 --dist worksteal"
    assert "[ledger] test.unit: 2 of the 4 workers it wanted, the rest are in use" in capsys.readouterr().out


def test_a_serial_unit_run_still_counts_as_one_worker_and_changes_nothing(c, shared_ledger):
    (shared_ledger.directory.parent / "uv.lock").write_text("", encoding="utf-8")
    seen: list[list[int]] = []
    original = c.run

    def watch(command: str, **kwargs):
        seen.append(shared_ledger.claimed())
        return original(command, **kwargs)

    c.run = watch
    testing.unit.body(c)
    assert seen == [[1]]


def test_a_run_asked_to_run_survives_a_ledger_that_cannot_be_written(c, shared_ledger, capsys, monkeypatch):
    monkeypatch.setenv("REPO_TASKS_LEDGER_ON_TIMEOUT", "run")
    shared_ledger.directory.write_text("a file where the directory should be", encoding="utf-8")
    testing.unit.body(c)
    assert c.run.call_args_list[0].args[0] == "pytest -n auto --dist worksteal"
    assert "[ledger] unavailable" in capsys.readouterr().out


def test_nothing_is_written_to_the_ledger_unless_the_machine_asked_for_it(c, shared_ledger, monkeypatch):
    monkeypatch.delenv("REPO_TASKS_LEDGER")
    testing.unit.body(c)
    assert c.run.call_args_list[0].args[0] == "pytest -n auto --dist worksteal"
    assert not shared_ledger.directory.exists()


def test_related_and_its_verify_run_hold_one_slot_for_both_halves(related_tree, shared_ledger, monkeypatch):
    seen: list[list[int]] = []
    answers = _with_pytest(_ALPHA_CHANGED, "-n 4 --dist worksteal tests/unit/test_alpha.py")
    answers["pytest -n 4 --dist worksteal -rfE tests/unit/test_beta.py tests/unit/test_docs.py"] = Result(stdout="")
    inner = _related_ctx(answers)
    real_run = inner.run

    def run(command: str, **kwargs):
        if command.startswith("pytest"):
            seen.append(shared_ledger.claimed())
        return real_run(command, **kwargs)

    inner.run = run  # type: ignore[method-assign]
    testing.related.body(inner, verify=True)
    assert seen == [[4], [4]]
    assert shared_ledger.holders() == []


def test_a_run_under_a_gate_starts_no_more_than_the_gate_holds(c, shared_ledger, monkeypatch):
    monkeypatch.setenv("REPO_TASKS_LEDGER_HELD", "1")
    monkeypatch.setenv("REPO_TASKS_LEDGER_WORKERS", "3")
    monkeypatch.setattr(testing, "_xdist_args", lambda: "-n auto --dist worksteal")
    testing.unit.body(c)
    c.run.assert_called_once_with("pytest -n 3 --dist worksteal", echo=True, warn=True)


@pytest.mark.parametrize(("args", "want"), [("-n auto --dist worksteal", None), ("", 1)], ids=["xdist", "serial"])
def test_a_gate_takes_a_slot_sized_for_its_test_step(monkeypatch, args, want):
    taken: list[tuple[str, int | None]] = []
    monkeypatch.setenv("REPO_TASKS_LEDGER", "1")
    monkeypatch.setattr(testing, "_xdist_args", lambda: args)
    monkeypatch.setattr(testing, "hold_for_the_run", lambda label, wished: taken.append((label, wished)))
    testing.reserve_for_gate("quality.gate")
    assert taken == [("quality.gate", want)]


def test_a_dry_run_takes_no_slot(related_tree, shared_ledger):
    testing.related.body(_related_ctx(_ALPHA_CHANGED), dry_run=True)
    assert not shared_ledger.directory.exists()


def _declare_trunk(root: Path, name: str) -> None:
    (root / "repo-tasks.toml").write_text(f'[branches]\ntrunk = "{name}"\n', encoding="utf-8")


def _refs(*present: str) -> dict[str, Result]:
    """`rev-parse --verify` answers for the refs a base detection may ask about when the repo has
    declared a trunk of its own: those named exist, the rest do not."""
    every = ("stable", "origin/stable", "main", "master", "origin/main", "origin/master")
    return {
        f"{_GIT}rev-parse --verify --quiet {ref}": Result(stdout="deadbeef\n") if ref in present else Result(exited=1)
        for ref in every
    }


def _asked(c: MockContext) -> list[str]:
    return [call.args[0] for call in c.run.call_args_list]


def test_related_measures_against_the_declared_trunk_before_any_guessed_name(related_tree):
    _declare_trunk(related_tree, "stable")
    changed = _changed("stable", tracked="src/pkg/beta.py\n")
    c = _related_ctx({**_INSIDE, **_NO_ORIGIN_HEAD, **_refs("stable", "main"), **changed})
    testing.related.body(c, dry_run=True)
    assert f"{_GIT}merge-base HEAD stable" in _asked(c)
    assert f"{_GIT}merge-base HEAD main" not in _asked(c)


def test_a_declared_trunk_that_only_exists_on_the_remote_is_found_there(related_tree):
    _declare_trunk(related_tree, "stable")
    c = _related_ctx({**_INSIDE, **_NO_ORIGIN_HEAD, **_refs("origin/stable"), **_changed("origin/stable")})
    testing.related.body(c, dry_run=True)
    assert f"{_GIT}merge-base HEAD origin/stable" in _asked(c)


def test_origin_head_still_beats_a_declared_trunk(related_tree):
    _declare_trunk(related_tree, "stable")
    head = {f"{_GIT}symbolic-ref --quiet --short refs/remotes/origin/HEAD": Result(stdout="origin/trunk\n")}
    refs = {f"{_GIT}rev-parse --verify --quiet origin/trunk": Result(stdout="deadbeef\n")}
    c = _related_ctx({**_INSIDE, **head, **refs, **_changed("origin/trunk")})
    testing.related.body(c, dry_run=True)
    assert f"{_GIT}merge-base HEAD origin/trunk" in _asked(c)


def test_a_declared_trunk_that_does_not_exist_falls_through_to_the_guessed_names(related_tree):
    _declare_trunk(related_tree, "stable")
    c = _related_ctx({**_INSIDE, **_NO_ORIGIN_HEAD, **_refs("master"), **_changed("master")})
    testing.related.body(c, dry_run=True)
    assert f"{_GIT}merge-base HEAD master" in _asked(c)


def test_related_in_a_narrowed_scope_says_what_it_accepts_missing(related_tree, capsys):
    testing.related.body(_related_ctx(_ALPHA_CHANGED), dry_run=True, scope="branch")
    assert "[test.related] scope branch: " in capsys.readouterr().out


def test_related_takes_the_repos_declared_scope_and_the_flag_beats_it(related_tree, capsys):
    (related_tree / "repo-tasks.toml").write_text('[test]\nscope = "merge"\n', encoding="utf-8")
    testing.related.body(_related_ctx(_ALPHA_CHANGED), dry_run=True)
    assert "scope merge: " in capsys.readouterr().out
    testing.related.body(_related_ctx(_ALPHA_CHANGED), dry_run=True, scope="safe")
    assert "scope " not in capsys.readouterr().out


@pytest.mark.parametrize(
    ("declared", "said"),
    [
        ('scope = "wide"', "[test] scope must be one of"),
        ('smoke = "tests/unit/test_slow.py"', "[test] smoke must be a list"),
        ('hub = "12"', "[test] hub must be a whole number"),
        ('[[test.couplings]]\nchanged = "a"', "needs `changed`, `tests` and `why`"),
    ],
    ids=["scope", "smoke", "hub", "coupling"],
)
def test_related_stops_on_a_malformed_declaration_naming_the_key(related_tree, declared, said):
    (related_tree / "repo-tasks.toml").write_text(f"[test]\n{declared}\n", encoding="utf-8")
    with pytest.raises(Exit) as exc_info:
        testing.related.body(_related_ctx(_ALPHA_CHANGED))
    assert said in str(exc_info.value)


def test_related_refuses_an_unknown_scope(related_tree):
    with pytest.raises(Exit, match="--scope must be one of"):
        testing.related.body(_related_ctx(_ALPHA_CHANGED), scope="all")


def test_related_runs_each_declared_tier_in_its_own_command(related_tree):
    (related_tree / "repo-tasks.toml").write_text(
        '[test]\ntiers = ["tests/unit", "tests/integration"]\n', encoding="utf-8"
    )
    (related_tree / "tests/integration").mkdir()
    (related_tree / "tests/integration/test_flow.py").write_text("from pkg import alpha\n", encoding="utf-8")
    c = _related_ctx(_ALPHA_CHANGED)
    testing.related.body(c, dry_run=True)
    assert testing._related_args(testing.select_everything(related_tree, "why", rules=testing.selection_rules())) == [
        "tests/unit",
        "tests/integration",
    ]
    selection = testing.select(related_tree, ["src/pkg/alpha.py"], rules=testing.selection_rules())
    assert testing._related_args(selection) == ["tests/unit/test_alpha.py", "tests/integration/test_flow.py"]


def test_a_narrowed_scope_reads_a_changed_helper_as_it_was(monkeypatch):
    asked: list[list[str]] = []

    def shown(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        asked.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="OLD = 1\n")

    monkeypatch.setattr(testing.subprocess, "run", shown)
    changes = testing.Changes(("tests/unit/builders.py", "tests/unit/test_a.py", "src/pkg/a.py"), since="abc123")
    assert testing._before(changes, "safe") == {}
    assert testing._before(changes, "merge") == {"tests/unit/builders.py": "OLD = 1\n"}
    assert asked == [["git", "show", "abc123:./tests/unit/builders.py"]]
    assert testing.text_before(changes, "src/pkg/a.py") == "OLD = 1\n"
    assert testing.text_before(testing.Changes(unreadable="no git"), "src/pkg/a.py") is None
