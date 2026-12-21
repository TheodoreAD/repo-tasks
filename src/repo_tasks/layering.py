"""The four shipped configs a repo layers on instead of owning a copy of: ruff, dprint, Biome and
pyrefly.

Each ships as a **base** written to `.repo-tasks/<tool>-base.<ext>` by `configs.pull`, and the tool's
own canonical file in the repo (`ruff.toml`, `dprint.json`, `biome.json`, `pyrefly.toml`) is the
repo's own and *extends* it. One config file per tool, with a repo's differences in the file the tool
and the reader already look for — and a shipped change reaching every repo through a pull and a bump,
because the base is the one thing a pull rewrites. `contributing/config-layering.md` has the reasoning,
the probes behind it and what was rejected.

This module owns the table of those four, what a repo-owned file says to extend its base, how to
tell that one does not, and `inv configs.migrate`'s plan for moving a repo from the old shape (the
file shipped whole and overwritten by every pull). It writes nothing by itself apart from `migrate`.
What `configs.pull` writes is in `configs.py`, and what `inv doctor` asks each tool is in
`layering_probes.py`.

Everything here is the cost of one fact: a tool that cannot find its base either stops loudly or, in
three measured cases, carries on with its defaults and exits 0, so *whether the repo's file extends
the base* is a question this package has to answer itself rather than leave to a tool's exit code."""

import difflib
import json
import re
import tomllib
from dataclasses import dataclass
from importlib import resources
from pathlib import Path, PurePosixPath
from typing import Literal, cast

from invoke import Context, Exit

from .nextsteps import next_steps
from .projects import javascript_roots

REPO_TASKS_DIR = ".repo-tasks"
"""Where the shipped bases are written, relative to the repo root."""

_MISSING = object()
"""Marks a key one side of a comparison does not have, so `None` and an absent key stay different."""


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
    legacy: str | None = None
    """Name of the packaged copy of what this file used to be when it was shipped whole, for `migrate`
    to recognise an unedited one by. None for a file that was always the repo's own."""

    @property
    def base_path(self) -> str:
        return f"{REPO_TASKS_DIR}/{self.base}"


RUFF = Layer("ruff", "ruff-base.toml", "ruff.toml", "extend", "toml", True, legacy="ruff.toml.txt")
DPRINT = Layer("dprint", "dprint-base.json", "dprint.json", "extends", "json", True, legacy="dprint.json.txt")
BIOME = Layer("biome", "biome-base.json", "biome.json", "extends", "json", True)
PYREFLY = Layer(
    "pyrefly", "pyrefly-base.toml", "pyrefly.toml", "extends", "toml", False, legacy="pyrefly-base.toml.txt"
)
"""For pyrefly, `legacy` names the old shipped *base*, which sat at the repo root: it is what `migrate`
may delete once nothing extends it, and not something the repo's own `pyrefly.toml` is compared with."""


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
    """A packaged config's text, LF-normalised: the shipped base, or a `legacy/` copy of an old one."""
    folder = resources.files("repo_tasks") / "configs"
    path = folder / "legacy" / name if name.endswith(".txt") else folder / name
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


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


@dataclass(frozen=True)
class Inactive:
    """A repo-owned file that does not extend its base, so the tool never reads what a pull wrote."""

    tool: str
    file: str
    base: str

    def __str__(self) -> str:
        return f"layering inactive for {self.tool}: {self.file} does not extend {self.base}"


def inactive_layering() -> list[Inactive]:
    """Every present root file that does not extend its base. An absent file is not here: it is a stub
    `pull` will write, which is drift of a different kind and has its own line in the report."""
    return [
        Inactive(layer.tool, file.as_posix(), layer.base_path)
        for layer in active_layers()
        for file in root_files(layer)
        if file.is_file() and not extends_base(layer, file)
    ]


def gitignore_hides_repo_tasks(c: Context) -> bool:
    """Whether git would ignore a new file in `.repo-tasks/` — a `.gitignore` line such as `.*`, which
    measured on git 2.56.1 hides new files there from `git ls-files --others --exclude-standard`. The
    bases would then never be staged by a habitual `git add .`, and the next clone would have none.
    A tracked file is never reported ignored, so a repo that already committed them is clear."""
    probe = f"{REPO_TASKS_DIR}/{RUFF.base}"
    return c.run(f"git check-ignore -q -- {probe}", hide=True, warn=True).exited == 0


GITIGNORE_FIX = f"add `!/{REPO_TASKS_DIR}/` to .gitignore after the line that hides it, then `git add {REPO_TASKS_DIR}`"


