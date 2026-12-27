"""Canonical tool config distribution, shipped as package data.

A fix or improvement lands once and reaches every consumer deliberately (a pinned dependency
bump), instead of being hand-copied and silently drifting per repo. Two shapes, by whether the tool
can extend another file:

- **Layered** — ruff, dprint, Biome and pyrefly (`layering.py`). The shipped base is written to
  `.repo-tasks/<tool>-base.<ext>` and overwritten by every pull; the tool's own canonical file in the
  repo (`ruff.toml`, `dprint.json`, `biome.json`, `pyrefly.toml`) is the repo's, extends the base, and is
  never overwritten. A pull writes the file only where it is absent.
- **Copied** — pyrightconfig.json, pytest.ini, zizmor.yml and .editorconfig, which cannot extend
  anything. Written to the repo root, verbatim but for three lines, each derived from something the
  consumer itself declares: pyrightconfig.json's `pythonVersion` from its `requires-python` and its
  `include` extended by `repo-tasks.toml`'s `[pyright] extra-include`, and pytest.ini's `anyio_mode`
  from whether its lock resolves AnyIO (see `_derive_for_project`). Everything else is byte-identical to
  the package copy.

`pull`/`diff` read from the installed package by default, or from `--source git:<url>`/`local:<path>`
to stage a candidate from elsewhere instead. The reverse direction — promoting a repo's own tuned
config into the shipped baseline — is `configs.promote` in repo-tasks' own `tasks.py`, not exported
here. `configs.migrate` moves a repo from the old shape, where all of these were copied whole, to the
layered one, and is never part of a pull. See `contributing/config-layering.md`.

This module also owns the other half of what a consumer snapshots: the `repo-tasks-quality`
dependency manifest. `ensure_deps` splices it in, `diff` reports what a consumer has fallen behind
on, and `require_tool` — imported by the gate steps in `quality.py`/`testing.py` — turns a missing
binary into the command that fixes it. All three read the same packaged `pyproject.toml`, so there
is one manifest and no second list to keep in step."""

import difflib
import fnmatch
import json
import re
import shutil
import subprocess
import tempfile
import tomllib
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import NoReturn, cast

from invoke import Context, Exit, task

from .layering import (
    ALL_BASES,
    DPRINT,
    PYREFLY,
    REPO_TASKS_DIR,
    RUFF,
    Inactive,
    Layer,
    active_layers,
    inactive_layering,
    root_files,
    stub_text,
)
from .layering import migrate as migrate_layering
from .nextsteps import next_steps
from .projects import (
    locked_dev_packages,
    pyright_extra_include,
    pyright_unchecked,
    python_floor,
    tracked_files,
)
from .refusal import Refusal
from .typecheck import PYREFLY_CONFIG, project_includes, uses_pyrefly

# The files copied whole into the repo root. The layered four are not here: they are `layering.py`'s,
# written into `.repo-tasks/` and extended by a repo-owned file. A file belongs in this list only because
# its tool cannot extend another (pytest, zizmor, editorconfig) or because the extension does not carry
# what matters (pyright's `include`); see contributing/config-layering.md.
_CONFIG_FILES = [
    "pyrightconfig.json",
    "pytest.ini",
    "zizmor.yml",
    ".editorconfig",
]


def _config_files() -> list[str]:
    """Every file copied whole into this repo's root. One answer for `pull` and for the drift report,
    so a file `pull` would not write is never reported as missing."""
    return list(_CONFIG_FILES)


def _layers() -> list[Layer]:
    """The layered configs this repo gets — Biome's only where it declares a JavaScript root, the
    rule `javascript_roots` was introduced under: a Python-only repo must not gain a file it never
    reads and would have to commit."""
    return active_layers()


PROMOTABLE_FILES = [RUFF.base, DPRINT.base, PYREFLY.base, *_CONFIG_FILES]
"""What `configs.promote`, in this repo's own `tasks.py`, can carry root -> package: the three bases
every repo gets, from `.repo-tasks/`, and the copied files. Biome's base is left out the way it always
was: this repo declares no JavaScript, so there is no pulled copy to promote and the shipped one is
edited in place."""


def repo_path(name: str) -> Path:
    """Where a shipped file lives in a repo: `.repo-tasks/<name>` for a base, the root for the rest.
    Public because `configs.promote` reads from it."""
    return Path(REPO_TASKS_DIR) / name if name in ALL_BASES else Path(name)


_SOURCE_HELP = "Override the config source: git:<url> or local:<path> (default: the installed repo_tasks package)"

_BARE_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+")

_DEPENDENCY_GROUPS_RE = re.compile(r"^[ \t]*\[dependency-groups\][ \t]*$", re.MULTILINE)
_TABLE_HEADER_RE = re.compile(r"^[ \t]*\[", re.MULTILINE)
_DEV_KEY_RE = re.compile(r"^[ \t]*(?P<key>dev|\"dev\"|'dev')[ \t]*=[ \t]*\[", re.MULTILINE)

_DUMMY_PYPROJECT_TEMPLATE = """\
[project]
name = "{name}"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = []

[tool.uv]
package = false

[dependency-groups]
dev = [
{deps}
]
"""


def _source_dir(source: str | None) -> Path:
    """Where the canonical files are read from. Only the `git:` form allocates anything, which is
    why the lifetime is a separate concern — see `_staged_source`."""
    if source is None:
        return Path(str(resources.files("repo_tasks"))) / "configs"
    if source.startswith("git:"):
        url = source.removeprefix("git:")
        clone_dir = Path(tempfile.mkdtemp(prefix="repo-tasks-configs-"))
        subprocess.run(["git", "clone", "--depth", "1", url, str(clone_dir)], check=True)
        return clone_dir
    if source.startswith("local:"):
        return Path(source.removeprefix("local:")).expanduser()
    raise Refusal(f"--source must start with 'git:' or 'local:', got {source!r}")


@contextmanager
def _staged_source(source: str | None) -> Generator[Path]:
    """`_source_dir`, plus removing the shallow clone the `git:` form makes.

    Nothing removed it before, so every `configs.pull --source git:<url>` left a clone of that repo
    in the temp directory for the life of the machine. The other two forms own nothing — the
    packaged directory and a path the caller named are not ours to delete — which is why the
    cleanup is keyed on the prefix rather than on "was it temporary".

    A wrapper rather than making `_source_dir` itself the context manager: the resolution is what
    both this repo's own tests and its integration tier ask for by path, including at module scope,
    and a `with` is not available there."""
    src_dir = _source_dir(source)
    try:
        yield src_dir
    finally:
        if source is not None and source.startswith("git:"):
            shutil.rmtree(src_dir, ignore_errors=True)


