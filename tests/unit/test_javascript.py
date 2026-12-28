"""Tests for repo_tasks.javascript: Biome and `tsc --checkJs` over the roots a consumer declares.

A fake JavaScript project is a folder with a `node_modules/.bin`, so the tier never runs node: the
tasks are asserted on the commands they build, as every other module's are."""

import json
import shutil
from pathlib import Path

import pytest
from invoke import Exit, MockContext, Result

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
    assert javascript.js_check in [step.run for step in quality._CHECKS]
    assert javascript.js_check in [step.run for step in quality._PRECOMMIT]
    assert javascript.js_apply in [step.run for step in quality._FIXES]
    # precommit is fix then every check, so it gets js_apply through fix and is not listed twice.
    assert javascript.js_apply not in [step.run for step in quality._CHECKS]


# --- tests, coverage, lock check, audit ------------------------------------------------------------


def _declare_tests(tmp_cwd: Path, **keys: list[str]) -> None:
    lines = ["[javascript]"] + [f"{key} = {json.dumps(value)}" for key, value in keys.items()]
    (tmp_cwd / "repo-tasks.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _test_file(tmp_cwd: Path, where: str) -> None:
    (tmp_cwd / where).parent.mkdir(parents=True, exist_ok=True)
    (tmp_cwd / where).write_text("", encoding="utf-8")


def test_the_test_keys_are_lists_and_empty_without_them(tmp_cwd):
    assert projects.javascript_test_dirs() == []
    assert projects.javascript_integration_dirs() == []
    assert projects.javascript_test_imports() == []
    assert projects.javascript_versioned() == []

    keys = {"test-dirs": ["a"], "integration-dirs": ["b"], "test-import": ["c.js"], "versioned": ["."]}
    _declare_tests(tmp_cwd, **keys)

    assert projects.javascript_test_dirs() == ["a"]
    assert projects.javascript_integration_dirs() == ["b"]
    assert projects.javascript_test_imports() == ["c.js"]
    assert projects.javascript_versioned() == ["."]


def test_a_test_key_that_is_a_string_names_the_file_and_the_key(tmp_cwd):
    # A string iterated letter by letter would name directories that match nothing, and a test step
    # whose directories match nothing passes.
    (tmp_cwd / "repo-tasks.toml").write_text('[javascript]\ntest-dirs = "tests"\n', encoding="utf-8")

    with pytest.raises(ValueError, match=r"\[javascript\] test-dirs"):
        projects.javascript_test_dirs()


def test_no_declared_tests_is_a_no_op_that_needs_no_node(tmp_cwd, monkeypatch, capsys):
    monkeypatch.setattr(shutil, "which", lambda tool: None)
    c = MockContext(run=True)

    javascript.run_tests.body(c)
    javascript.coverage.body(c)

    c.run.assert_not_called()
    assert "nothing to do" in capsys.readouterr().out


def test_a_declared_directory_with_no_test_files_is_a_no_op_not_a_failure(tmp_cwd, node, capsys):
    (tmp_cwd / "tests").mkdir()
    _declare_tests(tmp_cwd, **{"test-dirs": ["tests"]})
    c = MockContext(run=True)

    javascript.run_tests.body(c)

    c.run.assert_not_called()
    assert "no *.test.js under tests" in capsys.readouterr().out


def test_the_tests_are_named_by_a_glob_per_directory_with_a_timeout_and_the_preloads(tmp_cwd, node, monkeypatch):
    _test_file(tmp_cwd, "tests/unit/a.test.js")
    _test_file(tmp_cwd, "more/b.test.js")
    _test_file(tmp_cwd, "tests/support/fake-home.js")
    _declare_tests(tmp_cwd, **{"test-dirs": ["tests/unit", "more"], "test-import": ["tests/support/fake-home.js"]})
    monkeypatch.setattr(javascript, "junit_times", lambda report: (2, {"a.test.js": 0.5, "b.test.js": 1.5}))
    c = MockContext(run=True)

    javascript.run_tests.body(c)

    [command] = _commands(c)
    assert command.startswith("node --test --test-reporter=spec --test-reporter-destination=stdout ")
    assert "--test-reporter=junit --test-reporter-destination=" in command
    assert "--test-timeout=60000" in command
    # Named, never discovered: a bare `node --test` also runs test/ folders and test-*.js helpers.
    assert '"tests/unit/**/*.test.js" "more/**/*.test.js"' in command
    assert f'--import "{(tmp_cwd / "tests/support/fake-home.js").resolve().as_uri()}"' in command


def test_the_integration_tier_runs_its_own_directories(tmp_cwd, node, monkeypatch):
    _test_file(tmp_cwd, "tests/unit/a.test.js")
    _test_file(tmp_cwd, "tests/integration/b.test.js")
    _declare_tests(tmp_cwd, **{"test-dirs": ["tests/unit"], "integration-dirs": ["tests/integration"]})
    monkeypatch.setattr(javascript, "junit_times", lambda report: (1, {"b.test.js": 0.1}))
    c = MockContext(run=True)

    javascript.run_tests.body(c, tier="integration")

    [command] = _commands(c)
    assert '"tests/integration/**/*.test.js"' in command
    assert "tests/unit" not in command


def test_an_unknown_tier_and_a_declared_directory_that_is_not_a_folder_are_errors(tmp_cwd, node):
    _declare_tests(tmp_cwd, **{"test-dirs": ["nope"]})

    with pytest.raises(Exit, match="unknown tier"):
        javascript.run_tests.body(MockContext(run=True), tier="smoke")
    with pytest.raises(Exit, match="nope, not a folder"):
        javascript.run_tests.body(MockContext(run=True))


def test_a_failing_run_exits_with_nodes_own_code(tmp_cwd, node):
    _test_file(tmp_cwd, "tests/a.test.js")
    _declare_tests(tmp_cwd, **{"test-dirs": ["tests"]})

    with pytest.raises(Exit) as raised:
        javascript.run_tests.body(MockContext(run=Result(exited=1)))

    assert raised.value.code == 1


def test_a_run_that_matched_files_but_ran_no_tests_fails(tmp_cwd, node):
    # `node --test` answers a glob that matches nothing with exit 0 and zero tests, which would make
    # a typo in a directory name a green gate. Here the junit report the mock never wrote is empty.
    _test_file(tmp_cwd, "tests/a.test.js")
    _declare_tests(tmp_cwd, **{"test-dirs": ["tests"]})

    with pytest.raises(Exit, match="ran no tests"):
        javascript.run_tests.body(MockContext(run=True))


def test_the_summary_names_the_slowest_files(tmp_cwd, node, monkeypatch, capsys):
    _test_file(tmp_cwd, "tests/a.test.js")
    _declare_tests(tmp_cwd, **{"test-dirs": ["tests"]})
    times = {"/x/fast.test.js": 0.2, "/x/slow.test.js": 3.14, "/x/mid.test.js": 1.0}
    monkeypatch.setattr(javascript, "junit_times", lambda report: (9, times))

    javascript.run_tests.body(MockContext(run=True), slowest=2)

    assert "9 tests in 3 files; slowest: slow.test.js 3.1s; mid.test.js 1.0s" in capsys.readouterr().out


def test_junit_times_sums_a_files_tests_and_survives_a_missing_report(tmp_path):
    report = tmp_path / "junit.xml"
    report.write_text(
        '<testsuites><testcase name="a" time="0.5" file="x.js"/><testcase name="b" time="0.25" file="x.js"/>'
        '<testcase name="c" time="1.0" file="y.js"/></testsuites>',
        encoding="utf-8",
    )

    assert javascript.junit_times(report) == (3, {"x.js": 0.75, "y.js": 1.0})
    assert javascript.junit_times(tmp_path / "absent.xml") == (0, {})
    report.write_text("not xml", encoding="utf-8")
    assert javascript.junit_times(report) == (0, {})


def test_coverage_uses_nodes_own_and_streams_its_report(tmp_cwd, node):
    _test_file(tmp_cwd, "tests/a.test.js")
    _declare_tests(tmp_cwd, **{"test-dirs": ["tests"]})
    c = MockContext(run=True)

    javascript.coverage.body(c)

    [call] = c.run.call_args_list
    assert call.args[0].startswith("node --test --experimental-test-coverage ")
    assert call.kwargs == {"echo": True, "hide": False}


def _package(
    tmp_cwd: Path,
    root: str,
    *,
    manifest: dict[str, object],
    lock_root: dict[str, object] | None = None,
    **lock_top: object,
) -> Path:
    folder = tmp_cwd / root
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "package.json").write_text(json.dumps(manifest), encoding="utf-8")
    entry = {"name": manifest.get("name"), **(manifest if lock_root is None else lock_root)}
    (folder / "package-lock.json").write_text(
        json.dumps({"lockfileVersion": 3, "packages": {"": entry}, **lock_top}), encoding="utf-8"
    )
    return folder


