"""Which unit tests a set of changed files makes relevant. Pure: it reads the tree under `root` and
the list of changed paths it is handed, runs nothing and asks git nothing. Reading git is
`testing.related`'s job, which keeps this module testable against a `tmp_path` and importable
without invoke.

A selector that selects too little is a silent pass: the gate goes green on a change whose breaking
test was never run. So every rule here errs toward more tests, and the one thing it must never do is
treat "cannot attribute this change" as "ignore it". Where a change cannot be attributed to a test —
a shared config, a fixture file, a deleted module, a file that does not parse, a non-Python file no
test mentions — the answer is every test, and `Selection.fallback` names the file that caused it.
`contributing/related-tests.md` has the reasoning and what is deliberately not here.

Three rules map a change to tests, each recorded with its reason:

- **the test itself changed**;
- **the import closure**: a test that imports the changed module, directly or through any number
  of intermediate modules anywhere in the repo (`src/`, `tests/`, a `tasks/` package, a root script).
  Read with `ast`, nothing is imported or run.
  There is no depth bound by default, since a bound is a silent miss and the unit tier is cheap;
  `depth` exists for a caller that wants one, and what it cuts is reported in `indirect` rather
  than dropped;
- **the name**: `src/pkg/thing.py` is covered by `test_thing.py` wherever it sits, `__init__.py` by
  `test_init.py`, the convention `testing.untested_modules` already enforces.

A changed file none of those reach is looked up in the text of the tests, by path or file name: a
test that reads `README.md` or `dprint.json` is the test for it. Only what nothing mentions at all
is unattributable, and a non-Python file in that state falls back to everything.
"""

import ast
import os
import re
from collections import deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

_SRC = "src"
_TESTS = "tests"
_UNIT_TIER = "tests/unit"

# Files whose change can alter any test's outcome without any import saying so. Matched by file
# name at any depth, so a workspace member's own copy counts too.
_SHARED_CONFIG = frozenset(
    {"pyproject.toml", "uv.lock", "pytest.ini", "tox.ini", "setup.py", "setup.cfg", "noxfile.py"}
)

_CONFTEST = "conftest.py"

# How `_hops_note` words a reason that comes from the import walk, as opposed to a test that changed,
# a name that matches or a text that mentions the file.
_IMPORT_KINDS = ("direct import of", "transitive import of")

# Directories, at any depth, that hold Python that is not this project's.
_SKIPPED_PARTS = frozenset({"__pycache__", "node_modules", ".venv", "venv"})

# Directories at the repo root that hold build output and never source.
_SKIPPED_ROOTS = frozenset({"build", "dist", "site", "htmlcov"})


@dataclass(frozen=True)
class Selection:
    """What `select` decided. `tests` is what to run, as posix paths relative to the root.

    `reasons` maps each changed file to the tests it selects and why, so `--explain` can answer
    "why is this one running" and, as importantly, "why is nothing running for this file".
    `unattributed` holds the changed files nothing maps to, and `indirect` the tests the optional
    depth bound cut, each with its reason in `cut_reasons` — both exist so under-selection is a
    printed list rather than an absence. `triggers` names, per changed file, why it forced the whole
    tier, so `--explain` says so under that file instead of "(no test)". `out_of_tier` holds changed
    files under `tests/` that belong to a tier this selection never runs (the integration tier).
    `skipped_heavy` maps each heavy test the change only reaches by import to why it is not run:
    the full gate and `--verify` run it, and `include_heavy` does. `held_heavy` says the same per
    changed file, so `--explain` can show them under it."""

    changed: tuple[str, ...]
    tests: tuple[str, ...]
    total: int
    indirect: tuple[str, ...]
    unattributed: tuple[str, ...]
    reasons: dict[str, dict[str, str]]
    fallback: str | None = None
    cut_reasons: dict[str, str] = field(default_factory=dict)
    triggers: dict[str, str] = field(default_factory=dict)
    out_of_tier: tuple[str, ...] = ()
    skipped_heavy: dict[str, str] = field(default_factory=dict)
    held_heavy: dict[str, dict[str, str]] = field(default_factory=dict)

    @property
    def everything(self) -> bool:
        """Whether the selection is the whole tier, because something could not be attributed."""
        return self.fallback is not None


