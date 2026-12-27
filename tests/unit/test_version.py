"""Tests for repo_tasks.version: dedicated coverage for _bumpversion_config (the one piece of real
logic — the per-group config bump-my-version actually reads) plus bump's overall command shape,
following test_quality.py's existing MockContext style."""

import sys
import tomllib
from pathlib import Path

import pytest
from invoke import MockContext, Result

from repo_tasks import projects, shell, version

BUMP_COMMAND = f"{shell.quote_program(sys.executable)} -m bumpversion bump"


def _absolute(name: str) -> str:
    """How a file the config names is spelled in it: absolute, since the config is a temporary file and bump-my-version
    1.8 reads a relative name from that file's directory."""
    return Path(name).absolute().as_posix()


def test_bumpversion_config_targets_the_project_pyproject_and_current_version():
    project = projects.PythonProject(name="sample", path=Path(), version="0.1.0")
    config = version._bumpversion_config(project, charts=[], tag=True)  # testing the one piece of real logic directly
    assert 'current_version = "0.1.0"' in config
    assert f'filename = "{_absolute("pyproject.toml")}"' in config
    assert 'tag_name = "v{new_version}"' in config
    assert "Chart.yaml" not in config


def test_bumpversion_config_omits_tag_when_tag_is_false():
    project = projects.PythonProject(name="sample", path=Path(), version="0.1.0")
    config = version._bumpversion_config(project, charts=[], tag=False)
    assert "tag = false" in config
    assert "tag_name" not in config


def test_bumpversion_config_bumps_chart_version_and_quoted_app_version():
    project = projects.PythonProject(name="sample", path=Path(), version="0.1.0")
    chart = projects.HelmChart(name="sample-chart", path=Path("chart"), registry=None, group="sample")
    config = version._bumpversion_config(project, charts=[chart], tag=True)
    assert config.count(f'filename = "{_absolute("chart/Chart.yaml")}"') == 2
    assert "search = 'version: {current_version}'" in config
    assert "search = 'appVersion: \"{current_version}\"'" in config


def test_bumpversion_config_without_a_lock_never_mentions_uv():
    project = projects.PythonProject(name="sample", path=Path(), version="0.1.0")
    config = version._bumpversion_config(project, charts=[], tag=True)
    assert "uv.lock" not in config
    assert "pre_commit_hooks" not in config


def test_bumpversion_config_rewrites_the_lock_anchored_on_the_project_name_and_checks_it():
    # uv.lock spells this project's version exactly like every dependency's, so the search is
    # anchored on the `name = ...` line uv writes immediately before it — and `uv lock --check`
    # runs before the commit so a misfire fails the bump rather than shipping a stale lock.
    project = projects.PythonProject(name="sample", path=Path(), version="0.1.0")
    config = version._bumpversion_config(project, charts=[], tag=True, lock_path=Path("uv.lock"))
    assert f'filename = "{_absolute("uv.lock")}"' in config
    assert 'search = "name = \\"sample\\"\\nversion = \\"{current_version}\\""' in config
    assert 'replace = "name = \\"sample\\"\\nversion = \\"{new_version}\\""' in config
    assert 'pre_commit_hooks = ["uv lock --check"]' in config
    # The generated file is TOML bump-my-version has to parse: the `\n` must survive as a real
    # newline, which only a basic (double-quoted) string gives.
    files: list[dict[str, str]] = tomllib.loads(config)["tool"]["bumpversion"]["files"]  # pyright: ignore[reportAny]
    lock_entry = next(f for f in files if f["filename"] == _absolute("uv.lock"))
    assert lock_entry["search"] == 'name = "sample"\nversion = "{current_version}"'


def test_bump_passes_the_root_lock_only_when_it_exists(c, tmp_cwd, monkeypatch):
    seen = {}

    original_config = version._bumpversion_config

    def _capture(project, charts, tag, lock_path=None, new=None):
        seen["lock_path"] = lock_path
        return original_config(project, charts, tag, lock_path=lock_path, new=new)

    monkeypatch.setattr(version, "_bumpversion_config", _capture)
    monkeypatch.setattr(version, "discover_helm_charts", lambda c: [])
    project = projects.PythonProject(name="sample", path=Path("svc"), version="0.1.0")
    monkeypatch.setattr(version, "discover_python_projects", lambda c: [project])

    version.bump.body(c, part="patch")
    assert seen["lock_path"] is None

    # The workspace root's lock, never one under the member's own path.
    (tmp_cwd / "uv.lock").write_text("", encoding="utf-8")
    version.bump.body(c, part="patch")
    assert seen["lock_path"] == Path("uv.lock")