# The lines in the shipped configs that are correct for some consumers and wrong for others. Each
# is anchored to a whole line including its newline, so removing one leaves no blank behind and no
# dangling comma in the JSON (each sits between other keys, never last).
_PYTHON_VERSION_RE = re.compile(r'^(?P<indent>[ \t]*)"pythonVersion": "[^"]*",\n', re.MULTILINE)
_ANYIO_MODE_RE = re.compile(r"^anyio_mode = auto\n", re.MULTILINE)
# pyrightconfig.json's `include`, which the shipped file keeps on one line. Extended rather than
# removed: a consumer's `[pyright] extra-include` entries are appended to the shipped globs.
_INCLUDE_RE = re.compile(r'^(?P<indent>[ \t]*)"include": \[(?P<items>[^\]\n]*)\],\n', re.MULTILINE)


def _extend_include(text: str, extra: list[str]) -> str:
    """`text` with `extra` appended to its `include` line, each JSON-quoted. Unchanged when there
    is nothing to add, so a consumer declaring nothing gets the shipped line byte for byte."""
    if not extra:
        return text
    added = ", ".join(json.dumps(entry) for entry in extra)
    return _INCLUDE_RE.sub(lambda m: f'{m["indent"]}"include": [{m["items"]}, {added}],\n', text, count=1)


def include_entries(text: str) -> list[str] | None:
    """The `include` globs a pyrightconfig.json's text declares, or None when the line is not in
    the shape the shipped file writes. Read with the derivation's own pattern rather than a JSON
    parser, since the file carries comments."""
    match = _INCLUDE_RE.search(text)
    return cast(list[str], json.loads(f"[{match['items']}]")) if match else None


def _project_resolves_anyio(root: Path) -> bool:
    """Whether the venv this project develops in has AnyIO, and so whether its pytest will
    recognise the `anyio_mode` key at all.

    The lock rather than an import check, deliberately: `importlib.util.find_spec` would answer for
    whichever interpreter is running repo_tasks, and for a consumer installing this package as a
    global `uv tool` that is the tool's own environment — which carries AnyIO via
    bump-my-version -> httpx2 and would therefore answer "yes" for every consumer, including the
    ones whose venv has none. The lock is a fact about the target project, needs no interpreter,
    and is readable before any venv exists (pull runs during bootstrap). Only what the lock
    installs for development counts: AnyIO behind an extra nobody syncs made pytest stop on
    "Unknown config option". See contributing/test-tiers.md, the `anyio_mode` section."""
    return "anyio" in locked_dev_packages(root)


def _derive_for_project(name: str, text: str, root: Path) -> str:
    """A canonical config file's text with its per-consumer lines resolved against `root`.

    Derivation, not preservation: the result stays fully determined by the packaged copy plus
    something the project itself declares, so `diff` applies this same function before comparing and
    a correctly-derived file never reports drift — and "why does this repo's config differ" keeps
    one answer. A pull that preserved hand-edits would give that question two, and leave `diff`
    nothing to check against. Every other shipped file is still copied verbatim."""
    if name == "pyrightconfig.json":
        text = _extend_include(text, pyright_extra_include(root))
        floor = python_floor(root)
        if floor is None:
            return _PYTHON_VERSION_RE.sub("", text)
        return _PYTHON_VERSION_RE.sub(lambda m: f'{m.group("indent")}"pythonVersion": "{floor}",\n', text)
    if name == "pytest.ini" and not _project_resolves_anyio(root):
        return _ANYIO_MODE_RE.sub("", text)
    return text


def restore_derived_lines(root_text: str, package_text: str) -> str | None:
    """`root_text` with every derived line put back to the packaged copy's own value — or None when
    the two disagree about whether such a line is present at all. `include` is one of them since
    consumers can extend it: without restoring it, promoting from a repo that declares
    `[pyright] extra-include` would ship its trees as everyone's, the bug that made `include` verbatim
    in the first place.

    The guard for the promote direction (`configs.promote` in this repo's tasks.py). `pull` resolves
    those lines against whatever the repo running it declares, so promoting a root file verbatim
    would ship *this* repo's floor, and its AnyIO situation, to every consumer as the new canonical
    value — reintroducing "one repo decides everyone's floor", the exact bug the derivation exists
    to end, by the back door. Everything else in the file promotes normally.

    None rather than a guess when a line is present on one side only: that means the promoting repo
    declares no floor (or no AnyIO) while the package declares one, and nothing here knows where in
    the file to re-insert the missing line. The caller refuses and says so."""
    for pattern in (_PYTHON_VERSION_RE, _ANYIO_MODE_RE, _INCLUDE_RE):
        root_match = pattern.search(root_text)
        package_match = pattern.search(package_text)
        if (root_match is None) != (package_match is None):
            return None
        if root_match is not None and package_match is not None:
            root_text = root_text[: root_match.start()] + package_match.group(0) + root_text[root_match.end() :]
    return root_text


def _own_pyproject_data() -> dict[str, object]:
    """The real pyproject.toml this repo_tasks install came from — force-included as package data
    for a real (non-editable) install (see [tool.hatch.build.targets.wheel.force-include]), but an
    editable dev install (this repo's own dev loop) never runs that build step, so fall back to the
    literal source-tree file two levels up from the installed package (src/repo_tasks/../.. is the
    repo root) in that case."""
    packaged = resources.files("repo_tasks") / "pyproject.toml"
    if packaged.is_file():
        return tomllib.loads(packaged.read_text(encoding="utf-8"))
    fallback = Path(str(resources.files("repo_tasks"))).parent.parent / "pyproject.toml"
    return tomllib.loads(fallback.read_text(encoding="utf-8"))


def _quality_deps() -> list[str]:
    """The exact version-constrained dependency strings repo-tasks itself uses and tests its
    quality tooling against (dependency-groups.quality) — the single source of truth `ensure_deps`
    injects into a consumer, never a second hand-maintained list."""
    groups = cast(dict[str, object], _own_pyproject_data()["dependency-groups"])
    return cast(list[str], groups["repo-tasks-quality"])


def _bare_name(spec: str) -> str:
    match = _BARE_NAME_RE.match(spec)
    return match.group(0).lower() if match else spec.lower()