@dataclass
class _Graph:
    """Who imports whom among the first-party Python files."""

    importers: dict[str, set[str]]
    paths: set[str]
    broken: list[str]


def _is_test_file(path: str) -> bool:
    name = PurePosixPath(path).name
    return name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py"))


def _walk(root: Path, base: Path) -> list[str]:
    """Every `.py` file under `base`, as posix paths relative to `root`, sorted. Prunes hidden
    directories and `_SKIPPED_PARTS` while walking, so a `node_modules` is never entered."""
    found: list[str] = []
    for directory, subdirectories, names in os.walk(base):
        subdirectories[:] = sorted(
            name for name in subdirectories if not name.startswith(".") and name not in _SKIPPED_PARTS
        )
        found.extend((Path(directory) / name).relative_to(root).as_posix() for name in names if name.endswith(".py"))
    return sorted(found)


def _python_files(root: Path) -> list[str]:
    """The first-party Python the import graph covers: every `.py` file under the repo root, so a test
    that imports `tasks/art.py` reaches what that imports, and a module only a root script
    imports is still a node. Hidden directories, `_SKIPPED_PARTS` and the root build directories
    stay out."""
    found = [entry.name for entry in root.iterdir() if entry.is_file() and entry.suffix == ".py"]
    skipped = _SKIPPED_PARTS | _SKIPPED_ROOTS
    for entry in root.iterdir():
        if entry.is_dir() and not entry.name.startswith(".") and entry.name not in skipped:
            found.extend(_walk(root, entry))
    return sorted(found)


def _names(path: str) -> tuple[list[str], str]:
    """The dotted names a file can be imported as, and the package a relative import in it starts
    from. Under `src/` the one name is the path below it. Under `tests/` every suffix of the dotted
    path is a name: with pytest's default `prepend` import mode a test directory without an
    `__init__.py` is itself on `sys.path`, so `tests/unit/support.py` is imported as `support` as
    readily as `tests.unit.support`. An alias too many selects a test too many, never one too few.
    Anywhere else (`tasks/`, a root script) the one name is the full dotted path: those directories
    are not put on `sys.path` by the test runner, and aliasing every suffix there would join
    unrelated files that share a stem."""
    parts = list(PurePosixPath(path).with_suffix("").parts)
    package = parts[:-1]
    if parts[-1] == "__init__":
        parts = parts[:-1]
    if parts and parts[0] == _SRC:
        parts = parts[1:]
        package = package[1:]
        return ([".".join(parts)] if parts else []), ".".join(package)
    if parts and parts[0] != _TESTS:
        return [".".join(parts)], ".".join(package)
    return [".".join(parts[start:]) for start in range(len(parts))], ".".join(package)


def _absolute(node: ast.ImportFrom, package: str) -> str | None:
    """The module a `from ... import` names, relative imports resolved against `package`. None when
    a relative import climbs out of the top of the tree, which is not an import of anything here."""
    if not node.level:
        return node.module or ""
    parts = package.split(".") if package else []
    if node.level - 1 > len(parts):
        return None
    parts = parts[: len(parts) - (node.level - 1)]
    if node.module:
        parts.extend(node.module.split("."))
    return ".".join(parts)


def _imported(tree: ast.AST, package: str) -> set[str]:
    """Every dotted name a module imports, wherever in it — inside a function or under
    `TYPE_CHECKING` counts too, since either can run. `from a import b` yields both `a` and `a.b`,
    because `b` may be a module or a name inside `a`."""
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = _absolute(node, package)
            if base is None:
                continue
            if base:
                found.add(base)
            found.update(f"{base}.{alias.name}" if base else alias.name for alias in node.names if alias.name != "*")
    return found


def _prefixes(dotted: str) -> Iterable[str]:
    """`a.b.c` -> `a`, `a.b`, `a.b.c`: importing a module runs every parent package's `__init__`."""
    parts = dotted.split(".")
    return (".".join(parts[: end + 1]) for end in range(len(parts)))