def test_bump_includes_only_charts_sharing_the_bumped_group(c, monkeypatch):
    charts = [
        projects.HelmChart(name="repo-tasks-chart", path=Path("chart"), registry=None, group="repo-tasks"),
        projects.HelmChart(name="other-chart", path=Path("other"), registry=None, group="other"),
    ]
    monkeypatch.setattr(version, "discover_helm_charts", lambda c: charts)
    seen = {}

    original_config = version._bumpversion_config

    def _capture(project, charts, tag, lock_path=None, new=None):
        seen["charts"] = charts
        return original_config(project, charts, tag, lock_path=lock_path, new=new)

    monkeypatch.setattr(version, "_bumpversion_config", _capture)
    version.bump.body(c, part="minor")
    assert [chart.name for chart in seen["charts"]] == ["repo-tasks-chart"]


def test_bump_invokes_bumpversion_with_a_generated_config_file_and_returns_new_version(c):
    result = version.bump.body(c, part="minor")

    call_args = c.run.call_args_list[0]
    command = call_args[0][0]
    assert command.startswith(f"{BUMP_COMMAND} minor --config-file ")
    assert call_args[1] == {"echo": True}

    config_path = Path(command.removeprefix(f"{BUMP_COMMAND} minor --config-file "))
    assert not config_path.exists()  # cleaned up after the run

    # `_bump` returns the version re-read from disk after the run, and MockContext never really runs
    # bump-my-version — so the assertion is "it reports what the file says", not any literal. That
    # read goes through `discover_python_projects` rather than `_resolve_project`, so the
    # `pinned_version` fixture deliberately does not reach it.
    assert result == projects.discover_python_projects(c)[0].version


def test_bump_raises_for_an_unknown_group(c):
    with pytest.raises(ValueError, match="no-such-project"):
        version.bump.body(c, part="minor", group="no-such-project")


def test_current_version_reads_the_resolved_projects_version(c):
    assert version.current_version(c) == "0.1.0"


def test_current_version_raises_for_an_unknown_group(c):
    with pytest.raises(ValueError, match="no-such-project"):
        version.current_version(c, group="no-such-project")


def test_current_version_raises_clearly_with_no_python_project(c, tmp_cwd):
    # A Dockerfile-only repo reaches this through docker.build's default tag — a ValueError that
    # names the cause, never an IndexError out of `[0]` or a FileNotFoundError from discovery.
    with pytest.raises(ValueError, match="no python project found"):
        version.current_version(c)


@pytest.mark.parametrize(
    ("current", "part", "rc", "expected"),
    [
        # major/minor/patch land on rc1 — bump-my-version's own arithmetic once pre_l exists —
        # unless the caller asks for the final outright (a hotfix), which _bump states as
        # --new-version. tests/integration pins every row here against `show --increment`.
        ("1.2.3", "major", True, "2.0.0rc1"),
        ("1.2.3", "minor", True, "1.3.0rc1"),
        ("1.2.3", "patch", True, "1.2.4rc1"),
        ("1.2.3", "major", False, "2.0.0"),
        ("1.2.3", "minor", False, "1.3.0"),
        ("1.2.3", "patch", False, "1.2.4"),
        ("1.3.0rc2", "minor", True, "1.4.0rc1"),
        ("1.3.0rc1", "rc", True, "1.3.0rc2"),
        ("1.3.0rc9", "rc", True, "1.3.0rc10"),
        ("1.3.0rc3", "final", True, "1.3.0"),
    ],
)
def test_next_version_transitions(current, part, rc, expected):
    assert version.next_version(current, part, rc=rc) == expected


@pytest.mark.parametrize(
    ("current", "part", "match"),
    [
        ("1.2.3", "bogus", "bogus"),
        ("1.2.3", "rc", "final version"),
        ("1.2.3", "final", "already final"),
        ("1.2.4.dev5+gabc1234", "patch", "dev build"),
    ],
)
def test_next_version_refuses_impossible_transitions(current, part, match):
    with pytest.raises(ValueError, match=match):
        version.next_version(current, part)