def test_a_lock_that_matches_its_manifest_has_no_problems(tmp_cwd):
    folder = _package(tmp_cwd, "app", manifest={"name": "app", "devDependencies": {"biome": "2.6.11"}})

    assert javascript.lock_problems(folder) == []


def test_a_dependency_changed_added_or_removed_without_a_re_lock_is_named(tmp_cwd):
    folder = _package(
        tmp_cwd,
        "app",
        manifest={"name": "app", "devDependencies": {"biome": "2.7.0", "added": "1.0.0"}},
        lock_root={"name": "app", "devDependencies": {"biome": "2.6.11", "gone": "3.0.0"}},
    )

    assert javascript.lock_problems(folder) == [
        "devDependencies.added: package.json says 1.0.0, the lock says (absent)",
        "devDependencies.biome: package.json says 2.7.0, the lock says 2.6.11",
        "devDependencies.gone: package.json says (absent), the lock says 3.0.0",
    ]


def test_a_missing_file_or_a_lock_without_a_root_entry_is_reported(tmp_cwd):
    (tmp_cwd / "app").mkdir()
    (tmp_cwd / "app" / "package.json").write_text("{}", encoding="utf-8")
    missing = (tmp_cwd / "app" / "package-lock.json").as_posix()
    assert javascript.lock_problems(tmp_cwd / "app") == [f"{missing} is missing"]

    (tmp_cwd / "app" / "package-lock.json").write_text('{"lockfileVersion": 1}', encoding="utf-8")
    [problem] = javascript.lock_problems(tmp_cwd / "app")
    assert "has no root entry (lockfileVersion 1)" in problem