def _build_graph(root: Path) -> _Graph:
    files = _python_files(root)
    index: dict[str, set[str]] = {}
    package_of: dict[str, str] = {}
    for path in files:
        names, package = _names(path)
        package_of[path] = package
        for name in names:
            index.setdefault(name, set()).add(path)
    importers: dict[str, set[str]] = {path: set() for path in files}
    broken: list[str] = []
    for path in files:
        try:
            tree = ast.parse((root / path).read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError, ValueError, OSError):
            # Only a hole in the graph of src/ and tests/ is a reason to run everything: Python
            # elsewhere (a template with placeholders in it, say) can be unparseable on purpose.
            if path.startswith((f"{_SRC}/", f"{_TESTS}/")):
                broken.append(path)
            continue
        for dotted in _imported(tree, package_of[path]):
            for prefix in _prefixes(dotted):
                for target in index.get(prefix, ()):
                    if target != path:
                        importers[target].add(path)
    return _Graph(importers=importers, paths=set(files), broken=broken)


def _reached_from(graph: _Graph, start: str) -> dict[str, tuple[int, str]]:
    """Every file that imports `start`, directly or not: file -> (hops, the file it imports on the
    way to `start`). Breadth-first, so the hop count is the shortest chain."""
    seen: dict[str, tuple[int, str]] = {}
    queue: deque[tuple[str, int]] = deque([(start, 0)])
    while queue:
        current, hops = queue.popleft()
        for importer in sorted(graph.importers.get(current, ())):
            if importer != start and importer not in seen:
                seen[importer] = (hops + 1, current)
                queue.append((importer, hops + 1))
    return seen


def _tier_dir(root: Path) -> str:
    """The directory the unit tier lives in: `tests/unit` where that exists, which is what the
    shipped `pytest.ini`'s `testpaths` names, and otherwise `tests/`, the flat layout `testing.unit`
    supports through pytest's own fallback."""
    return _UNIT_TIER if (root / _UNIT_TIER).is_dir() else _TESTS


def tier_tests(root: Path) -> list[str]:
    """The test files the unit tier would run: every test module under `_tier_dir`. Reads the file
    names and parses nothing, so it is cheap enough for a check that only needs the list."""
    tier = _tier_dir(root)
    if not (root / tier).is_dir():
        return []
    return [path for path in _walk(root, root / tier) if _is_test_file(path)]


def _glob(root: Path, pattern: str) -> set[str]:
    """The files under `root` a heavy-list entry names, as posix paths. An entry that is absolute,
    climbs out with `..`, or is not a pattern at all names nothing: it must not reach outside the
    repo, and an empty result is what the caller reports."""
    posix = PurePosixPath(pattern.replace("\\", "/"))
    if posix.is_absolute() or ".." in posix.parts or re.match(r"^[A-Za-z]:", pattern):
        return set()
    try:
        return {path.relative_to(root).as_posix() for path in root.glob(posix.as_posix()) if path.is_file()}
    except (ValueError, NotImplementedError):
        return set()


def resolve_heavy(root: Path, patterns: Iterable[str]) -> tuple[frozenset[str], tuple[str, ...]]:
    """The unit-tier test files a heavy list names, and the entries that name none.

    An entry is a path or a glob relative to the repo (`**` crosses directories). It counts only for
    a file the unit tier runs: one that matches an integration test, or a helper, is as dead as a
    typo. The second value is what to print, since a silently dropped entry is the trap — the list
    reads as protecting a slow test the selection will in fact keep running."""
    tier = set(tier_tests(root))
    files: set[str] = set()
    unmatched: list[str] = []
    for pattern in dict.fromkeys(patterns):
        found = _glob(root, pattern) & tier
        files |= found
        if not found:
            unmatched.append(pattern)
    return frozenset(files), tuple(unmatched)


def heavy_problems(root: Path, patterns: Iterable[str]) -> list[str]:
    """One sentence per heavy-list entry that names no unit-tier test file, for `test.related` and
    `inv doctor` to print. The wording says what the entry fails to do, which is hold a test back:
    an entry that matches nothing looks like protection and is none."""
    _, unmatched = resolve_heavy(root, patterns)
    return [
        f'`[test] heavy` entry "{entry}" in repo-tasks.toml matches no test file in the unit tier, '
        "so it holds nothing back (a typo, a moved file, or a test outside the tier)"
        for entry in unmatched
    ]


