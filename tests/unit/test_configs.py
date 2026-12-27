"""Tests for repo_tasks.configs: real filesystem materialization/diff against tmp_path (the
installed-package source, exercised via the default no-source-override path) plus the
--source local: override, which is also what the two-primitive authoring workflow
(configs.pull --source local:<path>, then configs-promote) actually relies on."""

import re
import shutil
import tomllib
from pathlib import Path
from typing import cast

import pytest
from invoke import Exit, MockContext, Result

from repo_tasks import configs


@pytest.fixture(autouse=True)
def _nothing_warned_yet() -> None:
    configs._warned_tools.clear()


_MINIMAL_PYPROJECT = '[project]\nname = "x"\nversion = "0.1.0"\n\n[dependency-groups]\n'


def test_pull_materializes_every_underived_file_verbatim_from_installed_package(c, tmp_cwd):
    configs.pull.body(c, source=None)
    # Verbatim for everything `_derive_for_project` does not touch, pyrightconfig.json's `include`
    # among it: that used to be filtered per consumer to the entries that existed (a literal path
    # that doesn't exist is a hard basedpyright error), which made root and package diverge and let
    # `configs.promote` ship the narrowed list back as canonical. The shipped globs tolerate
    # absence, so nothing about `include` is resolved any more.
    for name in configs._CONFIG_FILES:
        pulled = (tmp_cwd / name).read_text(encoding="utf-8")
        canonical = (configs._source_dir(None) / name).read_text(encoding="utf-8")
        assert pulled == configs._derive_for_project(name, canonical, tmp_cwd)
        if name not in {"pyrightconfig.json", "pytest.ini"}:
            assert pulled == canonical


def test_pull_derives_python_version_from_the_consumers_requires_python(c, tmp_cwd, write_pyproject):
    write_pyproject(tmp_cwd, version=None, requires_python=">=3.13")
    configs.pull.body(c, source=None)
    assert '"pythonVersion": "3.13",' in (tmp_cwd / "pyrightconfig.json").read_text(encoding="utf-8")


def test_pull_omits_python_version_entirely_when_the_consumer_declares_no_floor(c, tmp_cwd, write_pyproject):
    # Not "fall back to repo-tasks' own floor": that is the failure the shipped ruff.toml's
    # `target-version` pin was deleted for — a floor nobody in that project chose. With the key
    # absent basedpyright infers the interpreter it finds, which is what it did before this
    # derivation existed, and a package with no `requires-python` is broken independently of us.
    write_pyproject(tmp_cwd, version=None)
    configs.pull.body(c, source=None)
    text = (tmp_cwd / "pyrightconfig.json").read_text(encoding="utf-8")
    assert "pythonVersion" not in text
    # The removal must not strand a comma or leave the JSON otherwise unparseable.
    assert '"typeCheckingMode": "recommended",\n' in text


def _lock(tmp_cwd: Path, *extra: str, dependencies: str = 'dependencies = [{ name = "anyio" }]') -> None:
    """A `uv.lock` whose own project depends on AnyIO."""
    root = f'[[package]]\nname = "x"\nsource = {{ virtual = "." }}\n{dependencies}\n'
    packages = "".join(f'[[package]]\nname = "{name}"\n' for name in ("anyio", *extra))
    (tmp_cwd / "uv.lock").write_text(root + packages, encoding="utf-8")


def test_pull_emits_anyio_mode_only_when_the_consumers_lock_resolves_anyio(c, tmp_cwd):
    _lock(tmp_cwd)
    configs.pull.body(c, source=None)
    assert "anyio_mode = auto" in (tmp_cwd / "pytest.ini").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("uv_table", "expected"),
    [
        ("", False),
        ('[tool.uv]\ndefault-groups = ["dev", "art"]\n', True),
        ('[tool.uv]\ndefault-groups = "all"\n', True),
    ],
)
def test_anyio_behind_a_group_nobody_syncs_does_not_count(c, tmp_cwd, write_pyproject, uv_table, expected):
    write_pyproject(tmp_cwd, version=None)
    with (tmp_cwd / "pyproject.toml").open("a", encoding="utf-8") as handle:
        _ = handle.write(uv_table)
    (tmp_cwd / "uv.lock").write_text(
        '[[package]]\nname = "x"\nsource = { virtual = "." }\n'
        '[package.dev-dependencies]\ndev = []\nart = [{ name = "anyio" }]\n'
        '[[package]]\nname = "anyio"\n',
        encoding="utf-8",
    )
    configs.pull.body(c, source=None)
    assert ("anyio_mode = auto" in (tmp_cwd / "pytest.ini").read_text(encoding="utf-8")) is expected


def test_the_shipped_type_checker_reads_a_src_project_from_its_source(c, tmp_cwd):
    # With `extraPaths` set, basedpyright stops adding `src` itself and reads the installed copy.
    configs.pull.body(c, source=None)
    assert '"extraPaths": [".", "src"],' in (tmp_cwd / "pyrightconfig.json").read_text(encoding="utf-8")


def test_pull_drops_anyio_mode_when_the_consumer_has_no_lock(c, tmp_cwd):
    # The shipped `addopts` carries --strict-config, so an unrecognised key is exit 4 with no test
    # executed rather than a warning — this is the branch that keeps a global-uv-tool consumer's
    # suite runnable at all.
    configs.pull.body(c, source=None)
    text = (tmp_cwd / "pytest.ini").read_text(encoding="utf-8")
    assert "anyio_mode" not in text
    assert "addopts = -ra --strict-markers --strict-config\n" in text


def test_project_resolves_anyio_is_not_fooled_by_a_prefixed_package_name(tmp_cwd):
    (tmp_cwd / "uv.lock").write_text('[[package]]\nname = "anyio-extras"\nversion = "1.0"\n', encoding="utf-8")
    assert configs._project_resolves_anyio(tmp_cwd) is False


def test_restore_derived_lines_keeps_the_packages_own_python_version():
    # The promote guard. A root copy pulled in a repo whose floor is 3.13 must not carry that 3.13
    # back into the packaged placeholder every consumer then derives from.
    package = '{\n  "pythonVersion": "3.11",\n  "reportAny": "error"\n}\n'
    root = '{\n  "pythonVersion": "3.13",\n  "reportAny": "warning"\n}\n'
    restored = configs.restore_derived_lines(root, package)
    assert restored == '{\n  "pythonVersion": "3.11",\n  "reportAny": "warning"\n}\n'


