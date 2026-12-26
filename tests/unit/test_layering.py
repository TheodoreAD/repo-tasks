"""Tests for repo_tasks.layering: the four layered configs, what their repo-owned files say, how a
file that does not extend its base is told from one that does, and `configs.migrate`.

The tools themselves are not run here (the pyrefly profile suite and the integration tier do that);
what is pinned is this package's half — the bases are written for their own directory, a stub extends
what it should from the folder it sits in, and a migration changes exactly the files it says it does
and never an edited one."""

import re
import tomllib
from pathlib import Path
from typing import cast

import pytest
from invoke import Exit, MockContext, Result

from repo_tasks import configs, layering
from repo_tasks.layering import BIOME, DPRINT, PYREFLY, RUFF

_IGNORED = "git check-ignore -q -- .repo-tasks/ruff-base.toml"


def _context(*, hidden: bool = False) -> MockContext:
    """A context answering the one command `migrate` runs, `git check-ignore`, which exits 0 for a
    path git would ignore."""
    return MockContext(run={_IGNORED: Result(exited=0 if hidden else 1)})


def _pulled(c: MockContext, tmp_cwd: Path) -> None:
    """The state after `inv configs.pull` in a repo that has not migrated: the bases written, and the
    repo's own file left as it was (so the caller writes it first)."""
    configs.pull.body(c, source=None)


def _legacy(name: str) -> str:
    return layering.packaged_text(name)


# --- the shipped bases are written for their own directory ------------------------------------


def _strings(data: object) -> list[str]:
    """Every key and string value anywhere in a parsed config."""
    if isinstance(data, dict):
        return [s for k, v in cast(dict[str, object], data).items() for s in [k, *_strings(v)]]
    if isinstance(data, list):
        return [s for v in cast(list[object], data) for s in _strings(v)]
    return [data] if isinstance(data, str) else []


@pytest.mark.parametrize("layer", [RUFF, DPRINT, BIOME, PYREFLY], ids=lambda layer: layer.tool)
def test_no_shipped_base_names_a_path_relative_to_the_repo_root(layer):
    """The failure the layering probes found in three tools: a base is read from `.repo-tasks/`, so a
    path written for the repo root (`tests/*`) either never matches and says nothing (ruff's
    per-file-ignores, pyrefly's tests tier) or means something else. A pattern that starts at a repo
    tree must start with `../`. dprint's `excludes` are the one exception, since dprint resolves them
    against the root whichever file names them, and are not path keys of a kind this scan can tell
    apart; they are anchored by a glob (`**/templates/*.yaml`) or are bare file names."""
    data = layering.parse_config(layer, layering.packaged_text(layer.base))
    assert data is not None
    root_relative = re.compile(r"^(tests|src|tasks|docs)/")
    offending = [s for s in _strings(data) if root_relative.match(s)]
    assert offending == []


@pytest.mark.parametrize("layer", [RUFF, DPRINT, BIOME, PYREFLY], ids=lambda layer: layer.tool)
def test_no_shipped_base_says_what_a_repo_checks(layer):
    """A base holds no include list, which differs per repo and which a tool resolves against the
    wrong directory — the Biome base whose `files.includes` matched nothing while a file was broken
    (measured 2026-12-21), and the basedpyright child that analysed zero files. What is checked is the
    repo's own file's to say."""
    data = layering.parse_config(layer, layering.packaged_text(layer.base)) or {}
    files = cast(dict[str, object], data.get("files", {}))
    assert "includes" not in data
    assert "includes" not in files
    assert "project-includes" not in data
    assert "python-version" not in data


def test_the_pyrefly_tests_tier_is_spelled_for_the_dot_directory():
    data = layering.parse_config(PYREFLY, layering.packaged_text(PYREFLY.base)) or {}
    (tier,) = cast(list[dict[str, object]], data["sub-config"])
    assert tier["matches"] == "../tests/**"


@pytest.mark.parametrize("layer", [RUFF, DPRINT, BIOME, PYREFLY], ids=lambda layer: layer.tool)
def test_a_base_is_never_named_for_the_tool_it_extends(layer):
    """dprint finds a nested `dprint.json` as a project config of its own, and ruff treats a nested
    `ruff.toml` as that subtree's, so the base is `<tool>-base.<ext>` and never the tool's own name."""
    assert layer.base != layer.root_file
    assert layer.base.startswith(f"{layer.tool}-base.")
    assert (Path(str(configs._source_dir(None))) / layer.base).is_file()


# --- stubs, and what counts as extending ----------------------------------------------------