def _hold_back_heavy(
    why: dict[str, str], own: set[str], heavy: frozenset[str]
) -> tuple[dict[str, str], dict[str, str]]:
    """Split one file's tests into those to run and the heavy ones held back, with the note saying
    why. A heavy test stays when it is the file's own area or was reached by something other than
    an import."""
    held = {
        test: f"{note}; heavy, runs in the full gate or with --all-heavy"
        for test, note in why.items()
        if test in heavy and test not in own and _is_import_reason(note)
    }
    return {test: note for test, note in why.items() if test not in held}, held


def _is_import_reason(reason: str) -> bool:
    """Whether a test was reached only by importing the change. A heavy test imports widely, so
    that alone is not enough to run it; being changed, named for the file, or mentioning it is."""
    return reason.startswith(_IMPORT_KINDS)


def _mentions(texts: dict[str, str], changed: str) -> dict[str, str]:
    """The tests whose text names `changed`, by path or by file name — a test that reads
    `dprint.json` or `README.md` is the test for it. Substring on purpose: a file name that turns up
    inside a longer word selects a test too many, which is the safe direction."""
    name = PurePosixPath(changed).name
    return {
        test: f"text mention of {changed}" if changed in text else f"text mention of {name}"
        for test, text in texts.items()
        if changed in text or name in text
    }


def _test_texts(root: Path, tests: Iterable[str]) -> dict[str, str]:
    texts: dict[str, str] = {}
    for test in tests:
        try:
            texts[test] = (root / test).read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            texts[test] = ""
    return texts


def _named_for(stem: str) -> set[str]:
    """The test file names that cover a module by name. A leading underscore is dropped, so a
    private `_helpers.py` is covered by `test_helpers.py` as well as `test__helpers.py`."""
    if stem == "__init__":
        return {"test_init.py"}
    return {f"test_{stem}.py", f"test_{stem.removeprefix('_')}.py"}


def _hops_note(start: str, importer: str, reached: dict[str, tuple[int, str]]) -> str:
    """Why the walk reached a test, in the kind a reader can search for: `direct import of a.py`, or
    `transitive import of leaf.py via top.py -> mid.py (3 hops)`, the whole chain so the walk can be
    checked by eye."""
    hops = reached[importer][0]
    if hops == 1:
        return f"direct import of {start}"
    via: list[str] = []
    current = reached[importer][1]
    while current != start:
        via.append(current)
        current = reached[current][1]
    return f"transitive import of {start} via {' -> '.join(via)} ({hops} hops)"


@dataclass(frozen=True)
class _Tree:
    """What `select` knows about the checkout, read once."""

    graph: _Graph
    tier: list[str]
    tier_dir: str
    texts: dict[str, str]
    depth: int | None


def _reaches_tier(conftest_dir: str, tier_dir: str) -> bool:
    """Whether a `conftest.py` in this directory can supply fixtures to a test of the tier. Pytest
    applies one to the tests at or below its directory, so the tier's own, and every ancestor's,
    count. One inside a sibling tier under `tests/` (the integration tier's) does not. Only `tests/`
    is judged: a `conftest.py` anywhere else is not placed, and the safe answer for it is yes."""
    if not conftest_dir.startswith(f"{_TESTS}/"):
        return True
    return f"{tier_dir}/".startswith(f"{conftest_dir}/") or conftest_dir.startswith(f"{tier_dir}/")


def _trigger(path: str, exists: bool, tier_dir: str) -> str | None:
    """Why this one changed file forces the whole tier, as what follows `it`, or None.
    Everything here is a change whose effect on a test no import and no name can show."""
    name = PurePosixPath(path).name
    if name in _SHARED_CONFIG:
        return "changed (configuration every test runs under)"
    if name == _CONFTEST and _reaches_tier(PurePosixPath(path).parent.as_posix(), tier_dir):
        return "changed (fixtures any test may take)"
    if not exists and name.endswith(".py") and not _is_test_file(path):
        return "was deleted or renamed (what imported it cannot be followed)"
    return None


