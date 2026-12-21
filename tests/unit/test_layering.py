"""Tests for repo_tasks.layering: the four layered configs and what their repo-owned files say.

The tools themselves are not run here (the pyrefly profile suite and the integration tier do that);
what is pinned is this package's half — the bases are written for their own directory, and a stub
extends what it should from the folder it sits in."""

import re
from pathlib import Path
from typing import cast

import pytest

from repo_tasks import configs, layering
from repo_tasks.layering import BIOME, DPRINT, PYREFLY, RUFF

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