def unreadable_pyproject() -> str | None:
    """A sentence saying this project's pyproject.toml does not parse, or None when it does or
    there is none — for `ensure_deps` and `diff` to stop on, and for `consumers.diff` to report as
    one consumer's line rather than dying on.

    Every dev-group reader here goes through tomllib, so an unparseable file used to surface as a
    `TOMLDecodeError` traceback from whichever helper touched it first. The people who would meet
    that are mostly the victims of the bug that moved these readers to tomllib: until 2026-09-26
    `ensure_deps` could splice entries into the middle of a `"pkg[extra]"` string and leave exactly
    such a file behind, so the likely cause is named rather than left to be inferred. Checked up
    front rather than caught around each reader, which would put the same handler in five places."""
    pyproject_path = Path("pyproject.toml")
    if not pyproject_path.exists():
        return None
    try:
        tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as error:
        return (
            f"pyproject.toml does not parse as TOML ({error}), so nothing was read or written. An older "
            'repo-tasks configs.ensure-deps left files like this by splicing entries inside a "pkg[extra]" '
            "string — `git diff pyproject.toml` shows it if so, and restoring the file fixes it."
        )
    return None


def _own_project_name() -> str | None:
    """This project's own `[project] name`, normalised the way a dependency spec's bare name is —
    or None where there is no pyproject.toml, no `[project]` table, or no name in it.

    Read from the file rather than from `_derive_project_name`, which answers a different question:
    that one derives a name for a pyproject.toml that does not exist yet, from the git remote. Here
    the file exists and has already named itself, and the git remote can disagree with it."""
    pyproject_path = Path("pyproject.toml")
    if not pyproject_path.exists():
        return None
    project = cast(dict[str, object], tomllib.loads(pyproject_path.read_text(encoding="utf-8")).get("project", {}))
    name = project.get("name")
    return _bare_name(name) if isinstance(name, str) else None


def _self_referential_dep() -> str | None:
    """The `repo-tasks-quality` entry naming the project this is running in, if there is one.

    The manifest lists `invoke-stubs`, and that package's own repository is a consumer of this one —
    so `configs.diff` run there reported its dev group missing `invoke-stubs` and the next-steps
    block prescribed `configs.ensure-deps`, which would splice a dependency on that repo's own git
    remote into its `dependency-groups.dev`. Not hypothetical: that repo's pyproject.toml records
    the entry being removed by hand each time, with a comment explaining that taking the published
    build as a dev dependency would shadow the working tree under test with whatever `main` last
    released.

    Derived by comparing names rather than carrying an exclusion list, because a list would be a
    second place to remember something — the same argument `_quality_deps` makes for sourcing the
    manifest from this repo's own pyproject.toml instead of a hand-kept copy. Any future manifest
    entry whose repo consumes this one is covered without an edit.

    This repo is unaffected and always was: it solves the same problem a different way, with
    `dev = [{ include-group = "repo-tasks-quality" }]`, so the manifest never names it. The case was
    understood one layer down — `_declared_dev_specs`' docstring records exactly that shape — and
    unhandled one layer up until 2026-09-13. See contributing/type-checking.md, "`invoke-stubs`, and
    why it is a separate distribution"."""
    own = _own_project_name()
    if own is None:
        return None
    return next((dep for dep in _quality_deps() if _bare_name(dep) == own), None)


def _applicable_quality_deps() -> list[str]:
    """`repo-tasks-quality` minus any entry naming this project itself — the list that actually
    applies here, and what both `ensure_deps` and the drift report work from.

    `_quality_deps` stays the unfiltered manifest: it is the source of truth this repo authors and
    tests against, and the two are only ever different in a consumer that is itself an entry."""
    excluded = _self_referential_dep()
    return [dep for dep in _quality_deps() if dep != excluded]


def quality_dep_names() -> list[str]:
    """The bare names of the `repo-tasks-quality` entries that apply to this project, in manifest
    order — what `deps.check-currency` looks up in the lock. Public so that task reads the manifest
    through the same self-exclusion `ensure_deps` and `diff` apply, rather than a second reader of
    it."""
    return [_bare_name(dep) for dep in _applicable_quality_deps()]


def _report_self_exclusion(excluded: str | None) -> None:
    """Say when an entry was skipped, rather than letting it look absent from the manifest.

    Silence would be the worse failure of the two this fixes. Before, the report named a missing
    entry and prescribed a command that must not be run; a silent skip would instead leave a reader
    wondering whether the manifest still carries the entry at all, in the one repo whose maintainer
    needs to know that it does.

    Takes the entry rather than re-deriving it, the same shape as `_report_unconstrained`, because
    `ensure_deps` bootstrapping a repo from nothing has no pyproject.toml to derive it from and has
    to pass the name it just derived from the git remote."""
    if excluded is None:
        return
    print(
        f"[configs] skipping the repo-tasks-quality entry {_bare_name(excluded)!r}: this project is "
        "that package, and depending on its published build would shadow the working tree under test"
    )


def _version_clauses(spec: str) -> frozenset[str]:
    """The version clauses of a dependency spec, whitespace-normalised — `{"!=2.15.1.2"}` for
    `hadolint-py != 2.15.1.2`, and empty for a bare `hadolint-py`.

    Compared as a set of strings rather than resolved with `packaging.SpecifierSet`, which would be
    the general answer but is not a declared dependency here (only a transitive one) and is not
    needed: every entry in `repo-tasks-quality` is authored in this repo and spliced into a consumer
    verbatim by `ensure_deps`, so the strings on both sides are the same strings. Whitespace is
    normalised because that is the one difference a human retyping an entry actually introduces."""
    body = spec.split(";", 1)[0]  # an environment marker is not a version constraint
    body = re.sub(r"\[[^\]]*\]", "", body)  # nor are extras
    match = _BARE_NAME_RE.match(body.strip())
    tail = body.strip()[match.end() :] if match else ""
    return frozenset(part.replace(" ", "") for part in tail.split(",") if part.strip())


def _declared_dev_specs(path: Path) -> dict[str, frozenset[str]]:
    """This project's own `dependency-groups.dev`, as bare name -> version clauses, following
    `include-group` references.

    Read with tomllib because a reader over the array's *text* gets two shapes wrong, and both are
    real: repo-tasks' own `dev = [{ include-group = "repo-tasks-quality" }, ...]` reads as declaring
    nothing, and a consumer's `"pkg[extra]"` closes the array early. `ensure_deps` shared that text
    reader until 2026-09-26 and now calls this instead, keeping the text only for where to write —
    so this is the single answer to "what is already declared" that both commands work from."""
    groups = cast(dict[str, list[object]], tomllib.loads(path.read_text(encoding="utf-8")).get("dependency-groups", {}))
    specs: dict[str, frozenset[str]] = {}
    seen: set[str] = set()

    def walk(group: str) -> None:
        if group in seen:  # a cyclic include-group would otherwise recurse forever
            return
        seen.add(group)
        for entry in groups.get(group, []):
            if isinstance(entry, str):
                specs[_bare_name(entry)] = _version_clauses(entry)
            elif isinstance(entry, dict):
                included = cast(dict[str, object], entry).get("include-group")
                if isinstance(included, str):
                    walk(included)

    walk("dev")
    return specs


