"""The four shipped configs a repo layers on instead of owning a copy of: ruff, dprint, Biome and
pyrefly.

Each ships as a **base** written to `.repo-tasks/<tool>-base.<ext>` by `configs.pull`, and the tool's
own canonical file in the repo (`ruff.toml`, `dprint.json`, `biome.json`, `pyrefly.toml`) is the
repo's own and *extends* it. One config file per tool, with a repo's differences in the file the tool
and the reader already look for — and a shipped change reaching every repo through a pull and a bump,
because the base is the one thing a pull rewrites. `contributing/config-layering.md` has the reasoning,
the probes behind it and what was rejected.

This module owns the table of those four, and what a repo-owned file says to extend its base. It
writes nothing: what `configs.pull` writes is in `configs.py`."""

import json
import re
import tomllib
from dataclasses import dataclass
from importlib import resources
from pathlib import Path, PurePosixPath
from typing import Literal, cast

from .projects import javascript_roots

REPO_TASKS_DIR = ".repo-tasks"
"""Where the shipped bases are written, relative to the repo root."""


@dataclass(frozen=True)
class Layer:
    """One shipped config a repo extends rather than copies."""

    tool: str
    base: str
    """The file's name, both in the package and in `.repo-tasks/`. Never the tool's own config name:
    dprint finds a nested `dprint.json` as a project config of its own, and ruff treats a nested
    `ruff.toml` as that subtree's config."""
    root_file: str
    """The repo-owned file that extends it. For Biome this is the file name in each JavaScript root."""
    key: str
    """The key that names the file it extends: `extend` for ruff, `extends` for the rest."""
    fmt: Literal["toml", "json"]
    seeded_by_pull: bool
    """Whether `configs.pull` writes a stub where the file is absent. False for pyrefly: having a
    `pyrefly.toml` is what switches `quality.type-check` from basedpyright to pyrefly, so a stub from a
    pull would adopt every repo at once with no trees and no Python floor. `typecheck.adopt` writes
    that file, with both."""

    @property
    def base_path(self) -> str:
        return f"{REPO_TASKS_DIR}/{self.base}"


RUFF = Layer("ruff", "ruff-base.toml", "ruff.toml", "extend", "toml", True)
DPRINT = Layer("dprint", "dprint-base.json", "dprint.json", "extends", "json", True)
BIOME = Layer("biome", "biome-base.json", "biome.json", "extends", "json", True)
PYREFLY = Layer("pyrefly", "pyrefly-base.toml", "pyrefly.toml", "extends", "toml", False)


ALL_BASES = [RUFF.base, DPRINT.base, BIOME.base, PYREFLY.base]


def active_layers() -> list[Layer]:
    """The layers this repo gets: ruff, dprint and pyrefly always, and Biome only where `repo-tasks.toml`
    declares a JavaScript root. A Python-only repo must not gain a file it never reads and would have to
    commit, which is the rule `javascript_roots` was introduced under."""
    return [RUFF, DPRINT, PYREFLY, *([BIOME] if javascript_roots() else [])]


def root_files(layer: Layer) -> list[Path]:
    """Every repo-owned file that extends this layer's base. One, except for Biome, whose files sit
    one per declared JavaScript root because each root is its own project with its own `biome.json`."""
    if layer is BIOME:
        return [Path(root) / layer.root_file for root in javascript_roots()]
    return [Path(layer.root_file)]


def packaged_text(name: str) -> str:
    """A packaged config's text, LF-normalised."""
    return (resources.files("repo_tasks") / "configs" / name).read_text(encoding="utf-8").replace("\r\n", "\n")


def base_reference(layer: Layer, root_file: Path) -> str:
    """What `root_file` writes to extend the base, relative to the file itself, as each tool resolves
    it. Biome's carries a `./` or `../` because, measured on 2.6.11, a bare `.repo-tasks/x.json`
    resolved from the root only and failed from a subdirectory with "invalid package name"."""
    depth = len(PurePosixPath(root_file.parent.as_posix()).parts)
    reference = "../" * depth + layer.base_path
    return f"./{reference}" if layer is BIOME and depth == 0 else reference