def _outside_tier(path: str, tier_dir: str) -> bool:
    """A file under `tests/` that is in another tier's directory, which this selection never runs."""
    return path.startswith(f"{_TESTS}/") and not path.startswith(f"{tier_dir}/")


def _unmapped_trigger(path: str, graph: _Graph, tier_dir: str) -> str | None:
    """Why a changed file no test reaches still cannot be left out, as what follows `it`, or None where
    leaving it out is right. A file the graph does not hold (a data file, Python in a hidden or
    output directory) is something no import graph describes. A Python helper inside the tier that
    no test imports may still be loaded by name (`pytest_plugins`, `-p`), where a module anywhere
    else that nobody imports is only reported, as `unattributed`."""
    if path not in graph.paths:
        return "is not mapped to any test and no test mentions it"
    if path.startswith(f"{tier_dir}/"):
        return f"is a helper under {tier_dir} that no test imports (it may be loaded by name)"
    return None


def _tests_for(tree: _Tree, path: str, exists: bool) -> tuple[dict[str, str], dict[str, str], set[str]]:
    """The tests the import closure and the name select for one changed file, with the reason for
    each; the ones a depth bound cut, with the reason each would have been selected; and the ones
    that are the file's own area, which is a test that changed or one named for the file, whether
    or not it also imports it. A heavy test runs for the second and not for an import alone."""
    why: dict[str, str] = {}
    cut: dict[str, str] = {}
    own: set[str] = set()
    if not exists:
        return why, cut, own
    if path in tree.tier:
        why[path] = "test changed"
        own.add(path)
    if path not in tree.graph.paths:
        return why, cut, own
    reached = _reached_from(tree.graph, path)
    for importer, (hops, _) in reached.items():
        if importer not in tree.tier:
            continue
        note = _hops_note(path, importer, reached)
        if tree.depth is not None and hops > tree.depth:
            cut.setdefault(importer, f"beyond depth {tree.depth}: {note}")
        else:
            why.setdefault(importer, note)
    if not _is_test_file(path):
        names = _named_for(PurePosixPath(path).stem)
        for test in tree.tier:
            if PurePosixPath(test).name in names:
                why.setdefault(test, f"named for {path}")
                own.add(test)
    return why, cut, own