def _declared_dev_names(path: Path) -> set[str]:
    """Bare package names this project's own `dependency-groups.dev` resolves to."""
    return set(_declared_dev_specs(path))


def _missing_quality_deps() -> list[str]:
    """`repo-tasks-quality` entries this project's dev group does not declare — the drift that
    makes an additive change here a breaking change there. `ensure_deps` is one-shot and nothing
    re-runs it, so a consumer's group is a snapshot from whenever it was last bootstrapped while
    the gate reading it is live (see contributing/consumer-sweep.md)."""
    canonical = _applicable_quality_deps()
    pyproject_path = Path("pyproject.toml")
    declared = _declared_dev_names(pyproject_path) if pyproject_path.exists() else set[str]()
    return [_bare_name(dep) for dep in canonical if _bare_name(dep) not in declared]


def _unconstrained_quality_deps() -> list[str]:
    """Manifest entries this project declares by name but **without the version constraint the
    manifest puts on them** — the drift a bare-name comparison structurally cannot see.

    Found 2026-09-06, by hitting it: `hadolint-py` gained `!=2.15.1.2` here because that release's
    macOS wheel is a corrupt zip, and every consumer already declaring a bare `hadolint-py` was
    reported as up to date. So the fix reached nobody — `configs.diff` said "up to date" and
    `ensure_deps` saw the name present and did nothing. A ceiling added for a security advisory
    would have propagated exactly as badly, which is what makes this worth reporting rather than a
    one-off.

    Reported as full entries, since the whole point is the constraint the bare name omits. A
    consumer that carries the manifest's clauses *plus* its own tighter ones is not drift — the
    check is containment, not equality, so a deliberate extra pin does not flag forever."""
    pyproject_path = Path("pyproject.toml")
    if not pyproject_path.exists():
        return []
    declared = _declared_dev_specs(pyproject_path)
    drifted: list[str] = []
    for dep in _applicable_quality_deps():
        required = _version_clauses(dep)
        carried = declared.get(_bare_name(dep))
        if required and carried is not None and not required <= carried:
            drifted.append(dep)
    return drifted


# Every binary this package shells out to that the manifest supplies, mapped to the
# `repo-tasks-quality` entry providing it. Mostly gate steps; `act` is the exception and belongs
# here for the same reason as the rest — the manifest is what installs it, so the manifest is what
# the message has to name. A tool no dependency group can supply (`gh`, `zensical`, `docker`,
# `helm`) is deliberately absent and gets its own preflight where it is used, since this one's
# remediation would send its reader to sync a group that will never contain it.
# Spelled out rather than derived: five of the ten distributions are named differently from the
# tool they install (`shfmt-py` -> `shfmt`), and the whole point of the message is to name the
# entry a consumer has to add. test_configs.py asserts every value is really in the manifest.
_GATE_TOOL_DISTRIBUTIONS = {
    "act": "act-bin",
    "actionlint": "actionlint-py",
    "basedpyright": "basedpyright",
    "dprint": "dprint-py",
    "hadolint": "hadolint-py",
    "pyrefly": "pyrefly",
    "pytest": "pytest",
    "ruff": "ruff",
    "shellcheck": "shellcheck-py",
    "shfmt": "shfmt-py",
    "zizmor": "zizmor",
}

_DEV_GROUP_FIX = (
    "repo-tasks configs.ensure-deps  # splice in whatever repo-tasks-quality has grown since",
    "inv deps.lock                   # re-resolve uv.lock, then review the diff",
    "inv venv.sync",
)


# Tools already warned about in this process, so one gate run says it once rather than per step.
_warned_tools: set[str] = set()


def _warn_if_undeclared(tool: str) -> None:
    """Say so when a gate binary runs only because it is on PATH from outside this project.

    `require_tool` asks `shutil.which`, which answers "can I run this here" — and that is a
    different question from "will CI be able to run it", which is the one the drift actually
    breaks. The two diverge on exactly one kind of machine: a developer workstation with the tools
    installed user-wide. Measured on this package's own 2026-09-06, with the project venv taken off
    PATH, four of the eight gate binaries — `dprint`, `shellcheck`, `shfmt`, `actionlint` — still
    resolved from `~/.local/bin`, so the preflight below could not fire for any of them however
    stale a consumer's dev group was. `actionlint` is in that set, and `actionlint` is the tool
    whose missing entry caused the 2026-08-24 incident the preflight was written for.

    A warning rather than a failure, deliberately. A consumer relying on a system-installed tool
    instead of the dev group is unusual but not wrong, and turning that into a hard stop would
    change the gate's verdict for every consumer whose group is behind — a default change with the
    blast radius the `REPO_TASKS_RUN_REPORT` argument was about. What was actually missing is that
    nobody could *see* the state; this makes it visible where it is created and leaves the verdict
    alone. CI has only the venv, so CI still fails the honest way."""
    missing = _missing_quality_deps()
    if _bare_name(_GATE_TOOL_DISTRIBUTIONS.get(tool, tool)) not in missing or tool in _warned_tools:
        return
    outside = {
        name: distribution
        for name, distribution in _GATE_TOOL_DISTRIBUTIONS.items()
        if _bare_name(distribution) in missing and shutil.which(name) is not None
    }
    _warned_tools.update(outside, {tool: tool})
    found = ", ".join(f"{name} ({shutil.which(name)})" for name in outside)
    print(
        f"[configs] running from outside this project: {found}. "
        f"dependency-groups.dev does not declare {', '.join(sorted(outside.values()))}. This gate passes here "
        "and will fail in CI, which has only the project's own environment."
    )
    next_steps(*_DEV_GROUP_FIX)


def require_tool(tool: str) -> None:
    """Preflight a gate step's binary, stopping with the command that fixes it instead of leaving
    the caller the shell's bare exit 127.

    The failure this exists for, measured 2026-08-24: `quality.workflow_check` and its `actionlint`
    entry landed together, every consumer's dev group was a snapshot from before the entry existed,
    and CI failed with `actionlint: command not found` on every push for a day with nothing linking
    the message back to the drift that caused it."""
    if shutil.which(tool) is not None:
        _warn_if_undeclared(tool)
        return
    distribution = _GATE_TOOL_DISTRIBUTIONS.get(tool, tool)
    if not Path(".venv").is_dir():
        print(f"[configs] {tool} not found on PATH, and this project has no .venv yet to hold it.")
        next_steps("inv venv.sync")
        raise Exit(code=1)
    print(
        f"[configs] {tool} not found on PATH — {distribution} is not installed in this project's "
        "environment. repo-tasks ships it in the repo-tasks-quality manifest, so either this "
        "project's dependency-groups.dev is behind that manifest or .venv is out of sync with the lock."
    )
    next_steps(*_DEV_GROUP_FIX)
    raise Exit(code=1)