def test_restore_derived_lines_refuses_when_one_side_lacks_the_line_entirely():
    # Presence differing means the promoting repo declares no floor while the package does; nothing
    # here knows where in the file the missing line belongs, so the caller has to refuse.
    root = '{\n  "reportAny": "error"\n}\n'
    package = '{\n  "pythonVersion": "3.11",\n  "reportAny": "error"\n}\n'
    assert configs.restore_derived_lines(root, package) is None


def test_restore_derived_lines_leaves_an_underived_file_untouched():
    text = "line-length = 120\n"
    assert configs.restore_derived_lines(text, "line-length = 100\n") == text


def test_shipped_pyright_include_entries_tolerate_absence():
    # Every entry must be a glob in its last segment — `tests*`, not `tests` or `tests/**`: only
    # that shape exits 0 when nothing matches (measured against basedpyright 1.39.10), and it is
    # the entire reason pull can be verbatim. A literal entry would exit 3 in any consumer that
    # lacks the path.
    text = (configs._source_dir(None) / "pyrightconfig.json").read_text(encoding="utf-8")
    include = re.search(r'"include":\s*\[([^\]]*)\]', text)
    assert include is not None
    entries: list[str] = re.findall(r'"([^"]+)"', include.group(1))
    assert entries
    for entry in entries:
        # Split, not one composite assertion: the two halves fail for different reasons — a literal
        # entry (exit 3 where the path is absent) versus a nested one (the glob stops anchoring) —
        # and a combined assert reports neither.
        assert entry.endswith("*"), entry
        assert "/" not in entry, entry


def test_the_derivation_can_find_the_shipped_include_line():
    """The guard that keeps `extra-include` from silently doing nothing: `_extend_include` edits the
    line only if `_INCLUDE_RE` matches it, so a reformatted shipped file would pull unchanged."""
    text = (configs._source_dir(None) / "pyrightconfig.json").read_text(encoding="utf-8")
    assert configs.include_entries(text) == ["src*", "tests*", "tasks*"]


def test_pull_appends_declared_extra_include_entries(c, tmp_cwd):
    (tmp_cwd / "repo-tasks.toml").write_text('[pyright]\nextra-include = ["template*"]\n', encoding="utf-8")
    configs.pull.body(c, source=None)
    text = (tmp_cwd / "pyrightconfig.json").read_text(encoding="utf-8")
    assert '"include": ["src*", "tests*", "tasks*", "template*"],\n' in text
    assert configs.include_entries(text) == ["src*", "tests*", "tasks*", "template*"]


def test_pull_leaves_include_byte_identical_without_a_declaration(c, tmp_cwd):
    configs.pull.body(c, source=None)
    assert '"include": ["src*", "tests*", "tasks*"],\n' in (tmp_cwd / "pyrightconfig.json").read_text(encoding="utf-8")


def test_restore_derived_lines_keeps_the_packages_own_include():
    """The promote guard for the new derived line: a repo declaring extra trees must not ship them
    back as every consumer's `include`, the bug that made `include` verbatim in the first place."""
    package = '{\n  "include": ["src*", "tests*"],\n  "reportAny": "error"\n}\n'
    root = '{\n  "include": ["src*", "tests*", "template*"],\n  "reportAny": "warning"\n}\n'
    restored = configs.restore_derived_lines(root, package)
    assert restored == '{\n  "include": ["src*", "tests*"],\n  "reportAny": "warning"\n}\n'


def _include_repo(tmp_cwd: Path, include: str, toml: str, *files: str) -> MockContext:
    (tmp_cwd / "pyrightconfig.json").write_text(f'{{\n  "include": [{include}],\n}}\n', encoding="utf-8")
    if toml:
        (tmp_cwd / "repo-tasks.toml").write_text(toml, encoding="utf-8")
    listing = "".join(f"{file}\n" for file in files)
    return MockContext(
        run={'git ls-files --cached --others --exclude-standard -- "*.py"': Result(stdout=listing, exited=0)}
    )


def test_check_include_passes_when_every_tree_is_covered(tmp_cwd, capsys):
    c = _include_repo(tmp_cwd, '"src*", "tests*", "tasks*"', "", "src/pkg/a.py", "tests/test_a.py", "tasks.py")
    configs.check_include.body(c)
    assert "every other tracked .py is covered" in capsys.readouterr().out


def test_check_include_names_an_uncovered_tree_and_the_line_that_fixes_it(tmp_cwd, capsys):
    c = _include_repo(tmp_cwd, '"src*", "tests*"', "", "src/a.py", "template/tasks.py", "template/conftest.py")
    with pytest.raises(Exit):
        configs.check_include.body(c)
    out = capsys.readouterr().out
    assert "template: 2 tracked .py file(s), never checked" in out
    assert '[pyright] extra-include = ["template*"]' in out
    # And the opt-out, since a probe script under plans/ is the other common finding.
    assert '[pyright] unchecked = ["template*"]' in out
    assert "inv configs.pull" in out


def test_check_include_says_when_a_declared_tree_is_not_pulled_yet(tmp_cwd, capsys):
    """It reads the file in effect, so the pending state is visible rather than reported as a gap
    the user has already declared."""
    c = _include_repo(tmp_cwd, '"src*"', '[pyright]\nextra-include = ["template*"]\n', "template/tasks.py")
    with pytest.raises(Exit):
        configs.check_include.body(c)
    out = capsys.readouterr().out
    assert "declared in repo-tasks.toml but not pulled yet" in out
    assert "extra-include = [" not in out  # nothing new to declare


def test_check_include_does_not_fail_on_a_tree_left_unchecked_by_declaration(tmp_cwd, capsys):
    c = _include_repo(tmp_cwd, '"src*"', '[pyright]\nunchecked = ["plans*"]\n', "src/a.py", "plans/probe/x.py")
    configs.check_include.body(c)
    assert "plans: 1 tracked .py file(s), unchecked by declaration" in capsys.readouterr().out


def test_check_include_noops_without_a_pyrightconfig(tmp_cwd, capsys):
    configs.check_include.body(MockContext())
    assert "no pyrightconfig.json" in capsys.readouterr().out


def _drifted_names() -> list[str]:
    return [name for name, _current, _pulled in configs.drifted_config_files(None)]