@pytest.mark.parametrize("layer", [RUFF, DPRINT, BIOME], ids=lambda layer: layer.tool)
@pytest.mark.parametrize("folder", [".", "app", "packages/web"])
def test_a_stub_extends_the_base_from_the_folder_it_sits_in(tmp_cwd, layer, folder):
    root_file = Path(folder) / layer.root_file
    (tmp_cwd / folder).mkdir(parents=True, exist_ok=True)
    (tmp_cwd / ".repo-tasks").mkdir(exist_ok=True)
    (tmp_cwd / root_file).write_text(layering.stub_text(layer, root_file), encoding="utf-8")

    assert layering.extends_base(layer, root_file)
    assert layering.parse_config(layer, layering.stub_text(layer, root_file)) is not None


def test_biome_spells_the_path_with_a_dot_slash_or_dot_dot_because_a_bare_one_fails_from_a_subfolder():
    assert layering.base_reference(BIOME, Path("biome.json")) == "./.repo-tasks/biome-base.json"
    assert layering.base_reference(BIOME, Path("web/biome.json")) == "../.repo-tasks/biome-base.json"
    assert layering.base_reference(RUFF, Path("ruff.toml")) == ".repo-tasks/ruff-base.toml"


def test_pyrefly_has_no_stub_because_having_a_pyrefly_toml_is_what_adopts_it():
    assert PYREFLY.seeded_by_pull is False
    with pytest.raises(ValueError, match=r"typecheck\.adopt"):
        layering.stub_text(PYREFLY, Path("pyrefly.toml"))


@pytest.mark.parametrize(
    ("text", "extends"),
    [
        ('extend = ".repo-tasks/ruff-base.toml"\n', True),
        ('extend = "./.repo-tasks/ruff-base.toml"\n', True),
        ('line-length = 90\nextend = ".repo-tasks/ruff-base.toml"\n', True),
        ('extend = "ruff-base.toml"\n', False),  # resolves to the repo root, not the dot directory
        ("line-length = 90\n", False),
        ("this is = not toml =\n", False),
    ],
)
def test_extends_base_for_ruff(tmp_cwd, text, extends):
    (tmp_cwd / "ruff.toml").write_text(text, encoding="utf-8")
    assert layering.extends_base(RUFF, Path("ruff.toml")) is extends


@pytest.mark.parametrize(
    ("text", "extends"),
    [
        ('{ "extends": ".repo-tasks/dprint-base.json" }', True),
        ('{ "extends": [".repo-tasks/dprint-base.json", "https://example.invalid/x.json"] }', True),
        ('{\n  // mine\n  "extends": ".repo-tasks/dprint-base.json", /* kept */\n}\n', True),
        ('{ "extends": "https://dprint.dev/path/to/config/file.v1.json" }', False),
        ('{ "lineWidth": 100 }', False),
        ("{ not json", False),
    ],
)
def test_extends_base_for_dprint_reads_json_with_comments_and_trailing_commas(tmp_cwd, text, extends):
    (tmp_cwd / "dprint.json").write_text(text, encoding="utf-8")
    assert layering.extends_base(DPRINT, Path("dprint.json")) is extends


def test_a_pyrefly_toml_still_extending_the_old_root_level_base_does_not_extend_the_new_one(tmp_cwd):
    (tmp_cwd / "pyrefly.toml").write_text('extends = "pyrefly-base.toml"\n', encoding="utf-8")
    assert layering.extends_base(PYREFLY, Path("pyrefly.toml")) is False
    (tmp_cwd / "pyrefly.toml").write_text('extends = ".repo-tasks/pyrefly-base.toml"\n', encoding="utf-8")
    assert layering.extends_base(PYREFLY, Path("pyrefly.toml")) is True


def test_inactive_layering_is_reported_per_file_and_an_absent_file_is_not_inactive(tmp_cwd):
    (tmp_cwd / "ruff.toml").write_text("line-length = 90\n", encoding="utf-8")
    (tmp_cwd / "pyrefly.toml").write_text('extends = "pyrefly-base.toml"\n', encoding="utf-8")

    found = layering.inactive_layering()

    assert [str(item) for item in found] == [
        "layering inactive for ruff: ruff.toml does not extend .repo-tasks/ruff-base.toml",
        "layering inactive for pyrefly: pyrefly.toml does not extend .repo-tasks/pyrefly-base.toml",
    ]


# --- migrate ----------------------------------------------------------------------------------