# ---------------------------------------------------------------------------
# Version — parts in, one spelling per artifact kind out
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("pep440", "semver"),
    [
        ("1.2.3", "1.2.3"),
        ("1.2.3rc1", "1.2.3-rc.1"),
        ("1.2.4.dev5+gabc1234", "1.2.4-dev.5.gabc1234"),
        ("1.3.0rc2.dev1+g81b8701", "1.3.0-rc.2.dev.1.g81b8701"),
        ("1.4.0.dev0", "1.4.0-dev.0"),
    ],
)
def test_version_round_trips_pep440_and_spells_semver(pep440, semver):
    v = version.Version.parse(pep440)
    assert v.pep440() == pep440
    assert v.semver() == semver
    assert version.semver(pep440) == semver


@pytest.mark.parametrize("text", ["1.2", "1.2.3a1", "1.2.3b2", "1.2.3.post1", "1!1.2.3", "1.2.3+local", "v1.2.3"])
def test_version_rejects_shapes_this_package_never_writes(text):
    with pytest.raises(ValueError, match="unsupported version"):
        version.Version.parse(text)


def test_version_is_final_only_without_rc_or_dev():
    assert version.Version.parse("1.2.3").is_final
    assert not version.Version.parse("1.2.3rc1").is_final
    assert not version.Version.parse("1.2.4.dev1+gabc1234").is_final


# ---------------------------------------------------------------------------
# bump — the rc cycle and the straight-to-final hotfix path
# ---------------------------------------------------------------------------


def test_bumpversion_config_declares_the_rc_scheme():
    project = projects.PythonProject(name="sample", path=Path(), version="0.1.0")
    chart = projects.HelmChart(name="sample-chart", path=Path("chart"), registry=None, group="sample")
    config = version._bumpversion_config(project, charts=[chart], tag=True)
    data = tomllib.loads(config)["tool"]["bumpversion"]  # pyright: ignore[reportAny]
    assert data["parts"]["pre_l"] == {"values": ["rc", "final"], "optional_value": "final"}
    assert data["parts"]["pre_n"] == {"first_value": "1"}
    assert data["parts"]["dev_l"] == {"values": ["final", "dev"], "optional_value": "final"}
    assert data["parts"]["dev_n"] == {"first_value": "0"}
    assert data["serialize"] == [
        "{major}.{minor}.{patch}{pre_l}{pre_n}",
        "{major}.{minor}.{patch}.{dev_l}{dev_n}",
        "{major}.{minor}.{patch}",
    ]
    files: list[dict[str, object]] = data["files"]  # pyright: ignore[reportAny]
    # Only the chart entries spell the version as SemVer; pyproject.toml inherits the global.
    semver_forms = [
        "{major}.{minor}.{patch}-{pre_l}.{pre_n}",
        "{major}.{minor}.{patch}-{dev_l}.{dev_n}",
        "{major}.{minor}.{patch}",
    ]
    assert [f.get("serialize") for f in files] == [None, semver_forms, semver_forms]


@pytest.mark.parametrize(
    ("part", "rc", "expected_tail"),
    [
        ("minor", True, "bump minor --config-file "),
        ("rc", True, "bump pre_n --config-file "),
        ("final", True, "bump pre_l --config-file "),
    ],
)
def test_bump_maps_parts_onto_bumpversion_components(c, part, rc, expected_tail):
    version.bump.body(c, part=part, rc=rc)
    command = c.run.call_args_list[0][0][0]
    assert command.startswith(f"{BUMP_COMMAND.removesuffix(' bump')} {expected_tail}")
    assert "--new-version" not in command


def test_bump_states_the_final_version_outright_when_rc_is_off(c):
    # bump-my-version's own arithmetic can only land on rc1; the hotfix path names the final.
    version.bump.body(c, part="patch", rc=False)
    command = c.run.call_args_list[0][0][0]
    assert command.startswith(f"{BUMP_COMMAND} patch --config-file ")
    assert command.endswith(" --new-version 0.1.1")


def test_bump_raises_for_an_unknown_part(c):
    with pytest.raises(ValueError, match="bogus"):
        version.bump.body(c, part="bogus")
    c.run.assert_not_called()