def test_pull_in_an_empty_repo_writes_the_bases_and_the_stubs_that_extend_them(c, tmp_cwd):
    configs.pull.body(c, source=None)

    for name in ("ruff-base.toml", "dprint-base.json", "pyrefly-base.toml"):
        assert (tmp_cwd / ".repo-tasks" / name).read_text(encoding="utf-8") == (
            configs._source_dir(None) / name
        ).read_text(encoding="utf-8")
    assert 'extend = ".repo-tasks/ruff-base.toml"' in (tmp_cwd / "ruff.toml").read_text(encoding="utf-8")
    assert '"extends": ".repo-tasks/dprint-base.json"' in (tmp_cwd / "dprint.json").read_text(encoding="utf-8")
    # None of the old root copies: those would be a second file to keep in step with the base.
    assert not (tmp_cwd / "pyrefly-base.toml").exists()
    assert not (tmp_cwd / "biome-base.json").exists()


def test_pull_never_writes_a_pyrefly_toml_because_having_one_is_what_adopts_pyrefly(c, tmp_cwd):
    configs.pull.body(c, source=None)

    assert not (tmp_cwd / "pyrefly.toml").exists()
    assert (tmp_cwd / ".repo-tasks" / "pyrefly-base.toml").is_file()


@pytest.mark.parametrize("name", ["ruff.toml", "dprint.json", "pyrefly.toml"])
def test_pull_never_changes_a_root_file_the_repo_owns(c, tmp_cwd, name):
    (tmp_cwd / name).write_text("# mine\n", encoding="utf-8")

    configs.pull.body(c, source=None)

    assert (tmp_cwd / name).read_text(encoding="utf-8") == "# mine\n"


def test_pull_overwrites_a_stale_base_and_says_what_it_dropped(c, tmp_cwd, capsys):
    (tmp_cwd / ".repo-tasks").mkdir()
    (tmp_cwd / ".repo-tasks" / "ruff-base.toml").write_text("stale content\nline-length = 90\n", encoding="utf-8")

    configs.pull.body(c, source=None)

    shipped = (configs._source_dir(None) / "ruff-base.toml").read_text(encoding="utf-8")
    assert (tmp_cwd / ".repo-tasks" / "ruff-base.toml").read_text(encoding="utf-8") == shipped
    assert ".repo-tasks/ruff-base.toml: 2 line(s) this repo had are gone" in capsys.readouterr().out


def test_pull_reports_a_root_file_that_does_not_extend_its_base_and_names_the_next_step(c, tmp_cwd, capsys):
    (tmp_cwd / "ruff.toml").write_text("line-length = 90\n", encoding="utf-8")

    configs.pull.body(c, source=None)

    out = capsys.readouterr().out
    assert "layering inactive for ruff: ruff.toml does not extend .repo-tasks/ruff-base.toml" in out
    assert "inv configs.migrate" in out
    assert "layering inactive for dprint" not in out  # its stub was written, and extends


def test_a_repo_with_no_javascript_is_not_given_the_biome_base(c, tmp_cwd):
    # Pulled and committed into every Python-only consumer, it would be a file nothing reads.
    configs.pull.body(c, source=None)

    assert not (tmp_cwd / ".repo-tasks" / "biome-base.json").exists()
    assert ".repo-tasks/biome-base.json" not in _drifted_names()


def test_a_repo_declaring_a_javascript_root_gets_the_biome_base_and_a_stub_in_the_root(c, tmp_cwd):
    (tmp_cwd / "repo-tasks.toml").write_text('[javascript]\nroots = ["app/web"]\n', encoding="utf-8")

    assert ".repo-tasks/biome-base.json" in _drifted_names()
    assert "app/web/biome.json" in _drifted_names()

    configs.pull.body(c, source=None)

    shipped = (configs._source_dir(None) / "biome-base.json").read_text(encoding="utf-8")
    assert (tmp_cwd / ".repo-tasks" / "biome-base.json").read_text(encoding="utf-8") == shipped
    # Relative to the file that holds it, with the `./` or `../` Biome needs to resolve it from a subfolder.
    assert (tmp_cwd / "app" / "web" / "biome.json").read_text(encoding="utf-8") == (
        '{\n  "extends": ["../../.repo-tasks/biome-base.json"]\n}\n'
    )
    assert not [name for name in _drifted_names() if "biome" in name]


def test_a_biome_root_at_the_repo_root_extends_with_a_dot_slash(c, tmp_cwd):
    (tmp_cwd / "repo-tasks.toml").write_text('[javascript]\nroots = ["."]\n', encoding="utf-8")

    configs.pull.body(c, source=None)

    assert (tmp_cwd / "biome.json").read_text(
        encoding="utf-8"
    ) == '{\n  "extends": ["./.repo-tasks/biome-base.json"]\n}\n'


def test_drift_names_a_stale_or_missing_base_by_its_path_in_the_dot_directory(c, tmp_cwd):
    configs.pull.body(c, source=None)
    assert _drifted_names() == []

    (tmp_cwd / ".repo-tasks" / "dprint-base.json").write_text("{}\n", encoding="utf-8")
    (tmp_cwd / ".repo-tasks" / "ruff-base.toml").unlink()
    (tmp_cwd / "ruff.toml").unlink()

    assert sorted(_drifted_names()) == [".repo-tasks/dprint-base.json", ".repo-tasks/ruff-base.toml", "ruff.toml"]


def test_inactive_layering_is_drift_for_consumers_diff_and_for_doctor(c, tmp_cwd):
    configs.pull.body(c, source=None)
    (tmp_cwd / "ruff.toml").write_text("line-length = 90\n", encoding="utf-8")

    summary = configs.drift_summary()

    assert [item.tool for item in summary.inactive_layering] == ["ruff"]
    assert summary.config_files == []
    assert summary.clean is False


def test_repo_path_puts_a_base_in_the_dot_directory_and_a_copied_file_at_the_root():
    assert configs.repo_path("ruff-base.toml") == Path(".repo-tasks/ruff-base.toml")
    assert configs.repo_path("biome-base.json") == Path(".repo-tasks/biome-base.json")
    assert configs.repo_path("pytest.ini") == Path("pytest.ini")