def test_migrate_replaces_an_unedited_old_copy_with_the_stub_and_prints_the_diff_first(tmp_cwd, capsys):
    c = _context()
    _pulled(c, tmp_cwd)
    (tmp_cwd / "ruff.toml").write_text(_legacy("ruff.toml.txt"), encoding="utf-8")
    (tmp_cwd / "dprint.json").write_text(_legacy("dprint.json.txt"), encoding="utf-8")
    capsys.readouterr()

    configs.migrate.body(c)

    out = capsys.readouterr().out
    assert (tmp_cwd / "ruff.toml").read_text(encoding="utf-8") == layering.stub_text(RUFF, Path("ruff.toml"))
    assert (tmp_cwd / "dprint.json").read_text(encoding="utf-8") == layering.stub_text(DPRINT, Path("dprint.json"))
    assert "--- ruff.toml (current)" in out
    assert '+extend = ".repo-tasks/ruff-base.toml"' in out
    assert "-line-length = 120" in out
    assert layering.inactive_layering() == []


def test_migrate_leaves_an_edited_copy_untouched_and_lists_exactly_what_differs(tmp_cwd, capsys):
    c = _context()
    _pulled(c, tmp_cwd)
    edited = (
        _legacy("ruff.toml.txt")
        .replace("line-length = 120", "line-length = 100")
        .replace('  "TID",', '  "TID",\n  "ASYNC",')
    )
    (tmp_cwd / "ruff.toml").write_text(edited, encoding="utf-8")
    capsys.readouterr()

    with pytest.raises(Exit) as stopped:
        configs.migrate.body(c)

    out = capsys.readouterr().out
    assert stopped.value.code == 1
    assert (tmp_cwd / "ruff.toml").read_text(encoding="utf-8") == edited
    assert "line-length: this file has 100, the base 120" in out
    assert 'lint.select: this file adds ["ASYNC"]' in out
    assert "left as it is" in out
    assert 'extend = ".repo-tasks/ruff-base.toml"' in out  # the one line to add by hand
    # Only what differs: the settings the file shares with the base are not listed.
    assert "lint.isort.section-order" not in out
    # The tool that was fine is not held up by the one that was not.
    assert (tmp_cwd / "dprint.json").read_text(encoding="utf-8") == layering.stub_text(DPRINT, Path("dprint.json"))


def test_migrate_names_what_an_edited_file_dropped_from_the_base(tmp_cwd, capsys):
    c = _context()
    _pulled(c, tmp_cwd)
    (tmp_cwd / "ruff.toml").write_text("line-length = 120\n", encoding="utf-8")
    capsys.readouterr()

    with pytest.raises(Exit):
        configs.migrate.body(c)

    assert "only in the base" in capsys.readouterr().out


def test_migrate_writes_the_stub_where_the_file_is_absent_but_never_a_pyrefly_toml(tmp_cwd):
    c = _context()
    _pulled(c, tmp_cwd)
    (tmp_cwd / "ruff.toml").unlink()
    (tmp_cwd / "dprint.json").unlink()

    configs.migrate.body(c)

    assert layering.extends_base(RUFF, Path("ruff.toml"))
    assert layering.extends_base(DPRINT, Path("dprint.json"))
    assert not (tmp_cwd / "pyrefly.toml").exists()


def test_migrate_is_idempotent_and_the_second_run_changes_nothing(tmp_cwd, capsys):
    c = _context()
    _pulled(c, tmp_cwd)
    (tmp_cwd / "ruff.toml").write_text(_legacy("ruff.toml.txt"), encoding="utf-8")
    configs.migrate.body(c)
    before = {p.name: p.read_bytes() for p in tmp_cwd.iterdir() if p.is_file()}
    capsys.readouterr()

    configs.migrate.body(c)

    assert {p.name: p.read_bytes() for p in tmp_cwd.iterdir() if p.is_file()} == before
    out = capsys.readouterr().out
    assert "already extends" in out
    assert "nothing to change" in out
    assert "Next steps" not in out  # nothing was written, so there is nothing to review or commit


def test_migrate_stops_and_says_so_when_the_bases_have_not_been_pulled(tmp_cwd, capsys):
    (tmp_cwd / "ruff.toml").write_text(_legacy("ruff.toml.txt"), encoding="utf-8")

    with pytest.raises(Exit) as stopped:
        configs.migrate.body(_context())

    assert stopped.value.code == 1
    assert "inv configs.pull" in capsys.readouterr().out
    assert (tmp_cwd / "ruff.toml").read_text(encoding="utf-8") == _legacy("ruff.toml.txt")