# ---------------------------------------------------------------------------------------------
# Migration: from a file shipped whole to a file that extends the base.
# ---------------------------------------------------------------------------------------------


def _flatten(data: object, prefix: str = "") -> dict[str, object]:
    if isinstance(data, dict) and data:
        flat: dict[str, object] = {}
        for key, value in cast(dict[str, object], data).items():
            flat.update(_flatten(value, f"{prefix}.{key}" if prefix else key))
        return flat
    return {prefix: data}


def _short(value: object) -> str:
    shown = json.dumps(value, default=str)
    return shown if len(shown) <= 100 else f"{shown[:97]}..."


def settings_differing(layer: Layer, text: str, base_text: str) -> list[str] | None:
    """One line per setting where `text` differs from the base, or None when `text` does not parse.

    What a hand-edited root file has to carry over by hand. Lists are compared as sets of entries,
    since an added rule and a reordered list are different news; a key only in the base is reported
    too, because a file that drops it will have it back the moment it extends the base."""
    mine, base = parse_config(layer, text), parse_config(layer, base_text)
    if mine is None or base is None:
        return None
    flat_mine, flat_base = _flatten(mine), _flatten(base)
    lines: list[str] = []
    for key in sorted(flat_mine.keys() | flat_base.keys()):
        here = flat_mine.get(key, _MISSING)
        there = flat_base.get(key, _MISSING)
        if here == there:
            continue
        if there is _MISSING:
            lines.append(f"{key}: only in this file, {_short(here)}")
        elif here is _MISSING:
            lines.append(f"{key}: only in the base, {_short(there)} (it applies again once this file extends the base)")
        elif isinstance(here, list) and isinstance(there, list):
            added = [entry for entry in cast(list[object], here) if entry not in cast(list[object], there)]
            dropped = [entry for entry in cast(list[object], there) if entry not in cast(list[object], here)]
            parts = [f"adds {_short(added)}" if added else "", f"drops {_short(dropped)}" if dropped else ""]
            lines.append(f"{key}: this file {' and '.join(part for part in parts if part) or 'orders it differently'}")
        else:
            lines.append(f"{key}: this file has {_short(here)}, the base {_short(there)}")
    return lines


def _show_diff(name: str, before: str, after: str) -> None:
    print(
        "".join(
            difflib.unified_diff(
                before.splitlines(keepends=True),
                after.splitlines(keepends=True),
                fromfile=f"{name} (current)",
                tofile=f"{name} (migrated)",
            )
        ),
        end="",
    )


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Bytes, so Windows does not write CRLF into a file the repo's formatter then rejects.
    path.write_bytes(text.encode("utf-8"))


_OLD_BASE_REFERENCE: dict[str, re.Pattern[str]] = {
    "pyrefly": re.compile(
        r"""(?m)^(?P<head>[ \t]*extends[ \t]*=[ \t]*)(?P<q>["'])(?P<path>[^"'\n]*pyrefly-base\.toml)(?P=q)"""
    ),
    "biome": re.compile(r"""(?P<q>["'])(?P<path>[^"'\n]*biome-base\.json)(?P=q)"""),
}
"""The reference a file written for the old layout makes: pyrefly's `extends = "pyrefly-base.toml"` and
a Biome root's `"extends": ["../../biome-base.json"]`. Those two files were always the repo's own, so
migrating them rewrites the one path and nothing else."""


def _repoint(layer: Layer, root_file: Path, text: str) -> str | None:
    """`text` with its one reference to the old base pointed at the new one, or None where there is
    not exactly one such reference — a file that says something else is the repo's to edit."""
    pattern = _OLD_BASE_REFERENCE.get(layer.tool)
    if pattern is None:
        return None
    matches = list(pattern.finditer(text))
    if len(matches) != 1:
        return None
    match = matches[0]
    return f"{text[: match.start('path')]}{base_reference(layer, root_file)}{text[match.end('path') :]}"


def _canonical_texts(layer: Layer) -> list[str]:
    """What an unedited root file of the old shape contains: the previous shipped copy, or the new
    base itself, which a repo that ran a pull from a candidate source may hold."""
    if layer.legacy is None or layer.tool == "pyrefly":
        return []
    return [packaged_text(layer.legacy), packaged_text(layer.base)]