def test_every_promotable_file_is_shipped_and_is_where_a_pull_writes_it(c, tmp_cwd):
    """What `configs.promote`, in this repo's tasks.py, reads from: one list, so a file it offers to
    promote is never missing from either side."""
    configs.pull.body(c, source=None)

    for name in configs.PROMOTABLE_FILES:
        assert (configs._source_dir(None) / name).is_file(), name
        assert configs.repo_path(name).is_file(), name


def test_pull_from_local_source(c, tmp_path, monkeypatch):
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    for name in [*configs._CONFIG_FILES, "ruff-base.toml", "dprint-base.json", "pyrefly-base.toml"]:
        (source_dir / name).write_text(f"content for {name}", encoding="utf-8")
    dest_dir = tmp_path / "dest"
    dest_dir.mkdir()
    monkeypatch.chdir(dest_dir)
    configs.pull.body(c, source=f"local:{source_dir}")
    for name in configs._CONFIG_FILES:
        assert (dest_dir / name).read_text(encoding="utf-8") == f"content for {name}"
    assert (dest_dir / ".repo-tasks" / "ruff-base.toml").read_text(encoding="utf-8") == "content for ruff-base.toml"


def test_staged_source_removes_the_clone_a_git_source_makes(tmp_path, monkeypatch):
    """Nothing removed it before, so every `--source git:<url>` left a shallow clone in the temp
    directory for good. The clone itself is not run here — the tier has no network — so the
    resolution is stubbed and what is under test is the lifetime around it."""
    clone = tmp_path / "clone"
    clone.mkdir()
    (clone / "ruff.toml").write_text("", encoding="utf-8")
    monkeypatch.setattr(configs, "_source_dir", lambda source: clone)
    with configs._staged_source("git:https://example.invalid/repo") as staged:
        assert staged.exists()
    assert not clone.exists()


def test_staged_source_never_removes_a_directory_it_did_not_make(tmp_path, monkeypatch):
    # The packaged configs and a `local:` path the caller named are not ours to delete.
    monkeypatch.setattr(configs, "_source_dir", lambda source: tmp_path)
    for source in (None, f"local:{tmp_path}"):
        with configs._staged_source(source):
            pass
        assert tmp_path.exists()


def test_source_dir_rejects_unknown_prefix():
    with pytest.raises(ValueError, match=r"git:.*local:"):
        configs._source_dir("bogus:whatever")


def _write_up_to_date_dev_group(tmp_cwd):
    """A pyproject declaring the whole canonical manifest, so `diff`'s dev-group half is clean and
    a test can isolate the config-file half."""
    deps = "".join(f'  "{dep}",\n' for dep in configs._quality_deps())
    (tmp_cwd / "pyproject.toml").write_text(f"{_MINIMAL_PYPROJECT}dev = [\n{deps}]\n", encoding="utf-8")


def test_diff_reports_up_to_date_when_matching(c, tmp_cwd, capsys):
    configs.pull.body(c, source=None)
    _write_up_to_date_dev_group(tmp_cwd)
    configs.diff.body(c, source=None)
    assert "up to date" in capsys.readouterr().out


def test_diff_applies_the_same_derivation_so_a_derived_file_never_reports_drift(c, tmp_cwd, capsys):
    # The invariant the whole derivation rests on. `pull` writes a pyrightconfig.json and pytest.ini
    # that differ from the packaged copies by construction, so a `diff` comparing against those
    # copies would report drift forever and the next `pull` would "fix" nothing. Both declarations
    # are non-default here (3.13, and a lock with AnyIO) so the test fails if either side silently
    # falls back to the packaged text.
    deps = "".join(f'  "{dep}",\n' for dep in configs._quality_deps())
    (tmp_cwd / "pyproject.toml").write_text(
        f'[project]\nname = "x"\nversion = "0.1.0"\nrequires-python = ">=3.13"\n\n'
        f"[dependency-groups]\ndev = [\n{deps}]\n",
        encoding="utf-8",
    )
    _lock(tmp_cwd)
    configs.pull.body(c, source=None)
    configs.diff.body(c, source=None)
    assert "up to date" in capsys.readouterr().out
    assert '"pythonVersion": "3.13",' in (tmp_cwd / "pyrightconfig.json").read_text(encoding="utf-8")
    assert "anyio_mode = auto" in (tmp_cwd / "pytest.ini").read_text(encoding="utf-8")


def test_diff_exits_nonzero_and_prints_unified_diff_when_differing(c, tmp_cwd, capsys):
    _write_up_to_date_dev_group(tmp_cwd)
    (tmp_cwd / ".repo-tasks").mkdir()
    (tmp_cwd / ".repo-tasks" / "ruff-base.toml").write_text("stale content\n", encoding="utf-8")
    with pytest.raises(Exit) as exc_info:
        configs.diff.body(c, source=None)
    assert exc_info.value.code == 1
    out = capsys.readouterr().out
    assert ".repo-tasks/ruff-base.toml differs" in out
    assert "-stale content" in out
    assert "inv configs.pull" in out  # the fix, not just the finding


def test_diff_never_writes(c, tmp_cwd):
    with pytest.raises(Exit):
        configs.diff.body(c, source=None)
    assert list(tmp_cwd.iterdir()) == []


def test_diff_reports_dev_group_drift_with_configs_already_up_to_date(c, tmp_cwd, capsys):
    # The incident shape: every shipped config file matches, and the only drift is an entry the
    # manifest grew after this consumer was bootstrapped. Without this half, `diff` says "up to
    # date" and the gate still dies on exit 127.
    configs.pull.body(c, source=None)
    kept = [d for d in configs._quality_deps() if configs._bare_name(d) != "actionlint-py"]
    deps = "".join(f'  "{dep}",\n' for dep in kept)
    (tmp_cwd / "pyproject.toml").write_text(f"{_MINIMAL_PYPROJECT}dev = [\n{deps}]\n", encoding="utf-8")
    with pytest.raises(Exit) as exc_info:
        configs.diff.body(c, source=None)
    assert exc_info.value.code == 1
    out = capsys.readouterr().out
    assert "dependency-groups.dev is missing: actionlint-py" in out
    assert "configs.ensure-deps" in out
    assert "inv configs.pull" not in out  # config files matched — don't hand out an unrelated fix


