"""The consumer-owned half of type checking: a repo's `pyrefly.toml`, which extends the shipped
`.repo-tasks/pyrefly-base.toml`.

`configs.pull` rewrites the shipped base (byte-identical in every repo, drift-checked like the rest)
and never touches `pyrefly.toml`: it is created once by `typecheck.adopt` and owned by the repo from
then on — its trees, its Python floor, and whatever kind it lowers locally under its own `[errors]`.
Ruff, dprint and Biome are layered the same way now (`layering.py`); pyrefly is the one whose file is
not written by a pull, because having it is what adopts pyrefly. `contributing/type-checker-selection.md` has the
measurements behind the shape, and `tests/unit/test_pyrefly_profile.py` pins the behaviours it
depends on.

What the file cannot say for itself is checked here, because each of these goes wrong silently:

- **The Python floor.** pyrefly never reads `requires-python`, so a wrong or absent `python-version`
  checks against whichever interpreter it finds — green, against the wrong language. The old config
  had the floor derived into it on every pull; this one is the repo's own file, so it is compared
  instead of rewritten.
- **The tests tier.** Lists replace rather than merge, so a repo that adds one `[[sub-config]]`
  silently drops the base's `tests/**` tier and every untyped fixture becomes an error.
- **The include list.** The shipped base has none, so a file without `project-includes` would check
  every Python file under the repo that pyrefly does not itself skip.

A repo with no `pyrefly.toml` is still on basedpyright and nothing here touches it: the type step
runs the checker whose config the repo has, so adopting is a per-repo decision made one commit at a
time rather than a flag day announced by a pull."""

import json
import tomllib
from pathlib import Path
from typing import cast

from invoke import Context, Exit, task

from .nextsteps import next_steps
from .projects import pyright_extra_include, python_floor

PYREFLY_CONFIG = "pyrefly.toml"
PYREFLY_BASE = ".repo-tasks/pyrefly-base.toml"

# The same three top-level globs the basedpyright config shipped, spelled with the trailing `*` for
# the same reason: a literal path that does not exist is a hard config error, a glob is a no-op.
_DEFAULT_TREES = ["src*", "tests*", "tasks*"]
_TESTS_TIER = "tests/**"
_CWD = Path()


def uses_pyrefly(root: Path = _CWD) -> bool:
    """Whether this repo has adopted pyrefly, which is whether it has the file that says so."""
    return (root / PYREFLY_CONFIG).is_file()


def _toml_list(items: list[str]) -> str:
    # json.dumps is valid TOML for a list of plain strings, and the entries here are globs.
    return json.dumps(items)


def seed_text(root: Path = _CWD) -> str:
    """The `pyrefly.toml` a repo starts from, resolved against what the repo already declares: the
    shipped trees plus its `[pyright] extra-include`, and the floor from its `requires-python`."""
    trees = [*_DEFAULT_TREES, *(tree for tree in pyright_extra_include(root) if tree not in _DEFAULT_TREES)]
    floor = python_floor(root)
    lines = [
        "# This repo's type-checking config. Owned by this repo: `configs.pull` never rewrites it. The shipped",
        f"# profile it inherits is `{PYREFLY_BASE}`, byte-identical in every repo, so a profile change",
        "# reaches this repo through a pull and a local choice stays here.",
        f'extends = "{PYREFLY_BASE}"',
        "",
        "# This repo's own trees, as top-level globs. `inv configs.check-include` reports tracked Python none",
        "# of them covers.",
        f"project-includes = {_toml_list(trees)}",
    ]
    if floor is not None:
        lines += [
            "",
            "# The floor from `requires-python`. pyrefly never reads it, so `inv quality.type-check` fails",
            "# when the two disagree rather than checking against whichever interpreter it finds.",
            f'python-version = "{floor}"',
        ]
    lines += [
        "",
        "# pyrefly checks one platform per run and defaults to the machine's own, so a laptop and CI could",
        "# disagree. This is CI's. It understands `if sys.platform == 'win32':` but not an early return.",
        'python-platform = "linux"',
    ]
    lines += [
        "",
        "# A kind lowered for this repo only, with the reason. A warning that is structural rather than a",
        "# defect is better suppressed at its one site (`# pyrefly: ignore[kind]`) than lowered here.",
        "# [errors]",
        '# some-kind = "ignore"',
        "",
        "# Adding a `[[sub-config]]` replaces the shipped list, which holds the tests tier. Restate it:",
        "# [[sub-config]]",
        f'# matches = "{_TESTS_TIER}"',
        "# [sub-config.errors]",
        '# implicit-any-parameter = "ignore"',
    ]
    return "\n".join(lines) + "\n"