def _migrate_file(layer: Layer, root_file: Path) -> Literal["layered", "changed", "by-hand"]:
    """Migrate one repo-owned file, printing what it does. 'by-hand' is the only outcome that leaves
    the file not extending its base, and it is never written."""
    name = root_file.as_posix()
    if not root_file.exists():
        if not layer.seeded_by_pull:
            print(f"[configs.migrate] {name}: not here, and {layer.tool} is adopted deliberately — left alone")
            return "layered"
        stub = stub_text(layer, root_file)
        print(f"[configs.migrate] {name}: absent, writing the stub")
        _show_diff(name, "", stub)
        _write(root_file, stub)
        return "changed"
    if extends_base(layer, root_file):
        print(f"[configs.migrate] {name}: already extends {layer.base_path}")
        return "layered"
    text = root_file.read_text(encoding="utf-8").replace("\r\n", "\n")
    if text in _canonical_texts(layer):
        stub = stub_text(layer, root_file)
        print(f"[configs.migrate] {name}: the shipped copy, unedited — replacing it with the stub")
        _show_diff(name, text, stub)
        _write(root_file, stub)
        return "changed"
    repointed = _repoint(layer, root_file, text)
    if repointed is not None:
        print(f"[configs.migrate] {name}: pointing its extends at {layer.base_path}")
        _show_diff(name, text, repointed)
        _write(root_file, repointed)
        return "changed"
    print(f"[configs.migrate] {name}: has local edits and does not extend {layer.base_path} — left as it is")
    differing = settings_differing(layer, text, packaged_text(layer.base))
    if differing is None:
        print(f"[configs.migrate] {name} does not parse, so which settings differ cannot be listed")
    else:
        print(f"[configs.migrate] settings in {name} that differ from the base ({len(differing)}):")
        for line in differing:
            print(f"[configs.migrate]   {line}")
    print(f"[configs.migrate] to layer it by hand: add `{extends_line(layer, root_file)}` at the top of {name},")
    print("[configs.migrate] keep the settings listed above, and delete the rest, which the base already says")
    return "by-hand"


def _remove_superseded(layer: Layer) -> bool:
    """Delete the old root-level base once nothing extends it and it is the shipped copy it was.

    pyrefly's `pyrefly-base.toml` and Biome's `biome-base.json` used to sit at the repo root. Left
    behind after a migration they are two files that look authoritative and that nothing reads. One
    that has been edited is not deleted: it is someone's work, and `git rm` is theirs to run. Whether it
    deleted anything."""
    old = Path(layer.base)
    if not old.is_file():
        return False
    shipped = packaged_text(layer.legacy if layer.legacy is not None else layer.base)
    if old.read_text(encoding="utf-8").replace("\r\n", "\n") == shipped:
        old.unlink()
        print(f"[configs.migrate] {old.as_posix()}: the old root-level base, which nothing extends now — removed")
        return True
    print(f"[configs.migrate] {old.as_posix()} is the old root-level base and differs from what was shipped — left")
    return False


def _require_bases(layers: list[Layer]) -> None:
    missing = [layer.base_path for layer in layers if not Path(layer.base_path).is_file()]
    if missing:
        print(f"[configs.migrate] {', '.join(missing)} not here yet, so a file extending it would extend nothing")
        next_steps("inv configs.pull          # writes the shipped bases into .repo-tasks/", "inv configs.migrate")
        raise Exit(code=1)


def migrate(c: Context) -> None:
    """Move this repo's ruff, dprint, Biome and pyrefly files to the layered shape. See
    `configs.migrate`, which is this with its docstring."""
    layers = active_layers()
    _require_bases(layers)
    by_hand: list[str] = []
    changed = False
    for layer in layers:
        outcomes = [(_migrate_file(layer, file), file) for file in root_files(layer)]
        changed = changed or any(outcome == "changed" for outcome, _ in outcomes)
        by_hand += [file.as_posix() for outcome, file in outcomes if outcome == "by-hand"]
        if layer.tool in {"pyrefly", "biome"} and all(outcome != "by-hand" for outcome, _ in outcomes):
            changed = _remove_superseded(layer) or changed
    if gitignore_hides_repo_tasks(c):
        print(f"[configs.migrate] warning: .gitignore hides new files in {REPO_TASKS_DIR}/ from git status")
        next_steps(GITIGNORE_FIX)
    if by_hand:
        next_steps(f"layer {', '.join(by_hand)} by hand as listed above, then inv configs.migrate again")
        raise Exit(code=1)
    if not changed:
        print("[configs.migrate] nothing to change")
        return
    next_steps(
        "git diff                 # review it; commit it on its own, apart from the bump",
        "inv doctor               # confirms each tool loads its base",
    )