def test_migrate_points_a_pyrefly_toml_at_the_new_base_keeping_everything_else_and_removes_the_old_base(tmp_cwd):
    c = _context()
    _pulled(c, tmp_cwd)
    mine = '# mine\nextends = "pyrefly-base.toml"\nproject-includes = ["src*"]\npython-version = "3.12"\n'
    (tmp_cwd / "pyrefly.toml").write_text(mine, encoding="utf-8")
    (tmp_cwd / "pyrefly-base.toml").write_text(_legacy("pyrefly-base.toml.txt"), encoding="utf-8")

    configs.migrate.body(c)

    assert (tmp_cwd / "pyrefly.toml").read_text(encoding="utf-8") == mine.replace(
        '"pyrefly-base.toml"', '".repo-tasks/pyrefly-base.toml"'
    )
    assert not (tmp_cwd / "pyrefly-base.toml").exists()


def test_migrate_keeps_an_old_root_base_somebody_edited(tmp_cwd, capsys):
    c = _context()
    _pulled(c, tmp_cwd)
    (tmp_cwd / "pyrefly.toml").write_text(
        'extends = "pyrefly-base.toml"\nproject-includes = ["src*"]\n', encoding="utf-8"
    )
    (tmp_cwd / "pyrefly-base.toml").write_text("# edited\n", encoding="utf-8")

    configs.migrate.body(c)

    assert (tmp_cwd / "pyrefly-base.toml").read_text(encoding="utf-8") == "# edited\n"
    assert "differs from what was shipped" in capsys.readouterr().out


def test_migrate_leaves_a_repo_that_has_not_adopted_pyrefly_alone(tmp_cwd, capsys):
    c = _context()
    _pulled(c, tmp_cwd)
    capsys.readouterr()

    configs.migrate.body(c)

    assert not (tmp_cwd / "pyrefly.toml").exists()
    assert "adopted deliberately" in capsys.readouterr().out


def test_migrate_points_a_javascript_roots_biome_json_at_the_new_base(tmp_cwd):
    (tmp_cwd / "repo-tasks.toml").write_text('[javascript]\nroots = ["config/app"]\n', encoding="utf-8")
    c = _context()
    _pulled(c, tmp_cwd)
    (tmp_cwd / "config" / "app" / "biome.json").write_text(
        '{\n  "extends": ["../../biome-base.json"],\n  "files": { "includes": ["src/**"] }\n}\n', encoding="utf-8"
    )
    shipped = (configs._source_dir(None) / "biome-base.json").read_text(encoding="utf-8")
    (tmp_cwd / "biome-base.json").write_text(shipped, encoding="utf-8")

    configs.migrate.body(c)

    text = (tmp_cwd / "config" / "app" / "biome.json").read_text(encoding="utf-8")
    assert '"extends": ["../../.repo-tasks/biome-base.json"]' in text
    assert '"includes": ["src/**"]' in text  # the repo's own setting stays where it was
    assert not (tmp_cwd / "biome-base.json").exists()


def test_migrate_warns_when_gitignore_hides_the_dot_directory_and_never_edits_it(tmp_cwd, capsys):
    c = _context(hidden=True)
    _pulled(c, tmp_cwd)
    (tmp_cwd / ".gitignore").write_text(".*\n", encoding="utf-8")
    capsys.readouterr()

    configs.migrate.body(c)

    out = capsys.readouterr().out
    assert "hides new files in .repo-tasks/" in out
    assert "!/.repo-tasks/" in out
    assert (tmp_cwd / ".gitignore").read_text(encoding="utf-8") == ".*\n"


def test_pull_never_runs_the_migration(tmp_cwd):
    """The point of making it explicit: a pull must not rewrite a file the repo owns, an unedited
    old copy included."""
    old = _legacy("ruff.toml.txt")
    (tmp_cwd / "ruff.toml").write_text(old, encoding="utf-8")

    configs.pull.body(MockContext(run=True), source=None)

    assert (tmp_cwd / "ruff.toml").read_text(encoding="utf-8") == old


def test_the_legacy_copies_are_what_this_repos_last_shipped_whole():
    """`migrate` recognises an unedited file by these, so they must stay the text it was. A
    pre-change root `ruff.toml` and the new base differ in their comments, and in what the base has
    gained since."""
    legacy = tomllib.loads(_legacy("ruff.toml.txt"))
    base = tomllib.loads(layering.packaged_text("ruff-base.toml"))
    assert base.pop("extend-exclude") == ["../**/.claude/worktrees"]
    assert legacy == base
    assert tomllib.loads(_legacy("pyrefly-base.toml.txt"))["sub-config"][0]["matches"] == "tests/**"


def test_a_difference_in_line_endings_is_not_an_edit(tmp_cwd):
    c = _context()
    _pulled(c, tmp_cwd)
    (tmp_cwd / "ruff.toml").write_bytes(_legacy("ruff.toml.txt").replace("\n", "\r\n").encode("utf-8"))

    configs.migrate.body(c)

    assert layering.extends_base(RUFF, Path("ruff.toml"))