def test_declared_dev_names_follows_include_group(tmp_cwd):
    # repo-tasks' own shape: dev reaches the manifest through an include-group, never by listing
    # the entries. A check that missed this would report the whole manifest missing in this repo.
    (tmp_cwd / "pyproject.toml").write_text(
        f'{_MINIMAL_PYPROJECT}repo-tasks-quality = [\n  "ruff",\n]\n'
        'dev = [\n  { include-group = "repo-tasks-quality" },\n  "pytest",\n]\n',
        encoding="utf-8",
    )
    assert configs._declared_dev_names(tmp_cwd / "pyproject.toml") == {"ruff", "pytest"}


def test_declared_dev_names_survives_a_cyclic_include_group(tmp_cwd):
    (tmp_cwd / "pyproject.toml").write_text(
        f'{_MINIMAL_PYPROJECT}dev = [\n  {{ include-group = "other" }},\n]\n'
        'other = [\n  { include-group = "dev" },\n  "ruff",\n]\n',
        encoding="utf-8",
    )
    assert configs._declared_dev_names(tmp_cwd / "pyproject.toml") == {"ruff"}


def test_this_repos_own_dev_group_satisfies_the_manifest_it_publishes():
    # Dogfooding, asserted rather than assumed: repo-tasks reaches its own manifest through an
    # include-group, and if that ever stopped resolving, `inv configs.diff` here would report drift
    # against itself. Read-only and by path, so the tier's no-chdir-outside-tmp_path contract holds.
    own = Path(__file__).parent.parent.parent / "pyproject.toml"
    assert {configs._bare_name(dep) for dep in configs._quality_deps()} <= configs._declared_dev_names(own)


def test_missing_quality_deps_reports_everything_when_there_is_no_pyproject(tmp_cwd):
    assert configs._missing_quality_deps() == [configs._bare_name(d) for d in configs._quality_deps()]


def test_every_gate_tool_maps_to_a_real_manifest_entry():
    # The mapping is hand-written (four of the seven distributions are named differently from the
    # binary they install), so a manifest rename would otherwise leave `require_tool` naming a
    # package that no longer exists — precisely when the message matters most.
    manifest = {configs._bare_name(dep) for dep in configs._quality_deps()}
    for tool, distribution in configs._GATE_TOOL_DISTRIBUTIONS.items():
        assert distribution in manifest, tool


def test_require_tool_returns_silently_when_the_binary_is_present(monkeypatch, capsys):
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")
    configs.require_tool("actionlint")
    assert capsys.readouterr().out == ""


def test_require_tool_exits_naming_the_distribution_and_the_fix(monkeypatch, capsys):
    monkeypatch.setattr(shutil, "which", lambda name: None)
    with pytest.raises(Exit) as exc_info:
        configs.require_tool("shfmt")
    assert exc_info.value.code == 1
    out = capsys.readouterr().out
    assert "shfmt not found on PATH" in out
    assert "shfmt-py" in out  # the entry to add, which the binary name does not give you
    assert "configs.ensure-deps" in out
    assert "inv deps.lock" in out


def test_require_tool_warns_when_the_binary_is_present_but_undeclared(monkeypatch, capsys):
    """The masking the warning exists for: on a workstation with the tool installed user-wide,
    `which` finds it, the preflight cannot fire, and the gate passes here while CI — which has only
    the project's own environment — fails. Measured on the dev machine 2026-09-06: four of the eight
    gate binaries resolved from ~/.local/bin with the venv off PATH."""
    monkeypatch.setattr(shutil, "which", lambda name: f"/home/dev/.local/bin/{name}")
    monkeypatch.setattr(configs, "_missing_quality_deps", lambda: ["actionlint-py"])
    configs.require_tool("actionlint")  # a warning, never a raise — see _warn_if_undeclared
    out = capsys.readouterr().out
    assert "/home/dev/.local/bin/actionlint" in out, "name where it actually resolved from"
    assert "actionlint-py" in out, "the entry to add, which the binary name does not give you"
    assert "fail in CI" in out
    assert "configs.ensure-deps" in out


def test_require_tool_warns_against_a_real_stale_pyproject(tmp_path, monkeypatch, capsys):
    """The same path with nothing about the drift stubbed — a real consumer pyproject whose dev
    group predates the manifest entry, read by the real `_missing_quality_deps`. The stubbed test
    above proves the message; this one proves the two halves are actually wired together."""
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "stale-consumer"\nversion = "0.1.0"\n\n[dependency-groups]\ndev = ["ruff"]\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(shutil, "which", lambda name: f"/home/dev/.local/bin/{name}")
    configs.require_tool("actionlint")
    assert "actionlint-py" in capsys.readouterr().out


def test_require_tool_stays_silent_when_the_binary_is_present_and_declared(monkeypatch, capsys):
    """The ordinary case, pinned explicitly rather than relying on this repo's own pyproject being
    complete — which is what makes the silence above meaningful."""
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(configs, "_missing_quality_deps", list)
    configs.require_tool("actionlint")
    assert capsys.readouterr().out == ""


def test_ensure_deps_creates_pyproject_when_missing(tmp_path, monkeypatch):
    project_dir = tmp_path / "some-repo"
    project_dir.mkdir()
    monkeypatch.chdir(project_dir)
    c = MockContext(run=Result(exited=1))  # no git remote (and no git repo at all)
    configs.ensure_deps.body(c)
    text = (project_dir / "pyproject.toml").read_text(encoding="utf-8")
    assert 'name = "some-repo"' in text
    assert "package = false" in text
    assert "[tool.uv.sources]" not in text
    for dep in configs._quality_deps():
        assert f'"{dep}"' in text
    assert '"repo-tasks"' not in text
    assert '"invoke"' not in text
    for name in configs._CONFIG_FILES:
        assert (project_dir / name).exists()  # quality.check needs these, not just the deps


def test_ensure_deps_creates_tasks_py_alongside_dummy_pyproject(tmp_cwd):
    c = MockContext(run=Result(exited=1))
    configs.ensure_deps.body(c)
    assert "from repo_tasks import ns" in (tmp_cwd / "tasks.py").read_text(encoding="utf-8")


def test_ensure_deps_does_not_overwrite_existing_tasks_py(tmp_cwd):
    (tmp_cwd / "tasks.py").write_text("# hand-written\n", encoding="utf-8")
    c = MockContext(run=Result(exited=1))
    configs.ensure_deps.body(c)
    assert (tmp_cwd / "tasks.py").read_text(encoding="utf-8") == "# hand-written\n"