# ---------------------------------------------------------------------------
# set_dev — the working-tree rewrite behind every --dev flag
# ---------------------------------------------------------------------------


_DEV_LOCK = '[[package]]\nname = "sample"\nversion = "1.0.0"\n\n[[package]]\nname = "dep"\nversion = "1.0.0"\n'
_DEV_CHART = 'apiVersion: v2\nname: sample\nversion: 1.0.0\nappVersion: "1.0.0"\n'


def _dev_tree(tmp_cwd: Path, chart: bool = True):
    (tmp_cwd / "pyproject.toml").write_text('[project]\nname = "sample"\nversion = "1.0.0"\n', encoding="utf-8")
    (tmp_cwd / "uv.lock").write_text(_DEV_LOCK, encoding="utf-8")
    if chart:
        (tmp_cwd / "chart").mkdir()
        (tmp_cwd / "chart" / "Chart.yaml").write_text(_DEV_CHART, encoding="utf-8")


_GIT_STATUS = "git status --porcelain"


def _dev_context(dirty: str = "") -> MockContext:
    """A context whose only command is the clean-tree check `set_dev` makes.

    The check used to go through `subprocess.run`, so these tests had to monkeypatch that for the
    whole process to answer it; it goes through `c.run` now, so the answer comes from the same
    MockContext every other test in this file already uses."""
    return MockContext(run={_GIT_STATUS: Result(stdout=dirty, exited=0)})


def _stub_dev(monkeypatch, dirty: str = ""):
    monkeypatch.setattr(version, "_dev_version", lambda **_: version.Version.parse("1.0.1.dev3+gabc1234"))
    project = projects.PythonProject(name="sample", path=Path(), version="1.0.0")
    monkeypatch.setattr(version, "discover_python_projects", lambda c: [project])


def test_set_dev_rewrites_every_file_in_the_group_without_committing(tmp_cwd, monkeypatch, capsys):
    c = _dev_context()
    _dev_tree(tmp_cwd)
    _stub_dev(monkeypatch)
    chart = projects.HelmChart(name="sample", path=Path("chart"), registry=None, group="sample")
    monkeypatch.setattr(version, "discover_helm_charts", lambda c: [chart])

    assert version.set_dev.body(c) == "1.0.1.dev3+gabc1234"

    assert 'version = "1.0.1.dev3+gabc1234"' in (tmp_cwd / "pyproject.toml").read_text(encoding="utf-8")
    lock = (tmp_cwd / "uv.lock").read_text(encoding="utf-8")
    assert 'name = "sample"\nversion = "1.0.1.dev3+gabc1234"' in lock
    assert 'name = "dep"\nversion = "1.0.0"' in lock  # the anchor kept the dependency alone
    chart_text = (tmp_cwd / "chart" / "Chart.yaml").read_text(encoding="utf-8")
    assert "version: 1.0.1-dev.3.gabc1234" in chart_text
    assert 'appVersion: "1.0.1-dev.3.gabc1234"' in chart_text
    # The clean-tree check and nothing else: no bump-my-version, no commit. Asserted as the whole
    # call list rather than as "not called", which stopped being true when the check moved onto
    # `c.run` and would otherwise have been weakened to nothing.
    assert [call[0][0] for call in c.run.call_args_list] == [_GIT_STATUS]
    assert "git restore pyproject.toml uv.lock chart/Chart.yaml chart/Chart.yaml" in capsys.readouterr().out


def test_set_dev_refuses_a_dirty_tree(tmp_cwd, monkeypatch):
    c = _dev_context(dirty=" M pyproject.toml\n")
    _dev_tree(tmp_cwd)
    _stub_dev(monkeypatch)
    monkeypatch.setattr(version, "discover_helm_charts", lambda c: [])
    with pytest.raises(ValueError, match="dirty"):
        version.set_dev.body(c)
    assert 'version = "1.0.0"' in (tmp_cwd / "pyproject.toml").read_text(encoding="utf-8")