def select(
    root: Path,
    changed: Sequence[str],
    *,
    depth: int | None = None,
    heavy: frozenset[str] = frozenset(),
    include_heavy: bool = False,
) -> Selection:
    """The unit tests the `changed` paths (posix, relative to `root`) make relevant.

    Falls back to the whole tier, naming the first file that caused it, for a change to shared
    configuration (`pyproject.toml`, `uv.lock`, `pytest.ini`, `tox.ini`), any `conftest.py`, a
    deleted or renamed Python file that is not itself a test, a Python file under `src/` or `tests/`
    that does not parse (an import graph with a hole in it proves nothing), and a non-Python file
    that no test mentions. Whether a file was deleted is read off the disk, so the caller should
    list a rename as its two paths — `git diff --no-renames` does.

    `depth` bounds how many import hops count. None, the default, is no bound; a bounded run
    reports the tests it left out in `Selection.indirect` instead of dropping them.

    `heavy` is the set of expensive test files (`resolve_heavy`). A heavy test runs when it is the
    change's own area — it changed, is named for a changed file, or mentions one — and not for an
    import alone, since heavy tests import widely; it is listed in `Selection.skipped_heavy`
    instead, with the reason. `include_heavy` turns that off. A fallback runs the whole tier, heavy
    files included, and the full gate and `--verify` run them too: skipped is never ignored."""
    paths = tuple(sorted(set(changed)))
    graph = _build_graph(root)
    tier = tier_tests(root)
    tier_dir = _tier_dir(root)
    tree = _Tree(graph=graph, tier=tier, tier_dir=tier_dir, texts=_test_texts(root, tier), depth=depth)
    held_back = frozenset() if include_heavy else heavy

    picked: set[str] = set()
    cut: dict[str, str] = {}
    reasons: dict[str, dict[str, str]] = {}
    unattributed: list[str] = []
    outside: list[str] = []
    skipped: dict[str, str] = {}
    held_for: dict[str, dict[str, str]] = {}
    forced: dict[str, str] = {}
    triggers = [f"{path} does not parse" for path in graph.broken]

    for path in paths:
        exists = (root / path).is_file()
        if trigger := _trigger(path, exists, tier_dir):
            forced[path] = trigger
            triggers.append(f"{path} {trigger}")
            reasons[path] = {}
            continue
        why, beyond, own = _tests_for(tree, path, exists)
        if not why:
            why = _mentions(tree.texts, path)
        # Judged before the heavy ones are set aside: a file whose only tests are heavy has tests.
        attributed = bool(why)
        why, held = _hold_back_heavy(why, own, held_back)
        skipped = {**held, **skipped}
        held_for[path] = held
        reasons[path] = why
        picked.update(why)
        for test, note in beyond.items():
            cut.setdefault(test, note)
        # A deleted test has nothing to run and nothing left to attribute.
        if attributed or (not exists and _is_test_file(path)):
            continue
        if _outside_tier(path, tier_dir):
            outside.append(path)
            continue
        unattributed.append(path)
        if unmapped := _unmapped_trigger(path, graph, tier_dir):
            forced[path] = unmapped
            triggers.append(f"{path} {unmapped}")

    if triggers:
        extra = f" (and {len(triggers) - 1} more)" if len(triggers) > 1 else ""
        return Selection(
            changed=paths,
            tests=tuple(tier),
            total=len(tier),
            indirect=(),
            unattributed=tuple(unattributed),
            reasons=reasons,
            fallback=triggers[0] + extra,
            triggers=forced,
            out_of_tier=tuple(outside),
        )
    # A test the bound cut for one file but another file selected is not missing.
    indirect = tuple(sorted(set(cut) - picked))
    return Selection(
        changed=paths,
        tests=tuple(sorted(picked)),
        total=len(tier),
        indirect=indirect,
        unattributed=tuple(unattributed),
        reasons=reasons,
        cut_reasons={test: cut[test] for test in indirect},
        out_of_tier=tuple(outside),
        # One that another file's own-area rule selected is running, so it is not skipped.
        skipped_heavy={test: skipped[test] for test in sorted(skipped) if test not in picked},
        held_heavy={path: held for path, held in held_for.items() if held},
    )


def select_everything(root: Path, reason: str, changed: Sequence[str] = ()) -> Selection:
    """The whole unit tier, for a caller that could not tell what changed (no merge base, not a
    git checkout). Same shape as a fallback `select` returns, so everything downstream treats the
    two alike."""
    tier = tier_tests(root)
    return Selection(
        changed=tuple(sorted(set(changed))),
        tests=tuple(tier),
        total=len(tier),
        indirect=(),
        unattributed=(),
        reasons={},
        fallback=reason,
    )


def outside_selection(root: Path, selection: Selection) -> tuple[str, ...]:
    """The unit-tier test files a selection left out: what `--verify` runs to see whether any of
    them fails."""
    chosen = set(selection.tests)
    return tuple(test for test in tier_tests(root) if test not in chosen)


@dataclass(frozen=True)
class Miss:
    """A test outside the selection that failed, and the changed files that should have selected
    it. `basis` says why those files and not the others, in a sentence for a person."""

    test: str
    suspects: tuple[str, ...]
    basis: str


def _named_in(text: str, path: str) -> list[str]:
    """How a test's text can name a changed file without importing it: its path, its dotted module
    name where it has one with a dot in it (`pkg.dyn`, as `importlib.import_module("pkg.dyn")`
    spells it), or, for a file that is not Python, its file name. A bare module stem is left out
    on purpose: `util` is in every test's text, and a suspect list that long names nothing."""
    names = [path]
    if path.endswith(".py"):
        names.extend(name for name in _names(path)[0] if "." in name)
    else:
        names.append(PurePosixPath(path).name)
    return [name for name in dict.fromkeys(names) if name and name in text]