def test_ensure_deps_derives_name_from_git_remote(tmp_cwd):
    c = MockContext(run=Result(stdout="git@github.com:someone/my-project.git\n", exited=0))
    configs.ensure_deps.body(c)
    assert 'name = "my-project"' in (tmp_cwd / "pyproject.toml").read_text(encoding="utf-8")


def test_ensure_deps_adds_missing_and_leaves_present_entries_untouched(tmp_cwd):
    (tmp_cwd / "pyproject.toml").write_text(
        '[project]\nname = "x"\nversion = "0.1.0"\n\n'
        "[dependency-groups]\n"
        'dev = [\n  "ruff>=0.0.1",\n  "repo-tasks",\n  "invoke",\n]\n',
        encoding="utf-8",
    )
    c = MockContext(run=Result(exited=1))
    configs.ensure_deps.body(c)
    text = (tmp_cwd / "pyproject.toml").read_text(encoding="utf-8")
    assert '"ruff>=0.0.1"' in text  # untouched, not reversioned to the canonical ruff spec
    assert text.count('"repo-tasks"') == 1  # untouched, never duplicated or removed
    assert text.count('"invoke"') == 1
    for dep in configs._quality_deps():
        if configs._bare_name(dep) != "ruff":
            assert f'"{dep}"' in text


@pytest.mark.parametrize("empty_array", ["dev = []", "dev = [\n]"])
def test_ensure_deps_rebuilds_an_empty_dev_array_in_multiline_shape(tmp_cwd, empty_array):
    # Splicing after the opening bracket of `dev = []` used to leave the first entry on the
    # bracket's line — a shape dprint rejects, and this runs before any venv (so any dprint)
    # exists. Both empty spellings must come out as the one multi-line shape dprint accepts.
    head = '[project]\nname = "x"\nversion = "0.1.0"\n\n[dependency-groups]\n'
    (tmp_cwd / "pyproject.toml").write_text(f"{head}{empty_array}\n", encoding="utf-8")
    c = MockContext(run=Result(exited=1))
    configs.ensure_deps.body(c)
    expected = "dev = [\n" + "".join(f'  "{dep}",\n' for dep in configs._quality_deps()) + "]\n"
    assert (tmp_cwd / "pyproject.toml").read_text(encoding="utf-8").endswith(f"[dependency-groups]\n{expected}")


def test_ensure_deps_idempotent_on_second_run(tmp_cwd):
    c = MockContext(run=Result(exited=1))
    configs.ensure_deps.body(c)
    first = (tmp_cwd / "pyproject.toml").read_text(encoding="utf-8")
    configs.ensure_deps.body(c)
    assert (tmp_cwd / "pyproject.toml").read_text(encoding="utf-8") == first


def _dev_names(text: str, table: str = "dependency-groups") -> set[str]:
    """The bare names a pyproject's `dev` group declares, read with tomllib and typed.

    Parsing is itself an assertion here — the splice this fixes left a file that tomllib rejects —
    so every one of these tests wants the parse rather than a substring search."""
    groups = cast(dict[str, list[object]], _table(text, table))
    return {configs._bare_name(entry) for entry in groups.get("dev", []) if isinstance(entry, str)}


def _table(text: str, dotted: str) -> dict[str, object]:
    """One table out of a parsed pyproject, by dotted path — `tomllib` returns `Any` and this repo's
    pyright config rejects that, so the cast happens once here instead of at every call site."""
    node = cast(dict[str, object], tomllib.loads(text))
    for segment in dotted.split("."):
        node = cast(dict[str, object], node[segment])
    return node


# The bracket that ends the array is not the first `]` in the text. Each case below used to capture
# no entries at all, so every manifest entry counted as missing and the splice landed at the wrong
# offset — inside a string, for the first two. Found live in a consumer 2026-09-13; the assertion
# that matters in all of them is that the result still parses, which the old code could not satisfy.
@pytest.mark.parametrize(
    ("label", "dev_body"),
    [
        ("extras entry first", '\n  "c[store]",\n  "c[bot]",\n  "ruff",\n'),
        ("extras entry last", '\n  "ruff",\n  "c[store]",\n'),
        ("bracket in a comment", '\n  # the [store] extra is deliberate\n  "ruff",\n'),
        ("inline table before the strings", '\n  { include-group = "other" },\n  "ruff",\n'),
        ("marker quoting inside a basic string", '\n  "ruff",\n  "tomli; python_version < \'3.11\'",\n'),
    ],
)
def test_ensure_deps_finds_the_arrays_real_closing_bracket(tmp_cwd, label, dev_body):
    (tmp_cwd / "pyproject.toml").write_text(
        '[project]\nname = "c"\nversion = "0.1.0"\n\n'
        f"[dependency-groups]\nother = []\ndev = [{dev_body}]\n\n[tool.ruff]\nline-length = 120\n",
        encoding="utf-8",
    )
    configs.ensure_deps.body(MockContext(run=Result(exited=1)))
    text = (tmp_cwd / "pyproject.toml").read_text(encoding="utf-8")

    declared = _dev_names(text)
    for dep in configs._quality_deps():
        if configs._bare_name(dep) != "ruff":
            assert configs._bare_name(dep) in declared, label
    assert text.count('"ruff"') == 1, f"{label}: an already-present entry was re-added"
    assert _table(text, "tool.ruff")["line-length"] == 120, f"{label}: the table after the array was disturbed"


def test_ensure_deps_leaves_an_extras_entry_byte_identical(tmp_cwd):
    # The consumer's own entry is the thing the old splice destroyed, so assert on it directly
    # rather than only on the file parsing.
    (tmp_cwd / "pyproject.toml").write_text(
        '[project]\nname = "c"\nversion = "0.1.0"\n\n[dependency-groups]\ndev = [\n  "c[store]",\n]\n',
        encoding="utf-8",
    )
    configs.ensure_deps.body(MockContext(run=Result(exited=1)))
    text = (tmp_cwd / "pyproject.toml").read_text(encoding="utf-8")
    assert '  "c[store]",\n' in text
    assert "c" in _dev_names(text)  # the entry survived as an entry, not just as surviving bytes