def test_a_versioned_root_must_carry_the_repos_version_in_all_three_places(tmp_cwd):
    folder = _package(
        tmp_cwd,
        "app",
        manifest={"name": "app", "version": "0.2.0"},
        lock_root={"name": "app", "version": "0.1.0"},
        version="0.2.0",
    )

    assert javascript.lock_problems(folder, version="0.2.0") == [
        "version: the lock root entry says 0.1.0, the repo's version is 0.2.0"
    ]
    assert javascript.lock_problems(folder) == []  # not versioned: only dependencies are compared


def test_lock_check_fails_with_the_fix_and_passes_when_in_sync(tmp_cwd, node, capsys):
    _declare(tmp_cwd, "app")
    _package(tmp_cwd, "app", manifest={"name": "app", "dependencies": {"x": "1"}}, lock_root={"name": "app"})

    with pytest.raises(Exit):
        javascript.lock_check.body(MockContext(run=True))
    out = capsys.readouterr().out
    assert "[javascript.lock-check] app: dependencies.x" in out
    assert "npm install --package-lock-only" in out

    _package(tmp_cwd, "app", manifest={"name": "app", "dependencies": {"x": "1"}})
    javascript.lock_check.body(MockContext(run=True))


def test_lock_check_holds_a_versioned_root_to_the_python_projects_version(tmp_cwd, node, monkeypatch, capsys):
    (tmp_cwd / "repo-tasks.toml").write_text('[javascript]\nroots = ["."]\nversioned = ["."]\n', encoding="utf-8")
    _package(tmp_cwd, ".", manifest={"name": "app", "version": "0.1.0"}, version="0.1.0")
    project = projects.PythonProject(name="app", path=Path(), version="0.2.0rc1")
    monkeypatch.setattr(javascript, "discover_python_projects", lambda c: [project])

    with pytest.raises(Exit):
        javascript.lock_check.body(MockContext(run=True))

    # PEP 440 `0.2.0rc1` is `0.2.0-rc.1` in a package.json: one version, two spellings.
    assert "the repo's version is 0.2.0-rc.1" in capsys.readouterr().out


def test_lock_check_with_no_declared_root_checks_nothing(tmp_cwd, capsys):
    javascript.lock_check.body(MockContext(run=True))

    assert "[quality.lock-check] no JavaScript root declared" in capsys.readouterr().out


def test_audit_asks_the_advisory_database_then_verifies_signatures_per_root(tmp_cwd, node):
    _declare(tmp_cwd, "one", "two")
    _root(tmp_cwd, "one")
    _root(tmp_cwd, "two")
    (tmp_cwd / "one" / "node_modules").mkdir(exist_ok=True)
    (tmp_cwd / "two" / "node_modules").mkdir(exist_ok=True)
    c = MockContext(run=True)

    javascript.audit.body(c)

    assert _commands(c) == ["npm audit --package-lock-only", "npm audit signatures"] * 2


def test_audit_without_an_installed_tree_stops_rather_than_skipping_the_signatures(tmp_cwd, node, capsys):
    _declare(tmp_cwd, "app")
    _root(tmp_cwd, "app", installed=False)
    c = MockContext(run=True)

    with pytest.raises(Exit):
        javascript.audit.body(c)

    assert _commands(c) == ["npm audit --package-lock-only"]
    assert "inv javascript.install" in capsys.readouterr().out


def test_the_new_steps_are_in_the_gate_once_and_published_under_javascript(tmp_cwd):
    assert javascript.run_tests in [step.run for step in quality._CHECKS]
    assert javascript.lock_check in [step.run for step in quality._CHECKS]
    assert javascript.run_tests in [
        step.run for step in quality._CHECKS
    ]  # nothing selects JavaScript tests: all of them run
    assert javascript.audit not in [
        step.run for step in quality._CHECKS
    ]  # its answer moves with the database, not the code
    assert set(javascript.ns.task_names) == {"install", "test", "coverage", "lock-check", "audit"}