_REPORTED_LINES = 6

# A tool's table in pyproject.toml, and the shipped file that takes precedence over it.
_SHADOWED_TABLES = (
    ("ruff", "ruff.toml"),
    ("pytest", "pytest.ini"),
    ("basedpyright", "pyrightconfig.json"),
    ("pyright", "pyrightconfig.json"),
)


def _report_dropped_lines(name: str, before: str, after: str) -> None:
    """Name what a pull removed from a file the repo already had. A pull overwrites, so a line a
    repo added itself goes with it: one consumer lost a pytest marker that way and only found out
    when its opt-in tier failed to collect."""
    kept = set(after.splitlines())
    dropped = [line for line in before.splitlines() if line.strip() and line not in kept]
    if not dropped:
        return
    print(f"[configs.pull] {name}: {len(dropped)} line(s) this repo had are gone (git diff {name}):")
    for line in dropped[:_REPORTED_LINES]:
        print(f"[configs.pull]     {line.strip()}")
    if len(dropped) > _REPORTED_LINES:
        print(f"[configs.pull]     ... and {len(dropped) - _REPORTED_LINES} more")


def _report_shadowed_tables(root: Path) -> None:
    pyproject = root / "pyproject.toml"
    if not pyproject.exists() or unreadable_pyproject() is not None:
        return
    tools = cast(dict[str, object], tomllib.loads(pyproject.read_text(encoding="utf-8")).get("tool", {}))
    for tool, name in _SHADOWED_TABLES:
        if tool in tools and (root / name).exists():
            print(f"[configs.pull] pyproject.toml's [tool.{tool}] is ignored: {name} takes precedence over it")