def test_ensure_deps_is_a_no_op_where_dev_includes_the_manifest_group(tmp_cwd):
    # This repo's own shape. The text reader saw `{ include-group = ... }` as declaring nothing and
    # would have spliced the whole manifest into the repo that authors it; the parsed reader follows
    # the reference, so there is nothing missing and nothing to write.
    original = (
        '[project]\nname = "repo-tasks"\nversion = "0.1.0"\n\n'
        "[dependency-groups]\n"
        + "repo-tasks-quality = [\n"
        + "".join(f'  "{dep}",\n' for dep in configs._quality_deps())
        + "]\n"
        + 'dev = [{ include-group = "repo-tasks-quality" }]\n'
    )
    (tmp_cwd / "pyproject.toml").write_text(original, encoding="utf-8")
    configs.ensure_deps.body(MockContext(run=Result(exited=1)))
    assert (tmp_cwd / "pyproject.toml").read_text(encoding="utf-8") == original


def test_ensure_deps_ignores_a_dev_array_outside_dependency_groups(tmp_cwd):
    # `dev` is not a unique key in a pyproject.toml — pdm and poetry both spell dev groups under
    # their own tables. Splicing into one of those would put the entries where nothing reads them.
    (tmp_cwd / "pyproject.toml").write_text(
        '[project]\nname = "c"\nversion = "0.1.0"\n\n'
        '[tool.pdm.dev-dependencies]\ndev = [\n  "something-else",\n]\n\n'
        '[dependency-groups]\ndev = [\n  "ruff",\n]\n',
        encoding="utf-8",
    )
    configs.ensure_deps.body(MockContext(run=Result(exited=1)))
    text = (tmp_cwd / "pyproject.toml").read_text(encoding="utf-8")
    assert _dev_names(text, "tool.pdm.dev-dependencies") == {"something-else"}
    assert "basedpyright" in _dev_names(text)


# The shape the old splice produced: entries written inside the `"a[store]"` string.
_CORRUPTED_PYPROJECT = '[project]\nname = "c"\n\n[dependency-groups]\ndev = [\n  "a[st  "ruff",\nore]",\n]\n'


@pytest.mark.parametrize("task", [configs.ensure_deps, configs.diff], ids=["ensure-deps", "diff"])
def test_an_unparseable_pyproject_stops_with_a_sentence_and_writes_nothing(tmp_cwd, task):
    """Every dev-group reader is tomllib now, so this used to be a `TOMLDecodeError` traceback —
    met mostly by the repos the old splice had corrupted."""
    (tmp_cwd / "pyproject.toml").write_text(_CORRUPTED_PYPROJECT, encoding="utf-8")
    before = sorted(p.name for p in tmp_cwd.iterdir())
    with pytest.raises(Exit, match=r"pyproject\.toml does not parse as TOML .*`git diff pyproject\.toml`"):
        task.body(MockContext(run=Result(exited=1)))
    assert (tmp_cwd / "pyproject.toml").read_text(encoding="utf-8") == _CORRUPTED_PYPROJECT
    assert sorted(p.name for p in tmp_cwd.iterdir()) == before


def test_a_parseable_or_absent_pyproject_is_not_reported(tmp_cwd):
    assert configs.unreadable_pyproject() is None
    (tmp_cwd / "pyproject.toml").write_text('[project]\nname = "c"\n', encoding="utf-8")
    assert configs.unreadable_pyproject() is None


# ---------------------------------------------------------------------------
# version-constraint drift (the half a bare-name comparison cannot see)
# ---------------------------------------------------------------------------


def _consumer_pyproject(tmp_path, dev_entries: str) -> None:
    (tmp_path / "pyproject.toml").write_text(
        f'[project]\nname = "c"\nversion = "0.1.0"\n\n[dependency-groups]\ndev = [{dev_entries}]\n', encoding="utf-8"
    )


def test_a_bare_name_does_not_carry_the_manifests_constraint(tmp_path, monkeypatch):
    """The finding this exists for, reproduced: `hadolint-py` gained `!=2.15.1.2` because that
    release's macOS wheel is a corrupt zip, and a consumer declaring a bare `hadolint-py` was
    reported up to date — so the fix reached nobody."""
    _consumer_pyproject(tmp_path, '"hadolint-py"')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(configs, "_quality_deps", lambda: ["hadolint-py!=2.15.1.2"])
    assert configs._missing_quality_deps() == [], "the name is present — which is exactly the blind spot"
    assert configs._unconstrained_quality_deps() == ["hadolint-py!=2.15.1.2"]


def test_carrying_the_constraint_is_not_drift(tmp_path, monkeypatch):
    _consumer_pyproject(tmp_path, '"hadolint-py!=2.15.1.2"')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(configs, "_quality_deps", lambda: ["hadolint-py!=2.15.1.2"])
    assert configs._unconstrained_quality_deps() == []


def test_a_consumer_may_pin_tighter_without_drifting_forever(tmp_path, monkeypatch):
    """Containment, not equality. A consumer that carries the manifest's clauses plus its own is
    doing nothing wrong, and a check that flagged it every run would be turned off."""
    _consumer_pyproject(tmp_path, '"hadolint-py>=2.14,!=2.15.1.2"')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(configs, "_quality_deps", lambda: ["hadolint-py!=2.15.1.2"])
    assert configs._unconstrained_quality_deps() == []


def test_whitespace_in_a_retyped_entry_is_not_drift(tmp_path, monkeypatch):
    """The one difference a human retyping an entry actually introduces."""
    _consumer_pyproject(tmp_path, '"hadolint-py != 2.15.1.2"')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(configs, "_quality_deps", lambda: ["hadolint-py!=2.15.1.2"])
    assert configs._unconstrained_quality_deps() == []


def test_an_unconstrained_manifest_entry_never_reports_drift(tmp_path, monkeypatch):
    """Most of the manifest carries no constraint at all, and those must stay a presence check —
    otherwise every consumer would report drift on every entry."""
    _consumer_pyproject(tmp_path, '"ruff"')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(configs, "_quality_deps", lambda: ["ruff"])
    assert configs._unconstrained_quality_deps() == []


def test_a_package_not_declared_at_all_is_missing_not_unconstrained(tmp_path, monkeypatch):
    """The two findings must not double-report: an absent entry is `ensure-deps`' job, and saying
    it twice would send the reader to a hand edit that ensure-deps is about to make unnecessary."""
    _consumer_pyproject(tmp_path, '"ruff"')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(configs, "_quality_deps", lambda: ["hadolint-py!=2.15.1.2"])
    assert configs._missing_quality_deps() == ["hadolint-py"]
    assert configs._unconstrained_quality_deps() == []


