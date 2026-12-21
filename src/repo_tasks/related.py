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
  of intermediate modules under `src/` and `tests/`. Read with `ast`, nothing is imported or run.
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
from collections import deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

_SRC = "src"
_TESTS = "tests"
_UNIT_TIER = "tests/unit"

# Files whose change can alter any test's outcome without any import saying so. Matched by file
# name at any depth, so a workspace member's own copy counts too.
_SHARED_CONFIG = frozenset({"pyproject.toml", "uv.lock", "pytest.ini", "tox.ini"})

_CONFTEST = "conftest.py"

# Directories that can sit under src/ or tests/ and hold Python that is not this project's.
_SKIPPED_PARTS = frozenset({"__pycache__", "node_modules", ".venv", "venv"})


@dataclass(frozen=True)
class Selection:
    """What `select` decided. `tests` is what to run, as posix paths relative to the root.

    `reasons` maps each changed file to the tests it selects and why, so `--explain` can answer
    "why is this one running" and, as importantly, "why is nothing running for this file".
    `unattributed` holds the changed files nothing maps to, and `indirect` the tests the optional
    depth bound cut — both exist so under-selection is a printed list rather than an absence."""

    changed: tuple[str, ...]
    tests: tuple[str, ...]
    total: int
    indirect: tuple[str, ...]
    unattributed: tuple[str, ...]
    reasons: dict[str, dict[str, str]]
    fallback: str | None = None

    @property
    def everything(self) -> bool:
        """Whether the selection is the whole tier, because something could not be attributed."""
        return self.fallback is not None


@dataclass
class _Graph:
    """Who imports whom among the Python files under src/ and tests/."""

    importers: dict[str, set[str]]
    paths: set[str]
    broken: list[str]


def _is_test_file(path: str) -> bool:
    name = PurePosixPath(path).name
    return name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py"))


def _python_files(root: Path) -> list[str]:
    found: list[str] = []
    for top in (_SRC, _TESTS):
        base = root / top
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.py")):
            relative = path.relative_to(root).as_posix()
            if not _SKIPPED_PARTS.intersection(PurePosixPath(relative).parts):
                found.append(relative)
    return found


def _names(path: str) -> tuple[list[str], str]:
    """The dotted names a file can be imported as, and the package a relative import in it starts
    from. Under `src/` the one name is the path below it. Under `tests/` every suffix of the dotted
    path is a name: with pytest's default `prepend` import mode a test directory without an
    `__init__.py` is itself on `sys.path`, so `tests/unit/support.py` is imported as `support` as
    readily as `tests.unit.support`. An alias too many selects a test too many, never one too few."""
    parts = list(PurePosixPath(path).with_suffix("").parts)
    package = parts[:-1]
    if parts[-1] == "__init__":
        parts = parts[:-1]
    if parts and parts[0] == _SRC:
        parts = parts[1:]
        package = package[1:]
        return ([".".join(parts)] if parts else []), ".".join(package)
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


def _tier_tests(graph: _Graph, root: Path) -> list[str]:
    """The test files the unit tier would run: under `tests/unit` where that exists, which is what
    the shipped `pytest.ini`'s `testpaths` names, and otherwise anywhere under `tests/`, the flat
    layout `testing.unit` supports through pytest's own fallback."""
    prefix = f"{_UNIT_TIER}/" if (root / _UNIT_TIER).is_dir() else f"{_TESTS}/"
    return sorted(path for path in graph.paths if path.startswith(prefix) and _is_test_file(path))