def extends_line(layer: Layer, root_file: Path) -> str:
    """The one line that makes `root_file` extend its base, as the tool spells it."""
    reference = base_reference(layer, root_file)
    if layer.fmt == "toml":
        return f'{layer.key} = "{reference}"'
    return f'"extends": ["{reference}"]' if layer is BIOME else f'"extends": "{reference}"'


def stub_text(layer: Layer, root_file: Path) -> str:
    """The repo-owned file a repo starts from: the extends line and a comment saying who owns what."""
    reference = base_reference(layer, root_file)
    if layer is RUFF:
        return (
            "# This repo's ruff config. Owned by this repo: `configs.pull` never rewrites it. The shipped\n"
            f"# profile it extends is `{layer.base_path}`, so a profile change reaches this repo through a pull\n"
            "# and a local choice is written here. `ignore` and the `extend-*` keys add to the profile; `select`,\n"
            "# `per-file-ignores`, `exclude` and the whole `banned-api` table replace it, so restate all of one.\n"
            f'extend = "{reference}"\n'
        )
    if layer is DPRINT:
        return (
            "{\n"
            "  // This repo's dprint config. Owned by this repo: `configs.pull` never rewrites it. The shipped\n"
            f"  // profile it extends is `{layer.base_path}`; `excludes` and `plugins` here add to it.\n"
            f'  "extends": "{reference}"\n'
            "}\n"
        )
    if layer is BIOME:
        return f'{{\n  "extends": ["{reference}"]\n}}\n'
    raise ValueError(f"{layer.tool} has no stub: its file is written by typecheck.adopt")


def _strip_jsonc(text: str) -> str:
    """`text` with `//` and `/* */` comments and trailing commas removed, outside strings. dprint's
    and Biome's config files are JSON with comments, and nothing else here parses one."""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            out.append(text[i : j + 1])
            i = j + 1
        elif text.startswith("//", i):
            newline = text.find("\n", i)
            i = n if newline == -1 else newline
        elif text.startswith("/*", i):
            closing = text.find("*/", i + 2)
            i = n if closing == -1 else closing + 2
        else:
            out.append(ch)
            i += 1
    return re.sub(r",(\s*[}\]])", r"\1", "".join(out))


def parse_config(layer: Layer, text: str) -> dict[str, object] | None:
    """The file's settings, or None when it does not parse or is not a table."""
    try:
        data: object = tomllib.loads(text) if layer.fmt == "toml" else json.loads(_strip_jsonc(text))
    except (tomllib.TOMLDecodeError, ValueError):
        return None
    return cast(dict[str, object], data) if isinstance(data, dict) else None


def declared_extends(layer: Layer, text: str) -> list[str] | None:
    """The paths a file's `extend`/`extends` names, or None where the file does not parse. A string
    and an array both mean a list: dprint and Biome take either, ruff and pyrefly only a string."""
    data = parse_config(layer, text)
    if data is None:
        return None
    value = data.get(layer.key)
    if isinstance(value, str):
        return [value]
    return [entry for entry in cast(list[object], value) if isinstance(entry, str)] if isinstance(value, list) else []


def extends_base(layer: Layer, root_file: Path) -> bool:
    """Whether `root_file` names this layer's base — resolved, so `./.repo-tasks/x` and a path with `..`
    count the same, and a pyrefly file still saying `pyrefly-base.toml` (the old root-level base) does
    not. Compared by path and not by string because a Biome file in a JavaScript root spells it
    `../.repo-tasks/biome-base.json`."""
    try:
        text = root_file.read_text(encoding="utf-8")
    except OSError:
        return False
    entries = declared_extends(layer, text)
    if not entries:
        return False
    wanted = Path(layer.base_path).resolve()
    return any("://" not in entry and (root_file.parent / entry).resolve() == wanted for entry in entries)