def test_version_clauses_ignores_extras_and_markers():
    assert configs._version_clauses("pkg") == frozenset()
    assert configs._version_clauses("pkg[extra]>=1.0") == frozenset({">=1.0"})
    assert configs._version_clauses('pkg>=1.0; python_version < "3.12"') == frozenset({">=1.0"})
    assert configs._version_clauses("pkg>=1.0,!=1.2") == frozenset({">=1.0", "!=1.2"})


# ---------------------------------------------------------------------------
# a consumer that is itself a manifest entry
# ---------------------------------------------------------------------------

_SELF = "invoke-stubs @ git+https://github.com/TheodoreAD/invoke-stubs"


def test_the_entry_naming_this_project_is_not_reported_missing(tmp_path, monkeypatch):
    """The finding this exists for, reproduced. `configs.diff` run in invoke-stubs reported its dev
    group missing `invoke-stubs` and prescribed `configs.ensure-deps`, which would have spliced a
    dependency on that repo's own git remote into it."""
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "invoke-stubs"\nversion = "0.1.0"\n\n[dependency-groups]\ndev = ["ruff"]\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(configs, "_quality_deps", lambda: ["ruff", _SELF])
    assert configs._missing_quality_deps() == []
    assert configs._self_referential_dep() == _SELF


def test_another_project_still_gets_the_entry(tmp_path, monkeypatch):
    """The exclusion must be about identity, not about the entry. Every other consumer still needs
    it, and a filter that dropped it everywhere would be a silent regression in eight repos."""
    _consumer_pyproject(tmp_path, '"ruff"')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(configs, "_quality_deps", lambda: ["ruff", _SELF])
    assert configs._missing_quality_deps() == ["invoke-stubs"]
    assert configs._self_referential_dep() is None


def test_ensure_deps_never_splices_the_entry_naming_this_project(tmp_cwd, capsys):
    (tmp_cwd / "pyproject.toml").write_text(
        '[project]\nname = "invoke-stubs"\nversion = "0.1.0"\n\n[dependency-groups]\ndev = [\n  "ruff",\n]\n',
        encoding="utf-8",
    )
    configs.ensure_deps.body(MockContext(run=Result(exited=1)))
    text = (tmp_cwd / "pyproject.toml").read_text(encoding="utf-8")
    dev_group = text.split("[dependency-groups]", 1)[1]  # `[project] name` is the package, not a dependency on it
    assert "invoke-stubs" not in dev_group, "would make the package depend on its own published build"
    assert "skipping the repo-tasks-quality entry 'invoke-stubs'" in capsys.readouterr().out


def test_ensure_deps_bootstrapping_from_nothing_also_skips_it(tmp_cwd):
    """The one path where there is no `[project] name` to compare against yet, so the check runs on
    the name derived from the git remote instead — and it is exactly the state a manifest entry's
    own repo would be bootstrapped in."""
    c = MockContext(run=Result(stdout="git@github.com:TheodoreAD/invoke-stubs.git\n", exited=0))
    configs.ensure_deps.body(c)
    text = (tmp_cwd / "pyproject.toml").read_text(encoding="utf-8")
    assert 'name = "invoke-stubs"' in text
    dev_group = text.split("[dependency-groups]", 1)[1]
    assert "invoke-stubs" not in dev_group, "only its own [project] name, never a dependency on itself"


def test_a_project_with_no_name_is_left_alone(tmp_path, monkeypatch):
    """No `[project] name` means no identity to compare, and guessing one would be worse than
    reporting the entry: a consumer told about an entry it does not need loses a minute, and one
    silently denied an entry it does need fails its gate with exit 127."""
    (tmp_path / "pyproject.toml").write_text(
        '[dependency-groups]\ndev = ["ruff"]\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(configs, "_quality_deps", lambda: ["ruff", _SELF])
    assert configs._own_project_name() is None
    assert configs._missing_quality_deps() == ["invoke-stubs"]


def test_anyio_behind_an_extra_nobody_syncs_does_not_count(c, tmp_cwd):
    _lock(tmp_cwd, dependencies='[package.optional-dependencies]\nweb = [{ name = "anyio" }]')

    configs.pull.body(c, source=None)

    assert "anyio_mode" not in (tmp_cwd / "pytest.ini").read_text(encoding="utf-8")


def test_pull_names_the_lines_it_took_away(c, tmp_cwd, capsys):
    (tmp_cwd / "pytest.ini").write_text("[pytest]\nmarkers =\n    behaviour: ours\n", encoding="utf-8")

    configs.pull.body(c, source=None)

    out = capsys.readouterr().out
    assert "pytest.ini: 1 line(s) this repo had are gone" in out
    assert "behaviour: ours" in out


def test_pull_says_nothing_about_dropped_lines_the_second_time(c, tmp_cwd, capsys):
    configs.pull.body(c, source=None)
    _ = capsys.readouterr()

    configs.pull.body(c, source=None)

    assert "are gone" not in capsys.readouterr().out


def test_pull_says_which_pyproject_tables_the_shipped_files_override(c, tmp_cwd, capsys):
    (tmp_cwd / "pyproject.toml").write_text("[tool.ruff]\nline-length = 80\n", encoding="utf-8")

    configs.pull.body(c, source=None)

    assert "[tool.ruff] is ignored: ruff.toml takes precedence" in capsys.readouterr().out


def test_require_tool_warns_once_and_names_every_tool_from_outside(monkeypatch, capsys):
    monkeypatch.setattr(shutil, "which", lambda name: f"/home/dev/.local/bin/{name}")
    monkeypatch.setattr(configs, "_missing_quality_deps", lambda: ["actionlint-py", "dprint-py"])

    configs.require_tool("actionlint")
    configs.require_tool("dprint")

    out = capsys.readouterr().out
    assert out.count("running from outside this project") == 1
    assert "actionlint-py, dprint-py" in out


def test_require_tool_without_a_venv_says_to_make_one(tmp_cwd, monkeypatch, capsys):
    monkeypatch.setattr(shutil, "which", lambda name: None)

    with pytest.raises(Exit):
        configs.require_tool("ruff")

    out = capsys.readouterr().out
    assert "has no .venv yet" in out
    assert "inv venv.sync" in out