def _write_file(path: Path, text: str) -> None:
    """Write `text` as UTF-8 with LF, creating the folder. Bytes, not `write_text`: on Windows text
    mode turns every "\\n" into "\\r\\n", so a pull rewrote all seven files and `git status` showed
    six of them modified with no content change. The canonical copies are LF and every repo's
    .gitattributes stores LF."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


_MIGRATE_STEP = "inv configs.migrate        # moves each file to the layered shape, printing what it changes"


def _report_inactive_layering(inactive: list[Inactive], tag: str) -> None:
    for item in inactive:
        print(f"[{tag}] {item}")


@task(help={"source": _SOURCE_HELP})
def pull(c: Context, source: str | None = None):
    """Materialize the shipped configs from the canonical source into this repo.

    The bases (ruff-base.toml, dprint-base.json, pyrefly-base.toml, and biome-base.json where this
    repo declares a JavaScript root) go to `.repo-tasks/` and are overwritten. Each tool's own file
    (ruff.toml, dprint.json, biome.json) is written only where it is absent, as a stub extending its
    base, and is never overwritten: it is the repo's. pyrefly.toml is not written at all, since having
    one is what adopts pyrefly (`inv typecheck.adopt`). A repo-owned file that does not extend its base
    is reported, with `inv configs.migrate` as the next step. Pyrightconfig.json, pytest.ini,
    zizmor.yml and .editorconfig, which cannot extend anything, are written to the root, overwriting,
    verbatim except for the lines `_derive_for_project` resolves against what this project declares."""
    with _staged_source(source) as src_dir:
        for name in base_files():
            path = Path(REPO_TASKS_DIR) / name
            text = (src_dir / name).read_text(encoding="utf-8")
            before = path.read_text(encoding="utf-8") if path.exists() else ""
            _write_file(path, text)
            print(f"[configs.pull] {path.as_posix()} pulled")
            _report_dropped_lines(path.as_posix(), before, text)
        for name in _config_files():
            derived = _derive_for_project(name, (src_dir / name).read_text(encoding="utf-8"), Path())
            path = Path(name)
            before = path.read_text(encoding="utf-8") if path.exists() else ""
            _write_file(path, derived)
            print(f"[configs.pull] {name} pulled")
            _report_dropped_lines(name, before, derived)
    for layer in _layers():
        for root_file in root_files(layer):
            if layer.seeded_by_pull and not root_file.exists():
                _write_file(root_file, stub_text(layer, root_file))
                print(f"[configs.pull] {root_file.as_posix()} written, extending {layer.base_path} (it is yours now)")
    inactive = inactive_layering()
    _report_inactive_layering(inactive, "configs.pull")
    if inactive:
        next_steps(_MIGRATE_STEP)
    _report_shadowed_tables(Path())


def drifted_config_files(source: str | None) -> list[tuple[str, str, str]]:
    """Every shipped config file whose content differs from what `pull` would write here, as
    (name, current text, pulled text) — a base under `.repo-tasks/` named by its path there, and a
    repo-owned file a pull would create (an absent ruff.toml) with its stub as the pulled text. A
    repo-owned file that exists is never here, whatever it says; one that does not extend its base is
    `inactive_layering`'s. Reads the tree it is standing in and writes nothing.

    Split out of `_diff_config_files` 2026-09-13 so `consumers.diff` can ask which files drifted
    without printing a unified diff of each: across five consumers that is the difference between a
    report and a wall of text. Public because it is the one thing another module in this package
    needs from here, and private-by-underscore siblings around it are the ones that are not."""
    drift: list[tuple[str, str, str]] = []
    with _staged_source(source) as src_dir:
        for name in base_files():
            path = Path(REPO_TASKS_DIR) / name
            src_text = (src_dir / name).read_text(encoding="utf-8")
            dst_text = path.read_text(encoding="utf-8") if path.exists() else ""
            if src_text != dst_text:
                drift.append((path.as_posix(), dst_text, src_text))
        for name in _config_files():
            src_text = _derive_for_project(name, (src_dir / name).read_text(encoding="utf-8"), Path())
            dst_path = Path(name)
            dst_text = dst_path.read_text(encoding="utf-8") if dst_path.exists() else ""
            if src_text != dst_text:
                drift.append((name, dst_text, src_text))
    drift.extend(
        (root_file.as_posix(), "", stub_text(layer, root_file))
        for layer in _layers()
        for root_file in root_files(layer)
        if layer.seeded_by_pull and not root_file.exists()
    )
    return drift


def base_files() -> list[str]:
    """The shipped bases this repo gets, by their names in the package and in `.repo-tasks/`."""
    return [layer.base for layer in _layers()]


@dataclass(frozen=True)
class Drift:
    """What one repo has fallen behind the shipped configs and the manifest on.

    The things `diff` already reported, as data rather than as printed lines, so a caller measuring
    several repos can lay them side by side. `diff` keeps printing; this is what it prints *about*."""

    config_files: list[str]
    missing_deps: list[str]
    unconstrained_deps: list[str]
    skipped_self: str | None
    inactive_layering: list[Inactive] = field(default_factory=list[Inactive])
    """Repo-owned ruff/dprint/Biome/pyrefly files that do not extend their base. Not a stale file: the
    tool simply never reads what a pull wrote, which is how a repo stays on an old copy unnoticed."""

    @property
    def clean(self) -> bool:
        return not (self.config_files or self.missing_deps or self.unconstrained_deps or self.inactive_layering)


def drift_summary(source: str | None = None) -> Drift:
    """Everything `configs.diff` reports about the tree this is standing in, without printing any of
    it. Reads only — no pull, no ensure-deps, nothing written anywhere.

    Added 2026-09-13 for `consumers.diff`, which needs the same four answers for five repos and a
    report rather than one repo and a wall of unified diffs. Here rather than in that module because
    this is where what "behind" means is defined, and a second definition would be the hand-kept
    second list this package keeps arguing against."""
    return Drift(
        config_files=[name for name, _current, _pulled in drifted_config_files(source)],
        missing_deps=_missing_quality_deps(),
        unconstrained_deps=_unconstrained_quality_deps(),
        skipped_self=_self_referential_dep(),
        inactive_layering=inactive_layering(),
    )


def _diff_config_files(source: str | None) -> bool:
    drift = drifted_config_files(source)
    for name, dst_text, src_text in drift:
        print(f"[configs.diff] {name} differs:")
        lines = difflib.unified_diff(
            dst_text.splitlines(keepends=True),
            src_text.splitlines(keepends=True),
            fromfile=f"{name} (current)",
            tofile=f"{name} (pulled)",
        )
        print("".join(lines))
    return bool(drift)


def _report_unconstrained(drifted: list[str]) -> None:
    """Print the entries whose constraint this project is missing, and the exact edit that fixes
    each — a hand edit, deliberately.

    `ensure_deps` could rewrite the line instead, and that was considered and rejected: its
    documented contract is "additive only: never touches an entry already present", which is what
    makes it safe to run at any time, and quietly rewriting a dependency line the consumer owns is
    not what that promises. This is also rare by construction — it fires only when the manifest
    gains or changes a constraint, which happened for the first time on 2026-09-06 — so a one-line
    edit named precisely beats a rewrite that has to be trusted on every future run."""
    if not drifted:
        return
    print(
        "[configs] dependency-groups.dev declares these without the version constraint the "
        f"repo-tasks-quality manifest puts on them: {', '.join(_bare_name(d) for d in drifted)}"
    )
    for dep in drifted:
        print(f'[configs]   edit dependency-groups.dev: "{_bare_name(dep)}" -> "{dep}"')


@task(help={"source": _SOURCE_HELP})
def diff(c: Context, source: str | None = None):
    """Show what `configs.pull` would change, without writing anything.

    Any repo-tasks-quality entry this project's dependency-groups.dev is missing, or declares
    without the manifest's version constraint, is shown too. Exits nonzero if anything differs.

    All of it in one command deliberately: a consumer snapshots the shipped config files and the
    dependency manifest at the same moment and drifts from both the same way, so the check that
    already reports a stale pyrightconfig.json is the one place a stale dev group should surface
    too — rather than being discovered from a gate step's exit 127 hours later in CI.

    The constraint half was added 2026-09-06, after the name-only comparison let a real fix reach
    nobody: `hadolint-py` gained `!=2.15.1.2` because that release's macOS wheel is a corrupt zip,
    and every consumer already declaring a bare `hadolint-py` was told it was up to date."""
    if (problem := unreadable_pyproject()) is not None:
        raise Exit(f"[configs.diff] {problem}")
    changed = _diff_config_files(source)
    inactive = inactive_layering()
    _report_inactive_layering(inactive, "configs.diff")
    _report_self_exclusion(_self_referential_dep())
    missing = _missing_quality_deps()
    unconstrained = _unconstrained_quality_deps()
    if missing:
        print(f"[configs.diff] dependency-groups.dev is missing: {', '.join(missing)}")
    _report_unconstrained(unconstrained)
    if not changed and not inactive and not missing and not unconstrained:
        print("[configs.diff] up to date")
        return
    steps: list[str] = []
    if changed:
        steps.append("inv configs.pull                # overwrite the drifted files with the canonical copies")
    if inactive:
        steps.append(_MIGRATE_STEP)
    if unconstrained:
        steps.append("edit the entries named above by hand — ensure-deps is additive and will not rewrite them")
    if missing or unconstrained:
        steps.extend(_DEV_GROUP_FIX)
    next_steps(*steps)
    raise Exit(code=1)


@task
def migrate(c: Context):
    """Move this repo's ruff, dprint, Biome and pyrefly files to the layered shape.

    In the old shape each was shipped whole and overwritten by every pull; in the layered one the
    repo's own file extends the base in `.repo-tasks/`. Explicit and never part of `pull` or the
    gate, because it rewrites files the repo owns. It prints a diff before it writes each one, and a
    second run changes nothing.

    Per file: a root file that equals the shipped copy becomes the stub; an absent one is written as
    the stub (not pyrefly's, which `inv typecheck.adopt` writes); a pyrefly.toml or biome.json that
    already extended the old root-level base is pointed at the new one, and that base removed if
    nobody edited it; a file with local edits is **left untouched** and the settings that differ from
    the base are listed so they can be moved by hand, and the task then exits 1. Needs the bases
    already in `.repo-tasks/` (`inv configs.pull`). Never touches `.gitignore`, but says when it
    would hide `.repo-tasks/`. See contributing/config-layering.md."""
    migrate_layering(c)


def _derive_project_name(c: Context) -> str:
    """git remote's repo name, falling back to the current directory's name if there's no remote
    (or no git repo at all) — normalized to a valid project name."""
    result = c.run("git config --get remote.origin.url", hide=True, warn=True)
    if result.ok and result.stdout.strip():
        name = result.stdout.strip().rstrip("/").rsplit("/", 1)[-1].removesuffix(".git")
    else:
        name = Path.cwd().name
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


@dataclass(frozen=True)
class _DevArray:
    """Where `dependency-groups.dev`'s array sits in the file's own text.

    `ensure_deps` splices entries back in, and tomllib does not round-trip, so the write half needs
    offsets rather than parsed values. The *membership* half does not and no longer uses this — see
    that task for why the two answers come from different readers on purpose."""

    key_start: int
    """Offset of `dev` itself, for the empty-array rebuild that replaces the whole assignment."""
    items_start: int
    """Just inside the opening bracket."""
    items_end: int
    """Offset of the matching closing bracket."""


def _scan_past_array(text: str, start: int) -> int | None:
    """The `]` closing an array whose `[` sits just before `start`, or None if the text ends first.

    Skips everything TOML says is not structure — a comment to end of line, and all four string
    forms — so a bracket inside `"pkg[extra]"` or inside a comment cannot end the array. That is the
    whole reason this is a scan and not a regex: `dev\\s*=\\s*\\[(.*?)\\]` stops at the **first**
    `]`, which in `"pkg[extra]"` is inside a string, and `"pkg[extra]"` first in the list is the
    ordinary way a consumer pulls its own optional dependencies into development. Hit live on
    2026-09-13, where it spliced all fourteen manifest entries into the middle of `"my-project[store]"`
    and left a pyproject.toml that no longer parsed as TOML."""
    depth = 1
    i = start
    end = len(text)
    while i < end:
        ch = text[i]
        if ch == "#":
            newline = text.find("\n", i)
            i = end if newline == -1 else newline + 1
        elif text.startswith('"""', i) or text.startswith("'''", i):
            delimiter = text[i : i + 3]
            closing = text.find(delimiter, i + 3)
            i = end if closing == -1 else closing + 3
        elif ch == '"':
            i += 1
            while i < end and text[i] != '"':
                i += 2 if text[i] == "\\" else 1  # an escaped quote is content, not the close
            i += 1
        elif ch == "'":  # a literal string has no escapes at all
            closing = text.find("'", i + 1)
            i = end if closing == -1 else closing + 1
        else:
            if ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
                if depth == 0:
                    return i
            i += 1
    return None


def _dev_array(text: str) -> _DevArray | None:
    """`dependency-groups.dev`'s span, or None where this project declares no such array.

    Anchored to the `[dependency-groups]` table rather than to the first `dev = [` anywhere in the
    file, so the array written to is the same one tomllib reads for membership. `dev` is not a unique
    key in a pyproject.toml — pdm and poetry both spell their dev groups under tables of their own —
    and now that the two halves use different readers, a splice into a different array than the one
    that was measured would be a new way to be wrong rather than the old one."""
    table = _DEPENDENCY_GROUPS_RE.search(text)
    if table is None:
        return None
    next_table = _TABLE_HEADER_RE.search(text, table.end())
    key = _DEV_KEY_RE.search(text, table.end(), next_table.start() if next_table else len(text))
    if key is None:
        return None
    closing = _scan_past_array(text, key.end())
    if closing is None:
        return None
    return _DevArray(key_start=key.start("key"), items_start=key.end(), items_end=closing)


_PYRIGHT_CONFIG = Path("pyrightconfig.json")


def _checked_trees() -> list[str] | None:
    """The top-level globs the type checker in effect scans, or None when there is nothing to read
    yet (said so, not failed: a repo with neither config has not pulled). A repo that has adopted
    pyrefly is read from its own `pyrefly.toml`; any other from the shipped pyrightconfig.json."""
    if uses_pyrefly():
        trees = project_includes()
        if trees is None:
            raise Exit(f"[configs.check-include] {PYREFLY_CONFIG} has no `project-includes` array to read", code=1)
        return trees
    if not _PYRIGHT_CONFIG.exists():
        print("[configs.check-include] no pyrightconfig.json — nothing to check (`inv configs.pull` writes one)")
        return None
    trees = include_entries(_PYRIGHT_CONFIG.read_text(encoding="utf-8"))
    if trees is None:
        raise Exit("[configs.check-include] pyrightconfig.json has no one-line `include` array to read", code=1)
    return trees


def _report_uncovered_in_owned_list(uncovered: dict[str, int]) -> NoReturn:
    """The advice for a repo that owns its `project-includes`: nothing to pull, so the fix is one
    edit to that list, or a waiver for a tree left out on purpose."""
    for segment, count in sorted(uncovered.items()):
        print(f"[configs.check-include] {segment}: {count} tracked .py file(s), never checked")
    missing = [f"{segment}*" for segment in sorted(uncovered)]
    next_steps(
        f"to check them: add {json.dumps(missing)} to project-includes in {PYREFLY_CONFIG}",
        f"or, for any left out on purpose: [pyright] unchecked = {json.dumps(missing)} in repo-tasks.toml",
    )
    raise Exit(code=1)


@task(name="check-include")
def check_include(c: Context):
    """Report tracked Python that no type-checker include entry covers — code the checker never
    reads, and nothing else says so. Reads pyrefly.toml's `project-includes` where this repo has
    adopted pyrefly, pyrightconfig.json's `include` otherwise. Reads only; exits nonzero when
    anything is uncovered.

    `include` is a list of top-level globs by decision (contributing/file-discovery.md), so a new
    top-level tree is silently unchecked until someone adds it. Found twice: `examples/` here until
    it moved under `tests/fixtures/`, and `scaffoldapy`'s `template/`, unchecked since it was
    written. Matching is `fnmatch` on each file's first path segment, which is exactly how the
    shipped top-level globs select.

    Not in `quality.check`, settled 2026-09-26: a finding here is fixed by a declaration, not a code
    change, and the fix is named — `[pyright] extra-include` in `repo-tasks.toml`, then
    `inv configs.pull`. It reads the file actually in effect rather than what a pull would write, so
    an entry declared but not yet pulled is reported as exactly that.

    A tree left unchecked on purpose is declared in `[pyright] unchecked` and reported as such
    without failing — needed on this repo's first run, where `plans/` holds a plan's probe script."""
    entries = _checked_trees()
    if entries is None:
        return
    unchecked = pyright_unchecked()
    uncovered: dict[str, int] = {}
    waived: dict[str, int] = {}
    for file in tracked_files(c, "*.py"):
        segment = file.split("/", 1)[0]
        if any(fnmatch.fnmatchcase(segment, entry) for entry in entries):
            continue
        bucket = waived if any(fnmatch.fnmatchcase(segment, entry) for entry in unchecked) else uncovered
        bucket[segment] = bucket.get(segment, 0) + 1
    for segment, count in sorted(waived.items()):
        print(f"[configs.check-include] {segment}: {count} tracked .py file(s), unchecked by declaration")
    if not uncovered:
        print(f"[configs.check-include] every other tracked .py is covered by {entries}")
        return
    if uses_pyrefly():
        _report_uncovered_in_owned_list(uncovered)
    declared = set(pyright_extra_include())
    for segment, count in sorted(uncovered.items()):
        state = "declared in repo-tasks.toml but not pulled yet" if f"{segment}*" in declared else "never checked"
        print(f"[configs.check-include] {segment}: {count} tracked .py file(s), {state}")
    missing = [f"{segment}*" for segment in sorted(uncovered) if f"{segment}*" not in declared]
    if not missing:
        next_steps("inv configs.pull")
        raise Exit(code=1)
    # Both keys, not just the one that checks the tree: the first consumer run found a `plans/`
    # probe script in three repos out of five, where leaving it out is the right answer and a
    # suggestion naming only `extra-include` would have turned the gate red on it.
    entries_toml = ", ".join(json.dumps(entry) for entry in missing)
    next_steps(
        f"to check them: add [pyright] extra-include = [{entries_toml}] to repo-tasks.toml, then inv configs.pull",
        f"or, for any left out on purpose: [pyright] unchecked = [{entries_toml}] (nothing to pull)",
    )
    raise Exit(code=1)


@task
def ensure_deps(c: Context):
    """Ensure this project's pyproject.toml declares every quality-tooling dependency repo-tasks
    needs.

    They are sourced from repo-tasks' own dependency-groups.quality — never a second,
    separately-maintained list — and a minimal pyproject.toml is created first if none exists.
    Additive only: never touches an entry already present (by bare package name, ignoring version), so
    existing lock files and CI runs stay stable. Never adds `repo-tasks`/`invoke` themselves —
    those only ever belong in repo-tasks' own main dependencies; a project that wants them anyway
    is free to add them by hand. Also never adds the manifest entry naming the project it is running
    in, which would make a package depend on its own published build: see `_self_referential_dep`.
    Run `inv deps.lock` and review/commit the diff afterward — this task never touches uv.lock
    itself."""
    if (problem := unreadable_pyproject()) is not None:
        raise Exit(f"[configs.ensure-deps] {problem}")
    canonical = _applicable_quality_deps()
    pyproject_path = Path("pyproject.toml")

    if not pyproject_path.exists():
        name = _derive_project_name(c)
        # With no pyproject.toml there was no `[project] name` for `_applicable_quality_deps` to
        # compare against, so the self-reference has not been checked yet — the name just derived
        # from the git remote is the only thing that can answer it for a repo bootstrapped from
        # nothing, which is exactly the state a manifest entry's own repo starts in.
        self_entry = next((dep for dep in canonical if _bare_name(dep) == _bare_name(name)), None)
        _report_self_exclusion(self_entry)
        canonical = [dep for dep in canonical if dep != self_entry]
        deps = "\n".join(f'  "{dep}",' for dep in canonical)
        pyproject_path.write_text(
            _DUMMY_PYPROJECT_TEMPLATE.format(name=name, deps=deps), encoding="utf-8", newline="\n"
        )
        print(f"[configs.ensure-deps] created pyproject.toml (project name: {name!r})")
        for dep in canonical:
            print(f"[configs.ensure-deps] {_bare_name(dep)} added")
        tasks_py = Path("tasks.py")
        if not tasks_py.exists() and not Path("tasks").exists():
            # Bare `inv <task>` needs a tasks.py/tasks/ to find any collection at all — without
            # this, everything past this point (`inv deps.lock`, `inv quality.check`, ...) would
            # be unreachable except through the standalone `repo-tasks` script, same as
            # `configs.ensure-deps` itself was before it got nested there too.
            # repo_tasks is deliberately never added to this project's own dependencies (see
            # ensure_deps' docstring) — it's only ever resolvable via the globally-installed
            # `repo-tasks` tool, invisible to a type checker that only sees this project's own
            # venv, hence the pyright suppression. Same shape scaffoldapy's own template/tasks.py
            # uses, for the same reason.
            tasks_content = 'from repo_tasks import ns  # pyright: ignore[reportMissingImports]\n\n__all__ = ["ns"]\n'
            tasks_py.write_text(tasks_content, encoding="utf-8", newline="\n")
            print("[configs.ensure-deps] created tasks.py")
        # A repo with no pyproject.toml also has none of the canonical tool configs
        # (ruff.toml/dprint.json/pyrightconfig.json/pytest.ini/.editorconfig) — `inv quality.check`
        # needs those to actually run, not just the dependencies.
        pull(c, source=None)
        return

    text = pyproject_path.read_text(encoding="utf-8")
    array = _dev_array(text)
    if array is None:
        raise Exit(
            "[configs.ensure-deps] no `dependency-groups.dev` array found in pyproject.toml — add one by hand first"
        )

    _report_self_exclusion(_self_referential_dep())
    # Membership from tomllib, via the same helper `diff` uses, so the two commands cannot disagree
    # about what this project already declares. They did: the regex this replaced read the array's
    # text, and in a consumer whose group opens with `"pkg[extra]"` it captured nothing, so `diff`
    # correctly reported two missing entries while `ensure_deps` reported all fourteen and wrote
    # them. The parsed reader also follows `include-group`, which is what this repo's own
    # `dev = [{ include-group = "repo-tasks-quality" }]` needs — the text reader saw that as
    # declaring nothing and would have spliced the whole manifest into the repo that owns it.
    present = _declared_dev_names(pyproject_path)
    missing = [dep for dep in canonical if _bare_name(dep) not in present]

    for dep in canonical:
        status = "added" if _bare_name(dep) in {_bare_name(m) for m in missing} else "already present"
        print(f"[configs.ensure-deps] {_bare_name(dep)} {status}")

    _report_unconstrained(_unconstrained_quality_deps())

    if not missing:
        return

    insertion = "".join(f'  "{dep}",\n' for dep in missing)
    if not text[array.items_start : array.items_end].strip():
        # `dev = []` (dprint's own preferred empty shape) or `dev = [\n]`: splicing after the
        # opening bracket would leave the first entry on the bracket's line, which dprint rejects.
        # Rebuild the whole array in the one multi-line shape dprint accepts — this runs before
        # any venv exists, so there is no formatter available afterwards to clean it up.
        pyproject_path.write_text(
            text[: array.key_start] + f"dev = [\n{insertion}]" + text[array.items_end + 1 :], encoding="utf-8"
        )
        return
    pyproject_path.write_text(
        text[: array.items_end] + insertion + text[array.items_end :], encoding="utf-8", newline="\n"
    )