def test_set_dev_fails_loudly_when_a_search_string_is_absent(tmp_cwd, monkeypatch):
    c = _dev_context()
    _dev_tree(tmp_cwd)
    (tmp_cwd / "chart" / "Chart.yaml").write_text(
        "apiVersion: v2\nname: sample\nversion: 1.0.0\nappVersion: 1.0.0\n", encoding="utf-8"
    )
    _stub_dev(monkeypatch)
    chart = projects.HelmChart(name="sample", path=Path("chart"), registry=None, group="sample")
    monkeypatch.setattr(version, "discover_helm_charts", lambda c: [chart])
    with pytest.raises(ValueError, match="did not find"):
        version.set_dev.body(c)


def test_a_versioned_javascript_root_moves_with_the_bump_through_npm_and_is_staged(tmp_cwd):
    declaration = '[javascript]\nroots = ["."]\nversioned = [".", "site"]\n'
    (tmp_cwd / "repo-tasks.toml").write_text(declaration, encoding="utf-8")
    project = projects.PythonProject(name="sample", path=Path(), version="0.1.0")
    new = version.Version.parse("0.2.0rc1")

    config = version._bumpversion_config(project, charts=[], tag=True, lock_path=Path("uv.lock"), new=new)

    hooks = tomllib.loads(config)["tool"]["bumpversion"]["pre_commit_hooks"]
    assert hooks == [
        "uv lock --check",
        version._python_command("-m", "repo_tasks.npm_version", ".", "0.2.0-rc.1"),
        version._python_command("-m", "repo_tasks.npm_version", "site", "0.2.0-rc.1"),
    ]
    assert "allow_shell_hooks" not in config  # nothing in them needs a shell
    # Not text entries: a search for `"version": "X"` in a lock also matches every dependency at X.
    assert "package.json" not in [f["filename"] for f in tomllib.loads(config)["tool"]["bumpversion"]["files"]]


def test_a_repo_with_no_versioned_root_gets_the_same_hooks_as_before(tmp_cwd):
    project = projects.PythonProject(name="sample", path=Path(), version="0.1.0")

    new = version.Version(0, 2, 0)
    config = version._bumpversion_config(project, charts=[], tag=True, lock_path=Path("uv.lock"), new=new)

    assert tomllib.loads(config)["tool"]["bumpversion"]["pre_commit_hooks"] == ["uv lock --check"]


def test_bump_hands_the_hooks_the_version_it_will_produce(tmp_cwd, monkeypatch, c):
    (tmp_cwd / "repo-tasks.toml").write_text('[javascript]\nroots = ["."]\nversioned = ["."]\n', encoding="utf-8")
    seen = {}
    original = version._bumpversion_config

    def _capture(project, charts, tag, lock_path=None, new=None):
        seen["new"] = new
        return original(project, charts, tag, lock_path=lock_path, new=new)

    monkeypatch.setattr(version, "_bumpversion_config", _capture)
    monkeypatch.setattr(version, "discover_helm_charts", lambda c: [])
    sample = projects.PythonProject("sample", Path(), "0.1.0")
    monkeypatch.setattr(version, "discover_python_projects", lambda c: [sample])

    version.bump.body(c, part="minor")
    assert seen["new"] == version.Version(0, 2, 0, rc=1)

    version.bump.body(c, part="patch", rc=False)
    assert seen["new"] == version.Version(0, 1, 1)


def test_an_interpreter_path_with_shell_syntax_turns_shell_hooks_on_for_that_bump_only(tmp_cwd, monkeypatch):
    # `C:\Program Files (x86)\...` has a `(`, which bump-my-version refuses in an argv hook.
    (tmp_cwd / "repo-tasks.toml").write_text('[javascript]\nroots = ["."]\nversioned = ["."]\n', encoding="utf-8")
    project = projects.PythonProject(name="sample", path=Path(), version="0.1.0")
    monkeypatch.setattr(version.sys, "executable", "/opt/py (x86)/python")

    config = version._bumpversion_config(project, charts=[], tag=True, new=version.Version(0, 2, 0))

    assert tomllib.loads(config)["tool"]["bumpversion"]["allow_shell_hooks"] is True
    assert "allow_shell_hooks" not in version._bumpversion_config(project, charts=[], tag=True)


# ---------------------------------------------------------------------------
# The development line: an ordering, "the later of two", and the version after a release
# ---------------------------------------------------------------------------