def find_misses(root: Path, selection: Selection, failed: Iterable[str]) -> list[Miss]:
    """For each failing test file outside the selection, the changed files that should have reached
    it, best guess first: the ones its text names without importing them (a module loaded by
    string, a data file read by path); else the ones that selected no test at all; else every
    changed file, said as such. A failing test the selection did contain is not a miss, and is not
    returned: the selection found the break, which is what it is for."""
    chosen = set(selection.tests)
    misses: list[Miss] = []
    for test in dict.fromkeys(failed):
        if test in chosen:
            continue
        try:
            text = (root / test).read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            text = ""
        named = {path: _named_in(text, path) for path in selection.changed}
        named = {path: found for path, found in named.items() if found}
        if named:
            suspects = tuple(named)
            basis = "the test's text names " + ", ".join(sorted({name for found in named.values() for name in found}))
            basis += " and no import shows it"
        elif unreached := tuple(path for path in selection.changed if not selection.reasons.get(path)):
            suspects, basis = unreached, "no rule maps the file to any test"
        else:
            suspects = selection.changed
            basis = "every changed file selected some test, and none of the rules reaches this one"
        misses.append(Miss(test, suspects, basis))
    return misses


def summary_line(selection: Selection) -> str:
    """One line saying what was selected and why — or that it fell back to everything, and which
    file made it."""
    count = len(selection.changed)
    files = f"{count} changed file{'' if count == 1 else 's'}"
    if selection.fallback:
        return f"every test ({selection.total}), not a selection: {selection.fallback}"
    if not selection.changed:
        return "no changed files, nothing to run"
    line = f"{len(selection.tests)} of {selection.total} test files, for {files}"
    if not selection.tests:
        line += ", nothing to run"
    if selection.unattributed:
        line += f"; {len(selection.unattributed)} unattributed (inv test.related --explain)"
    if selection.indirect:
        line += f"; {len(selection.indirect)} beyond the depth bound"
    if selection.out_of_tier:
        line += f"; {len(selection.out_of_tier)} outside the unit tier"
    if selection.skipped_heavy:
        line += f"; {len(selection.skipped_heavy)} heavy skipped (--all-heavy runs them)"
    return line


def _still_held(selection: Selection, path: str) -> dict[str, str]:
    """The heavy tests held back for this changed file that no other file brought in."""
    return {test: why for test, why in selection.held_heavy.get(path, {}).items() if test in selection.skipped_heavy}


def explain_lines(selection: Selection) -> list[str]:
    """Each changed file, the tests it selects and why, then what nothing maps to, what a depth
    bound cut and what lies outside the tier. The trailing lists print as `none` when empty: an
    empty list that prints nothing is indistinguishable from a selector that never looked.

    Every reason names its kind — `test changed`, `direct import of`, `transitive import of`,
    `named for`, `text mention of` — and a file that selected nothing says why: it forced the whole
    tier, or it belongs to a tier this selection does not run, or no rule reaches it."""
    lines = [summary_line(selection)]
    for path in selection.changed:
        lines.append(path)
        picks = selection.reasons.get(path, {})
        held = _still_held(selection, path)
        if picks or held:
            lines.extend(f"  {test}  <- {why}" for test, why in picks.items())
            lines.extend(f"  {test}  <- {why}" for test, why in held.items())
        elif path in selection.triggers:
            lines.append(f"  (every test, because it {selection.triggers[path]})")
        elif path in selection.out_of_tier:
            lines.append("  (outside the unit tier: not run here)")
        else:
            lines.append("  (no test)")
    cut = [f"{test}  <- {selection.cut_reasons.get(test, 'beyond the depth bound')}" for test in selection.indirect]
    for title, items in (
        ("unattributed:", selection.unattributed),
        ("beyond depth:", tuple(cut)),
        ("outside the unit tier:", selection.out_of_tier),
        ("skipped heavy:", tuple(f"{test}  <- {why}" for test, why in selection.skipped_heavy.items())),
    ):
        lines.append(title)
        lines.extend(f"  {item}" for item in items or ("none",))
    return lines