def _mentions(texts: dict[str, str], changed: str) -> dict[str, str]:
    """The tests whose text names `changed`, by path or by file name — a test that reads
    `dprint.json` or `README.md` is the test for it. Substring on purpose: a file name that turns up
    inside a longer word selects a test too many, which is the safe direction."""
    name = PurePosixPath(changed).name
    return {
        test: f"mentions {changed}" if changed in text else f"mentions {name}"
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
    """`imports a.py` for a direct import, and the whole chain for a longer one, so a reader can
    check the walk by eye: `imports top.py -> mid.py -> leaf.py (3 hops)`."""
    hops = reached[importer][0]
    if hops == 1:
        return f"imports {start}"
    chain: list[str] = []
    current = importer
    while current != start:
        current = reached[current][1]
        chain.append(current)
    return f"imports {' -> '.join(chain)} ({hops} hops)"


@dataclass(frozen=True)
class _Tree:
    """What `select` knows about the checkout, read once."""

    graph: _Graph
    tier: list[str]
    texts: dict[str, str]
    depth: int | None


def _trigger(path: str, exists: bool) -> str | None:
    """Why this one changed file forces the whole tier, or None. Everything here is a change whose
    effect on a test no import and no name can show."""
    name = PurePosixPath(path).name
    if name in _SHARED_CONFIG:
        return f"{path} changed (configuration every test runs under)"
    if name == _CONFTEST:
        return f"{path} changed (fixtures any test may take)"
    if not exists and name.endswith(".py") and not _is_test_file(path):
        return f"{path} was deleted or renamed (what imported it cannot be followed)"
    return None


def _tests_for(tree: _Tree, path: str, exists: bool) -> tuple[dict[str, str], set[str]]:
    """The tests the import closure and the name select for one changed file, with the reason for
    each, and the ones a depth bound cut."""
    why: dict[str, str] = {}
    cut: set[str] = set()
    if not exists:
        return why, cut
    if path in tree.tier:
        why[path] = "it changed"
    if path not in tree.graph.paths:
        return why, cut
    reached = _reached_from(tree.graph, path)
    for importer, (hops, _) in reached.items():
        if importer not in tree.tier:
            continue
        if tree.depth is not None and hops > tree.depth:
            cut.add(importer)
        else:
            why.setdefault(importer, _hops_note(path, importer, reached))
    if not _is_test_file(path):
        names = _named_for(PurePosixPath(path).stem)
        for test in tree.tier:
            if PurePosixPath(test).name in names:
                why.setdefault(test, f"named for {path}")
    return why, cut


def select(root: Path, changed: Sequence[str], *, depth: int | None = None) -> Selection:
    """The unit tests the `changed` paths (posix, relative to `root`) make relevant.

    Falls back to the whole tier, naming the first file that caused it, for a change to shared
    configuration (`pyproject.toml`, `uv.lock`, `pytest.ini`, `tox.ini`), any `conftest.py`, a
    deleted or renamed Python file that is not itself a test, a Python file under `src/` or `tests/`
    that does not parse (an import graph with a hole in it proves nothing), and a non-Python file
    that no test mentions. Whether a file was deleted is read off the disk, so the caller should
    list a rename as its two paths — `git diff --no-renames` does.

    `depth` bounds how many import hops count. None, the default, is no bound; a bounded run
    reports the tests it left out in `Selection.indirect` instead of dropping them."""
    paths = tuple(sorted(set(changed)))
    graph = _build_graph(root)
    tier = _tier_tests(graph, root)
    tree = _Tree(graph=graph, tier=tier, texts=_test_texts(root, tier), depth=depth)

    picked: set[str] = set()
    cut: set[str] = set()
    reasons: dict[str, dict[str, str]] = {}
    unattributed: list[str] = []
    triggers = [f"{path} does not parse" for path in graph.broken]

    for path in paths:
        exists = (root / path).is_file()
        if trigger := _trigger(path, exists):
            triggers.append(trigger)
            reasons[path] = {}
            continue
        why, beyond = _tests_for(tree, path, exists)
        if not why:
            why = _mentions(tree.texts, path)
        reasons[path] = why
        picked.update(why)
        cut |= beyond
        # A deleted test has nothing to run and nothing left to attribute.
        if not why and (exists or not _is_test_file(path)):
            unattributed.append(path)
            if path not in graph.paths:
                triggers.append(f"{path} is not mapped to any test and no test mentions it")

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
        )
    return Selection(
        changed=paths,
        tests=tuple(sorted(picked)),
        total=len(tier),
        # A test the bound cut for one file but another file selected is not missing.
        indirect=tuple(sorted(cut - picked)),
        unattributed=tuple(unattributed),
        reasons=reasons,
    )


def select_everything(root: Path, reason: str, changed: Sequence[str] = ()) -> Selection:
    """The whole unit tier, for a caller that could not tell what changed (no merge base, not a
    git checkout). Same shape as a fallback `select` returns, so everything downstream treats the
    two alike."""
    tier = _tier_tests(_build_graph(root), root)
    return Selection(
        changed=tuple(sorted(set(changed))),
        tests=tuple(tier),
        total=len(tier),
        indirect=(),
        unattributed=(),
        reasons={},
        fallback=reason,
    )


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
    return line


def explain_lines(selection: Selection) -> list[str]:
    """Each changed file, the tests it selects and why, then what nothing maps to and what a depth
    bound cut. The two trailing lists print as `none` when empty: an empty list that prints nothing
    is indistinguishable from a selector that never looked."""
    lines = [summary_line(selection)]
    for path in selection.changed:
        lines.append(path)
        picks = selection.reasons.get(path, {})
        if picks:
            lines.extend(f"  {test}  <- {why}" for test, why in picks.items())
        else:
            lines.append("  (no test)")
    for title, items in (("unattributed:", selection.unattributed), ("beyond depth:", selection.indirect)):
        lines.append(title)
        lines.extend(f"  {item}" for item in items or ("none",))
    return lines