_ORDERED = [
    "0.9.9",
    "1.0.0.dev0",
    "1.0.0.dev7",
    "1.0.0rc1.dev0",
    "1.0.0rc1.dev3+gabc1234",
    "1.0.0rc1",
    "1.0.0rc2",
    "1.0.0rc10",
    "1.0.0",
    "1.0.1.dev0",
    "1.0.1",
    "1.1.0.dev0",
    "1.1.0",
    "1.10.0",
    "2.0.0.dev0",
    "2.0.0",
]


def test_versions_sort_in_the_order_given():
    keys = [version.Version.parse(v).key() for v in _ORDERED]
    assert keys == sorted(keys)
    assert len(set(keys)) == len(keys)


def test_the_order_agrees_with_pep_440_for_every_pair():
    """The sort key is hand-written, so it is checked against the specification's own implementation
    rather than against itself: any pair this package could write must order the way `packaging` does."""
    packaging_version = pytest.importorskip("packaging.version")
    for a in _ORDERED:
        for b in _ORDERED:
            ours = (version.Version.parse(a).key() > version.Version.parse(b).key()) - (
                version.Version.parse(a).key() < version.Version.parse(b).key()
            )
            theirs = (packaging_version.Version(a) > packaging_version.Version(b)) - (
                packaging_version.Version(a) < packaging_version.Version(b)
            )
            assert ours == theirs, f"{a} vs {b}"


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [
        ("1.4.0.dev0", "1.3.1", "1.4.0.dev0"),  # a hotfix merged into develop does not take its version
        ("1.3.1", "1.4.0.dev0", "1.4.0.dev0"),
        ("1.4.0rc2", "1.3.1", "1.4.0rc2"),  # a hotfix merged into an open release does not either
        ("1.4.0", "1.4.0rc3", "1.4.0"),
        ("1.4.0.dev0", "1.4.0.dev0", "1.4.0.dev0"),
    ],
)
def test_the_later_of_two_versions_settles_a_conflict(first, second, expected):
    assert version.later(first, second) == expected


@pytest.mark.parametrize(
    ("released", "expected"),
    [("1.2.3", "1.3.0.dev0"), ("1.3.0", "1.4.0.dev0"), ("2.0.0", "2.1.0.dev0"), ("0.14.0", "0.15.0.dev0")],
)
def test_the_development_line_follows_a_release_at_the_next_minor(released, expected):
    assert version.next_development(released) == expected
    assert version.Version.parse(expected).is_development
    assert version.Version.parse(expected).key() > version.Version.parse(released).key()


@pytest.mark.parametrize(
    ("released", "expected"), [("0.0.2", "0.0.3.dev0"), ("0.1.0", "0.1.1.dev0"), ("1.2.9", "1.2.10.dev0")]
)
def test_the_development_line_can_follow_a_release_at_the_next_patch(released, expected):
    assert version.next_development(released, "patch") == expected


@pytest.mark.parametrize("not_a_release", ["1.4.0rc1", "1.4.0.dev0", "1.4.1.dev3+gabc1234"])
def test_only_a_final_version_has_a_development_line_after_it(not_a_release):
    with pytest.raises(ValueError, match="not a final version"):
        version.next_development(not_a_release)


def test_a_development_build_is_not_a_development_line_version():
    assert version.Version.parse("1.4.0.dev0").is_development
    assert not version.Version.parse("1.4.0.dev0+gabc1234").is_development
    assert not version.Version.parse("1.4.0rc1.dev0").is_development
    assert not version.Version.parse("1.4.0").is_development


def test_set_version_states_the_version_outright_in_one_bump(c):
    version.set_version(c, "1.1.0.dev0")
    command = c.run.call_args_list[0][0][0]
    assert command.startswith(f"{BUMP_COMMAND} patch --config-file ")
    assert command.endswith(" --new-version 1.1.0.dev0")


@pytest.mark.parametrize("bad", ["1.1.0.dev3+gabc1234", "1.1.0rc1.dev0", "1.1"])
def test_set_version_refuses_what_is_not_a_committed_version(c, bad):
    with pytest.raises(ValueError, match=r"not a committed version|unsupported version"):
        version.set_version(c, bad)
    c.run.assert_not_called()


def test_set_version_refuses_to_write_the_version_that_is_already_there(c):
    with pytest.raises(ValueError, match="already"):
        version.set_version(c, "0.1.0")
    c.run.assert_not_called()