def config_problems(root: Path = _CWD) -> list[str]:
    """Everything wrong with this repo's `pyrefly.toml` that would not otherwise be noticed, one
    sentence each, empty when it is sound. Reads only."""
    path = root / PYREFLY_CONFIG
    try:
        config = cast(dict[str, object], tomllib.loads(path.read_text(encoding="utf-8")))
    except (OSError, tomllib.TOMLDecodeError) as error:
        return [f"{PYREFLY_CONFIG} cannot be read: {error}"]
    problems: list[str] = []
    extends = config.get("extends")
    if not isinstance(extends, str) or extends.removeprefix("./") != PYREFLY_BASE:
        problems.append(
            f'{PYREFLY_CONFIG} does not say `extends = "{PYREFLY_BASE}"`, so it inherits nothing shipped '
            "(`inv configs.migrate` points an old one at it)"
        )
    if not (root / PYREFLY_BASE).is_file():
        problems.append(f"{PYREFLY_BASE} is missing (`inv configs.pull` writes it)")
    if not config.get("project-includes"):
        problems.append(
            "it declares no `project-includes`; the shipped base has none either, so nothing scopes the run"
        )
    floor = python_floor(root)
    declared = config.get("python-version")
    if floor is not None and declared != floor:
        shown = "no `python-version`" if declared is None else f"python-version = {declared!r}"
        problems.append(
            f'requires-python says {floor} but {PYREFLY_CONFIG} has {shown}: set `python-version = "{floor}"`'
        )
    if "python-platform" not in config:
        problems.append(
            "it declares no `python-platform`, so each machine checks for its own and a laptop and CI can disagree: "
            'set `python-platform = "linux"`'
        )
    sub_configs = cast(list[dict[str, object]], config.get("sub-config", []))
    if sub_configs and not any(sub.get("matches") == _TESTS_TIER for sub in sub_configs):
        problems.append(
            f"it declares [[sub-config]] without one matching {_TESTS_TIER!r}, which replaces the shipped list and "
            "drops the tests tier"
        )
    return problems


def project_includes(root: Path = _CWD) -> list[str] | None:
    """The top-level globs `pyrefly.toml` checks, or None when it is absent or unreadable."""
    try:
        config = cast(dict[str, object], tomllib.loads((root / PYREFLY_CONFIG).read_text(encoding="utf-8")))
    except (OSError, tomllib.TOMLDecodeError):
        return None
    includes = config.get("project-includes")
    return [str(entry) for entry in cast(list[object], includes)] if isinstance(includes, list) else None


@task
def adopt(c: Context):
    """Create this repo's `pyrefly.toml`, which switches `quality.type-check` from basedpyright to
    pyrefly. Never overwrites: a repo that has one keeps it.

    Needs `.repo-tasks/pyrefly-base.toml`, which `inv configs.pull` writes. What a repo's first run
    reports is real findings plus a different rule semantics, so the next steps name how the old
    suppressions are carried over — it is deliberate that adopting is a step a person takes, not
    something a pull does to a repo that did not ask."""
    if uses_pyrefly():
        print(f"[typecheck.adopt] {PYREFLY_CONFIG} already exists — left as it is")
        return
    if not Path(PYREFLY_BASE).is_file():
        raise Exit(f"[typecheck.adopt] {PYREFLY_BASE} is not here yet — run `inv configs.pull` first", code=1)
    # Bytes, so Windows does not turn the file into CRLF, which the repo's formatter then rejects.
    Path(PYREFLY_CONFIG).write_bytes(seed_text().encode("utf-8"))
    print(f"[typecheck.adopt] {PYREFLY_CONFIG} written")
    next_steps(
        "inv quality.type-check          # now runs pyrefly; read what it reports before suppressing anything",
        "pyrefly suppress                # adds a `# pyrefly: ignore[kind]` at each remaining site",
        "keep `# pyright: ignore` comments while an editor still runs basedpyright; pyrefly does not read them",
    )


@task(name="check-config")
def check_config(c: Context):
    """Report what is wrong with this repo's `pyrefly.toml` — a wrong or missing Python floor, a lost
    tests tier, an include list that is not there. Reads only; exits nonzero on any finding.

    `quality.type-check` runs the same checks first and stops on them, so this is the way to see them
    without running pyrefly. A repo with no `pyrefly.toml` has nothing to check."""
    if not uses_pyrefly():
        print(f"[typecheck.check-config] no {PYREFLY_CONFIG} — this repo is still on basedpyright")
        return
    problems = config_problems()
    if not problems:
        print(f"[typecheck.check-config] {PYREFLY_CONFIG} is sound")
        return
    for problem in problems:
        print(f"[typecheck.check-config] {problem}")
    next_steps(f"edit {PYREFLY_CONFIG}, then inv typecheck.check-config")
    raise Exit(code=1)
