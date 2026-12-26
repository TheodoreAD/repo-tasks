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
import contextlib
import hashlib
import json
import os
import re
import sys
from collections import deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import cast

from . import helper_names
from .helper_names import absolute_import

_SRC = "src"
_TESTS = "tests"
_UNIT_TIER = "tests/unit"

# Files whose change can alter any test's outcome without any import saying so. Matched by file
# name at any depth, so a workspace member's own copy counts too.
_SHARED_CONFIG = frozenset(
    {"pyproject.toml", "uv.lock", "pytest.ini", "tox.ini", "setup.py", "setup.cfg", "noxfile.py"}
)

_CONFTEST = "conftest.py"

# How much a selection takes, widest first. `safe` is the documented behaviour and the default: the
# import closure at any depth, and everything for a change nothing can place. The other two are what
# a repo asks for, each printing what it left out: `merge` for a branch being merged, `branch` for
# the work on one.
SCOPES = ("safe", "merge", "branch")

_COUPLED = "coupling for "

# How `_hops_note` words a reason that comes from the import walk, as opposed to a test that changed,
# a name that matches or a text that mentions the file.
_IMPORT_KINDS = ("direct import of", "transitive import of", "fixture import of", "takes a changed name of")

# Directories, at any depth, that hold Python that is not this project's.
_SKIPPED_PARTS = frozenset({"__pycache__", "node_modules", ".venv", "venv"})

# Directories at the repo root that hold build output and never source.
_SKIPPED_ROOTS = frozenset({"build", "dist", "site", "htmlcov"})


@dataclass(frozen=True)
class Coupling:
    """A link no import and no name shows: a change to `changed`, one path glob or several, feeds the
    `tests` globs."""

    changed: str | tuple[str, ...]
    tests: tuple[str, ...]
    why: str

    @property
    def paths(self) -> tuple[str, ...]:
        return (self.changed,) if isinstance(self.changed, str) else self.changed


@dataclass(frozen=True)
class Rules:
    """What a repo declares about its own selection, `repo-tasks.toml`'s `[test]` table without the
    heavy list. Everything is empty by default, and empty means the selector behaves as it does in a
    repo with no table at all. `projects.selection_rules` reads it."""

    scope: str | None = None
    tiers: tuple[str, ...] = ()
    couplings: tuple[Coupling, ...] = ()
    smoke: tuple[str, ...] = ()
    full_run_only: tuple[str, ...] = ()
    hub: int = 0
    depth: Mapping[str, int] = field(default_factory=dict)
    wide_cause: int = 0
    unknown: tuple[str, ...] = ()
    mentioned: tuple[str, ...] = ()
    not_ids: tuple[str, ...] = ()


# The declaration of a repo that declares nothing, as a constant so it can be a parameter default.
NO_RULES = Rules()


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
    changed file, so `--explain` can show them under it.

    The last five say what a narrowed scope did: `left` is each changed file whose reach waits for
    the full gate, with why; `hubs` the modules imported by too many unit tests to follow on a
    branch; `smoke` the tests every selection includes; `tiers` the declared folders, empty when the
    repo declares none."""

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
    scope: str = "safe"
    tiers: tuple[str, ...] = ()
    left: dict[str, str] = field(default_factory=dict)
    hubs: dict[str, int] = field(default_factory=dict)
    smoke: tuple[str, ...] = ()
    # Per changed file `[test] not-ids` covers, the tests its bare name would have added.
    silenced: dict[str, tuple[str, ...]] = field(default_factory=dict)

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
    names: frozenset[str] = frozenset()  # every dotted name a first-party file is imported as
    asks: dict[str, frozenset[str]] = field(default_factory=dict)  # test file -> fixtures it may ask
    used: dict[str, helper_names.Uses] = field(default_factory=dict)  # test file -> what it takes


def _is_test_file(path: str) -> bool:
    name = path.rpartition("/")[2]
    return name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py"))


def _walk(root: Path, base: Path) -> list[str]:
    """Every `.py` file under `base`, as posix paths relative to `root`, sorted. Prunes hidden
    directories and `_SKIPPED_PARTS` while walking, so a `node_modules` is never entered."""
    found: list[str] = []
    for directory, subdirectories, names in os.walk(base):
        subdirectories[:] = sorted(
            name for name in subdirectories if not name.startswith(".") and name not in _SKIPPED_PARTS
        )
        # One `relative_to` a folder: one a file was a sixth of a warm selection.
        prefix = Path(directory).relative_to(root).as_posix()
        prefix = "" if prefix == "." else f"{prefix}/"
        found.extend(f"{prefix}{name}" for name in names if name.endswith(".py"))
    return sorted(found)


def python_files(root: Path) -> list[str]:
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


def module_names(path: str) -> tuple[list[str], str]:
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


def _at_import(tree: ast.AST) -> Iterable[ast.AST]:
    """The nodes that run when the module is imported: everything but what is inside a function."""
    stack = [tree]
    while stack:
        node = stack.pop()
        yield node
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            stack.extend(ast.iter_child_nodes(node))


def _imported(nodes: Iterable[ast.AST], package: str) -> set[str]:
    """Every dotted name a module imports, wherever in it — inside a function or under
    `TYPE_CHECKING` counts too, since either can run. `from a import b` yields both `a` and `a.b`,
    because `b` may be a module or a name inside `a`."""
    found: set[str] = set()
    for node in nodes:
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = absolute_import(node, package)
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


def _cache_file(root: Path) -> Path:
    """Where this checkout's parsed imports are kept: `$XDG_CACHE_HOME` or `~/.cache`, one file per
    checkout, never inside the tree."""
    base = os.environ.get("XDG_CACHE_HOME")
    where = Path(base) if base else Path.home() / ".cache"
    name = hashlib.sha1(str(root.resolve()).encode(), usedforsecurity=False).hexdigest()
    return where / "repo-tasks" / "related" / f"{name}.json"


def _cache_version() -> str:
    """Changes with this module, `helper_names.py` or the interpreter's grammar, which empties the
    cache, so what is extracted can change freely."""
    sources = Path(__file__).read_bytes() + Path(helper_names.__file__).read_bytes()
    digest = hashlib.sha1(sources, usedforsecurity=False).hexdigest()
    return f"{sys.version_info.major}.{sys.version_info.minor}-{digest}"


def _read_cache(path: Path, version: str) -> dict[str, list[object]]:
    try:
        data = cast(dict[str, object], json.loads(path.read_text(encoding="utf-8")))
        return cast(dict[str, list[object]], data["files"]) if data["version"] == version else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def _write_cache(path: Path, version: str, files: Mapping[str, list[object]]) -> None:
    """Whole or not at all: written beside it, then renamed over it, so two runs at once leave one of
    their two versions and never a mix. A lost write only costs the next run its parsing."""
    partial = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        partial.write_text(json.dumps({"version": version, "files": files}), encoding="utf-8")
        partial.replace(path)
    except OSError:
        with contextlib.suppress(OSError):
            partial.unlink()


def _parse_file(content: bytes, path: str, package: str) -> list[object]:
    """What the cache keeps of one file: [every dotted name it imports, for a package's `__init__`
    those it imports outside a function, for a test file the names it may ask fixtures by, and its
    `helper_names.Uses`]. All None where the file does not parse."""
    try:
        tree = ast.parse(content.decode("utf-8"))
    except (SyntaxError, UnicodeDecodeError, ValueError):
        return [None, None, None, None]
    nodes = list(ast.walk(tree))
    is_init = PurePosixPath(path).name == "__init__.py"
    eager = sorted(_imported(_at_import(tree), package)) if is_init else None
    is_test = _is_test_file(path)
    asks = sorted(helper_names.requested_in(nodes)) if is_test else None
    used = helper_names.uses(nodes, package) if is_test else None
    return [sorted(_imported(nodes, package)), eager, asks, used]


_Facts = tuple[dict[str, list[str] | None], dict[str, frozenset[str]], dict[str, helper_names.Uses]]


def _all_imports(root: Path, packages: Mapping[str, str], eager_inits: bool) -> _Facts:
    """(path -> the dotted names it imports, None where it does not parse; test file -> the fixture
    names it may ask; test file -> its `Uses`), from the cache where the content is the cached one's.
    With `eager_inits`, an `__init__.py`'s imports made inside a function are left out."""
    cache = _cache_file(root)
    version = _cache_version()
    old = _read_cache(cache, version)
    new: dict[str, list[object]] = {}
    found: dict[str, list[str] | None] = {}
    asked: dict[str, frozenset[str]] = {}
    taking: dict[str, helper_names.Uses] = {}
    for path, package in packages.items():
        try:
            content = (root / path).read_bytes()
        except OSError:
            found[path] = None
            continue
        digest = hashlib.sha1(content, usedforsecurity=False).hexdigest()
        entry: list[object] = old.get(path) or []
        if not entry or entry[0] != digest:
            entry = [digest, *_parse_file(content, path, package)]
        names, eager, asks = cast("list[list[str] | None]", entry[1:4])
        found[path] = eager if eager_inits and eager is not None else names
        if asks is not None:
            asked[path] = frozenset(asks)
            taking[path] = cast(helper_names.Uses, entry[4])
        new[path] = entry
    if new != old:
        _write_cache(cache, version, new)
    return found, asked, taking


def _build_graph(root: Path, gone: Sequence[str] = (), *, eager_inits: bool = False) -> _Graph:
    """`gone` is deleted Python files to keep as nodes, so whatever still imports one is found: that
    is the import which now fails."""
    files = sorted({*python_files(root), *gone})
    index: dict[str, set[str]] = {}
    package_of: dict[str, str] = {}
    for path in files:
        names, package = module_names(path)
        package_of[path] = package
        for name in names:
            index.setdefault(name, set()).add(path)
    importers: dict[str, set[str]] = {path: set() for path in files}
    broken: list[str] = []
    packages = {path: package_of[path] for path in files if path not in gone}
    parsed, asks, used = _all_imports(root, packages, eager_inits)
    for path, imported in parsed.items():
        if imported is None:
            # Only a hole in the graph of src/ and tests/ is a reason to run everything: Python
            # elsewhere (a template with placeholders in it, say) can be unparseable on purpose.
            if path.startswith((f"{_SRC}/", f"{_TESTS}/")):
                broken.append(path)
            continue
        for dotted in imported:
            for prefix in _prefixes(dotted):
                for target in index.get(prefix, ()):
                    if target != path:
                        importers[target].add(path)
    names = frozenset(index)
    return _Graph(importers=importers, paths=set(files), broken=broken, names=names, asks=asks, used=used)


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


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return ""


class _Fixtures:
    """Which tests take a fixture a `conftest.py` defines. Such a test depends on what that conftest
    imports, **one hop**: no further, since a fixture that builds the whole program would tie every
    test to every module. Parsed only when asked, and once.

    With `known`, the tree's module names, a fixture brings only the modules it names."""

    def __init__(
        self,
        root: Path,
        tier: Sequence[str],
        asks: Mapping[str, frozenset[str]],
        known: frozenset[str] | None = None,
    ) -> None:
        self._root = root
        self._tier = tier
        self._asks = asks
        self._known = known
        self._named: dict[str, dict[str, frozenset[str]]] = {}
        self._users: dict[str, list[str]] = {}

    def _modules(self, conftest: str) -> dict[str, frozenset[str]]:
        if conftest not in self._named:
            source = _read(self._root / conftest)
            package = module_names(conftest)[1]
            self._named[conftest] = helper_names.fixture_modules(source, package, self._known or frozenset())
        return self._named[conftest]

    def _taking(self, conftest: str, names: frozenset[str]) -> list[str]:
        parent = PurePosixPath(conftest).parent.as_posix()
        below = "" if parent == "." else f"{parent}/"
        asking = (test for test in self._tier if test.startswith(below))
        return [test for test in asking if names & self._asks.get(test, frozenset())]

    def users(self, conftest: str, changed: str) -> list[str]:
        """The tests taking a fixture of `conftest`, which imports `changed`, that brings it."""
        if self._known is None:
            if conftest not in self._users:
                self._users[conftest] = self._taking(conftest, helper_names.fixture_names(_read(self._root / conftest)))
            return self._users[conftest]
        wanted = frozenset(module_names(changed)[0])
        return self._taking(
            conftest, frozenset(name for name, named in self._modules(conftest).items() if named & wanted)
        )


def _tier_dir(root: Path) -> str:
    """The directory the unit tier lives in: `tests/unit` where that exists, which is what the
    shipped `pytest.ini`'s `testpaths` names, and otherwise `tests/`, the flat layout `testing.unit`
    supports through pytest's own fallback."""
    return _UNIT_TIER if (root / _UNIT_TIER).is_dir() else _TESTS


def declared_tiers(root: Path, tiers: Iterable[str]) -> tuple[str, ...]:
    """The `[test] tiers` folders that exist, in the order declared, as posix paths."""
    spelled = (tier.replace("\\", "/").strip("/") for tier in tiers)
    return tuple(tier for tier in dict.fromkeys(spelled) if (root / tier).is_dir())


def _tier_dirs(root: Path, tiers: Iterable[str]) -> tuple[str, ...]:
    """The folders selection picks from: the declared ones, else the unit tier."""
    return declared_tiers(root, tiers) or (_tier_dir(root),)


def tier_tests(root: Path, tiers: Iterable[str] = ()) -> list[str]:
    """The test files selection may pick from: every test module under the declared `tiers`, else
    under `_tier_dir`. Reads the file names and parses nothing, so it is cheap enough for a check
    that only needs the list."""
    found = {
        path
        for tier in _tier_dirs(root, tiers)
        if (root / tier).is_dir()
        for path in _walk(root, root / tier)
        if _is_test_file(path)
    }
    return sorted(found)


def _compile(pattern: str) -> re.Pattern[str]:
    """A repo-relative glob as a regex over a posix path: `*` and `?` stay inside one directory,
    `**` crosses them. Matched against strings rather than the disk, since a deleted file is a change
    too. Python 3.13 has `PurePath.full_match`; this package supports older ones."""
    pieces: list[str] = []
    for token in re.findall(r"\*\*/|\*\*|\*|\?|\[!?[^]]+\]|.", pattern.replace("\\", "/")):
        if token == "**/":
            pieces.append("(?:[^/]*/)*")
        elif token == "**":
            pieces.append(".*")
        elif token == "*":
            pieces.append("[^/]*")
        elif token == "?":
            pieces.append("[^/]")
        elif len(token) > 1:
            pieces.append("[^" + token[2:] if token[1] == "!" else token)
        else:
            pieces.append(re.escape(token))
    return re.compile("".join(pieces))


def _matching(paths: Iterable[str], patterns: Iterable[str]) -> list[str]:
    compiled = [_compile(pattern) for pattern in patterns]
    return [path for path in paths if any(regex.fullmatch(path) for regex in compiled)]


def rules_problems(root: Path, rules: Rules) -> list[str]:
    """One sentence for each declaration that does nothing: a folder that is not there, a test glob
    that names no test file, a key nothing reads. Each reads as if it held something."""
    present = declared_tiers(root, rules.tiers)
    tier = tier_tests(root, rules.tiers)
    where = "repo-tasks.toml"
    problems = [f'`[test]` key "{key}" in {where} is not one that is read' for key in rules.unknown]
    problems.extend(
        f'`[test] tiers` folder "{name}" in {where} does not exist, so nothing is selected from it'
        for name in rules.tiers
        if name.replace("\\", "/").strip("/") not in present
    )
    problems.extend(
        f'`[test] couplings` entry for "{named}" in {where} names "{glob}", which matches no test file'
        for coupling in rules.couplings
        for named in [", ".join(coupling.paths)]
        for glob in coupling.tests
        if not _matching(tier, [glob])
    )
    problems.extend(
        f'`[test] smoke` entry "{glob}" in {where} matches no test file'
        for glob in rules.smoke
        if not _matching(tier, [glob])
    )
    return problems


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


def resolve_heavy(
    root: Path, patterns: Iterable[str], tiers: Iterable[str] = ()
) -> tuple[frozenset[str], tuple[str, ...]]:
    """The unit-tier test files a heavy list names, and the entries that name none.

    An entry is a path or a glob relative to the repo (`**` crosses directories). It counts only for
    a file the unit tier runs: one that matches an integration test, or a helper, is as dead as a
    typo. The second value is what to print, since a silently dropped entry is the trap — the list
    reads as protecting a slow test the selection will in fact keep running. With `[test] tiers`
    declared, a file in any of them counts."""
    tier = set(tier_tests(root, tiers))
    files: set[str] = set()
    unmatched: list[str] = []
    for pattern in dict.fromkeys(patterns):
        found = _glob(root, pattern) & tier
        files |= found
        if not found:
            unmatched.append(pattern)
    return frozenset(files), tuple(unmatched)


def heavy_problems(root: Path, patterns: Iterable[str], tiers: Iterable[str] = ()) -> list[str]:
    """One sentence per heavy-list entry that names no unit-tier test file, for `test.related` and
    `inv doctor` to print. The wording says what the entry fails to do, which is hold a test back:
    an entry that matches nothing looks like protection and is none."""
    _, unmatched = resolve_heavy(root, patterns, tiers)
    where = "the declared tiers" if tiers else "the unit tier"
    return [
        f'`[test] heavy` entry "{entry}" in repo-tasks.toml matches no test file in {where}, '
        "so it holds nothing back (a typo, a moved file, or a test outside the tier)"
        for entry in unmatched
    ]


def _hold_back_heavy(
    why: dict[str, str], own: set[str], heavy: frozenset[str], weak: set[str]
) -> tuple[dict[str, str], dict[str, str]]:
    """Split one file's tests into those to run and the heavy ones held back, with the note saying
    why. A heavy test stays when it is the file's own area or was reached by something other than
    an import. `weak` names those reached only by a document's name or a mention of it, which hold
    back like an import."""
    held = {
        test: f"{note}; heavy, runs in the full gate or with --all-heavy"
        for test, note in why.items()
        if test in heavy and test not in own and (test in weak or _is_import_reason(note))
    }
    return {test: note for test, note in why.items() if test not in held}, held


def _is_import_reason(reason: str) -> bool:
    """Whether a test was reached only by importing the change. A heavy test imports widely, so
    that alone is not enough to run it; being changed, named for the file, or mentioning it is."""
    return reason.startswith(_IMPORT_KINDS)


# Stems too common to be an id: every repo has a README, and most data folders an index.
_PLAIN_STEMS = frozenset({"readme", "index", "default", "config", "__init__"})
_SHORTEST_ID = 4
# Prose, which is named by words every test uses: its id is read as written, and ties no test by name.
# Not `.txt`: outside a docs folder it is more often content the code loads, and a test wrongly picked
# costs seconds where one wrongly skipped costs a bug.
_DOCUMENTS = frozenset({".md", ".rst"})


def _asset_id(changed: str) -> str | None:
    """The id a data file goes by, its stem, or None where the stem is too plain to be one."""
    path = PurePosixPath(changed)
    stem = path.stem
    if path.suffix == ".py" or len(stem) < _SHORTEST_ID or stem.lower() in _PLAIN_STEMS:
        return None
    return stem


def _id_mentions(texts: dict[str, str], changed: str) -> dict[str, str]:
    """The tests that name a data file as content without its extension: the id in quotes, or
    `folder/id`, in any case unless it is a document. Never the bare word, which prose and
    identifiers are full of."""
    path = PurePosixPath(changed)
    stem = _asset_id(changed)
    if stem is None:
        return {}
    word = re.escape(stem)
    patterns = [rf"""(["']){word}\1"""]
    if path.parent.name:
        patterns.append(rf"(?<![\w-]){re.escape(path.parent.name)}/{word}(?![\w.-])")
    case = re.NOFLAG if path.suffix.lower() in _DOCUMENTS else re.IGNORECASE
    named = re.compile("|".join(patterns), case)
    # The plain search first: a regex over every test file is most of what a data file costs.
    wanted = stem.lower()
    note = f"text mention of {stem}, the id of {changed}"
    return {test: note for test, text in texts.items() if wanted in text.lower() and named.search(text)}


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


class _Hubs:
    """The merge scope's rule for a much-imported module, where `[test] hub` is declared. A hub is a
    module more than `hub` files outside `tests/` import. A change **to** one is followed to its
    direct importers alone, and no chain of three imports is followed **through** one: a hub two
    imports from a test is reached, and what it imports is not."""

    def __init__(self, graph: _Graph, limit: int) -> None:
        self.found = frozenset(
            path
            for path, importers in graph.importers.items()
            if limit and sum(1 for importer in importers if not importer.startswith(f"{_TESTS}/")) > limit
        )
        self._imports: dict[str, list[str]] = {}
        for target, importers in graph.importers.items():
            for importer in importers:
                self._imports.setdefault(importer, []).append(target)
        self._reach: dict[str, set[str]] = {}

    def reach(self, test: str) -> set[str]:
        """What `test` reaches by imports without going through a hub two or more imports away."""
        if test not in self._reach:
            seen = {test}
            frontier = [test]
            hop = 0
            while frontier:
                hop += 1
                expand = (name for name in frontier if hop <= 2 or name not in self.found)
                frontier = [target for name in expand for target in self._imports.get(name, ()) if target not in seen]
                seen.update(frontier)
            self._reach[test] = seen
        return self._reach[test]


@dataclass(frozen=True)
class _Tree:
    """What `select` knows about the checkout, read once."""

    graph: _Graph
    tier: list[str]
    tier_dirs: tuple[str, ...]
    unit_dir: str
    texts: dict[str, str]
    root: Path
    depth: int | None
    scope: str
    rules: Rules
    fixtures: _Fixtures
    hubs: _Hubs | None = None
    before: Mapping[str, str] = field(default_factory=dict)

    @property
    def narrowed(self) -> bool:
        return self.scope != "safe"

    @property
    def branch(self) -> bool:
        return self.scope == "branch"


def _inside(path: str, directories: Iterable[str]) -> bool:
    return any(path.startswith(f"{directory}/") for directory in directories)


def _reaches_tier(conftest_dir: str, tier_dirs: tuple[str, ...]) -> bool:
    """Whether a `conftest.py` in this directory can supply fixtures to a test of the tier. Pytest
    applies one to the tests at or below its directory, so the tier's own, and every ancestor's,
    count. One inside a sibling tier under `tests/` (the integration tier's) does not. Only `tests/`
    is judged: a `conftest.py` anywhere else is not placed, and the safe answer for it is yes."""
    if not conftest_dir.startswith(f"{_TESTS}/"):
        return True
    return any(f"{tier}/".startswith(f"{conftest_dir}/") or conftest_dir.startswith(f"{tier}/") for tier in tier_dirs)


def _trigger(path: str, exists: bool, tier_dirs: tuple[str, ...]) -> str | None:
    """Why this one changed file forces the whole tier, as what follows `it`, or None.
    Everything here is a change whose effect on a test no import and no name can show."""
    name = PurePosixPath(path).name
    if name in _SHARED_CONFIG:
        return "changed (configuration every test runs under)"
    if name == _CONFTEST and _reaches_tier(PurePosixPath(path).parent.as_posix(), tier_dirs):
        return "changed (fixtures any test may take)"
    if not exists and name.endswith(".py") and not _is_test_file(path):
        return "was deleted or renamed (what imported it cannot be followed)"
    return None


def _outside_tier(path: str, tier_dirs: tuple[str, ...]) -> bool:
    """A file under `tests/` that is in another tier's directory, which this selection never runs."""
    return path.startswith(f"{_TESTS}/") and not _inside(path, tier_dirs)


def _unmapped_trigger(path: str, graph: _Graph, tier_dirs: tuple[str, ...]) -> str | None:
    """Why a changed file no test reaches still cannot be left out, as what follows `it`, or None where
    leaving it out is right. A file the graph does not hold (a data file, Python in a hidden or
    output directory) is something no import graph describes. A Python helper inside the tier that
    no test imports may still be loaded by name (`pytest_plugins`, `-p`), where a module anywhere
    else that nobody imports is only reported, as `unattributed`."""
    if path not in graph.paths:
        return "is not mapped to any test and no test mentions it"
    if tier_dir := next((tier for tier in tier_dirs if path.startswith(f"{tier}/")), None):
        return f"is a helper under {tier_dir} that no test imports (it may be loaded by name)"
    return None


def _bound(tree: _Tree, test: str) -> int | None:
    """How many import hops reach this test. `safe` takes the caller's bound, none by default. The
    narrowed scopes also read the repo's per-tier `depth`, and a branch follows a unit test's direct
    import and nothing else."""
    if not tree.narrowed:
        return tree.depth
    if tree.branch:
        return 1 if _inside(test, (tree.unit_dir,)) else 0
    bounds = [tree.depth, *(hops for tier, hops in tree.rules.depth.items() if _inside(test, (tier.strip("/"),)))]
    return min((bound for bound in bounds if bound is not None), default=None)


@dataclass
class _Picks:
    """What one changed file selects: the tests with the reason for each; the ones left out of reach,
    with the reason each would have been selected; the ones that are the file's own area (changed,
    named for it or coupled to it, which a heavy test runs for and an import alone does not); and
    how many unit tests import it, when that made it a hub."""

    why: dict[str, str] = field(default_factory=dict)
    cut: dict[str, str] = field(default_factory=dict)
    own: set[str] = field(default_factory=set)
    hub: int = 0
    by_name: bool = False  # a helper read by name: an empty answer is an answer
    weak: set[str] = field(default_factory=set)  # tied by a document's name or a mention of it
    silenced: set[str] = field(default_factory=set)  # what `[test] not-ids` kept the name from picking


def _left_out(tree: _Tree, test: str, hops: int, note: str, hub: int) -> str | None:
    """Why an importer is not selected, or None where it is."""
    if hub and hops == 1:
        return f"left to the merge, {hub} unit tests import it directly: {note}"
    bound = _bound(tree, test)
    if bound is None or hops <= bound:
        return None
    return f"left to the merge: {note}" if tree.branch else f"beyond depth {bound}: {note}"


def _beyond_a_hub(tree: _Tree, path: str, test: str, hops: int, note: str) -> str | None:
    """Why the merge's hub rule leaves this importer for the full gate, or None."""
    if tree.hubs is None or hops == 1:
        return None
    if path in tree.hubs.found:
        return f"left to the full gate, {path} is a hub and only its direct importers are followed: {note}"
    if path not in tree.hubs.reach(test):
        return f"left to the full gate, three imports or more through a hub: {note}"
    return None


def _follow_imports(tree: _Tree, path: str, picks: _Picks) -> None:
    reached = _reached_from(tree.graph, path)
    through: dict[str, str] = {}
    for importer in sorted(tree.graph.importers.get(path, ())):
        if PurePosixPath(importer).name == _CONFTEST:
            for test in tree.fixtures.users(importer, path):
                through.setdefault(test, importer)
    if tree.branch and tree.rules.hub:
        unit = (test for test in tree.tier if _inside(test, (tree.unit_dir,)))
        direct = sum(1 for test in unit if reached.get(test, (0, ""))[0] == 1 or test in through)
        picks.hub = direct if direct > tree.rules.hub else 0
    for importer, (hops, _) in reached.items():
        if importer not in tree.tier:
            continue
        note = _hops_note(path, importer, reached)
        if left := _left_out(tree, importer, hops, note, picks.hub) or _beyond_a_hub(tree, path, importer, hops, note):
            picks.cut.setdefault(importer, left)
        else:
            picks.why.setdefault(importer, note)
    for test, conftest in through.items():
        note = f"fixture import of {path} via {conftest}"
        if left := _left_out(tree, test, 1, note, picks.hub):
            picks.cut.setdefault(test, left)
        else:
            picks.why.setdefault(test, note)


def _nameless(tree: _Tree, path: str) -> bool:
    """Whether `[test] not-ids` says this data file's bare name ties it to no test. Never a Python
    file, whose `test_<name>.py` is a convention and not chance."""
    return not path.endswith(".py") and bool(_matching([path], tree.rules.not_ids))


def _follow_name(tree: _Tree, path: str, picks: _Picks) -> None:
    # A branch reads no test's text, so there the name is what ties a data file to its test too.
    module = path in tree.graph.paths and not _is_test_file(path)
    if _nameless(tree, path) or not (module or (tree.branch and not path.endswith(".py"))):
        return
    names = _named_for(PurePosixPath(path).stem.replace("-", "_"))
    for test in tree.tier:
        if PurePosixPath(test).name in names:
            picks.why.setdefault(test, f"named for {path}")
            picks.own.add(test)


def _follow_stem(tree: _Tree, path: str, picks: _Picks) -> None:
    """A narrowed scope also ties a data file to the tests with its id inside their file name:
    `doors.ink` to `test_iso_doors.py`."""
    stem = _asset_id(path)
    if stem is None or PurePosixPath(path).suffix.lower() in _DOCUMENTS or _nameless(tree, path):
        return
    wanted = stem.lower().replace("-", "_")
    for test in tree.tier:
        if wanted in PurePosixPath(test).stem.lower():
            picks.why.setdefault(test, f"named for {path}")
            picks.own.add(test)


def _is_document(tree: _Tree, path: str) -> bool:
    """Prose a narrowed scope reads by name only where `[test] mentioned` says so. A file under
    `tests/` is a test's data whatever its suffix."""
    return tree.narrowed and not path.startswith(f"{_TESTS}/") and PurePosixPath(path).suffix.lower() in _DOCUMENTS


def _is_unread(tree: _Tree, path: str) -> bool:
    return _is_document(tree, path) and not _matching([path], tree.rules.mentioned)


def _follow_text(tree: _Tree, path: str, picks: _Picks) -> None:
    """The tests tied to a changed file by name, then where nothing else was found by a mention."""
    _follow_name(tree, path, picks)
    if not picks.why and not picks.by_name:
        _follow_mentions(tree, path, picks)
    # After the mentions, so a name match never stands in for them.
    if tree.narrowed:
        _follow_stem(tree, path, picks)


def _helper_users(tree: _Tree, path: str) -> frozenset[str] | None:
    """The tests a changed test helper reaches by the names they take (`helper_names.py`); None for
    anything else, or where names cannot tell, which leaves it to the imports."""
    name = PurePosixPath(path).name
    before = tree.before.get(path)
    if before is None or not path.startswith(f"{_TESTS}/") or name in (_CONFTEST, "__init__.py"):
        return None
    if _is_test_file(path):
        return None
    importers = {
        importer: (_read(tree.root / importer), module_names(importer)[1])
        for importer in sorted(tree.graph.importers.get(path, ()))
    }
    modules = frozenset(module_names(path)[0])
    after = _read(tree.root / path)
    found = helper_names.users(modules, before, after, importers, tree.texts, tree.graph.asks, tree.graph.used)
    if found is None:
        return None
    # A test that imports one of those tests runs what it defines.
    also = {test for user in found for test in tree.graph.importers.get(user, ()) if test in tree.texts}
    return found | also


def _follow_helper(tree: _Tree, path: str, users: frozenset[str], picks: _Picks) -> None:
    if tree.branch and tree.rules.hub:
        direct = sum(1 for test in users if _inside(test, (tree.unit_dir,)))
        picks.hub = direct if direct > tree.rules.hub else 0
    for test in sorted(users):
        note = f"takes a changed name of {path}"
        if left := _left_out(tree, test, 1, note, picks.hub):
            picks.cut.setdefault(test, left)
        else:
            picks.why.setdefault(test, note)
    picks.by_name = True


def _follow_mentions(tree: _Tree, path: str, picks: _Picks) -> None:
    mentions = _mentions(tree.texts, path)
    # A narrowed scope also reads a data file's id. Not `safe`, where it would turn "every test" into
    # a selection.
    if tree.narrowed and not _nameless(tree, path):
        mentions = {**_id_mentions(tree.texts, path), **mentions}
    for test, note in mentions.items():
        if tree.branch:
            picks.cut.setdefault(test, f"left to the merge: {note}")
        else:
            picks.why[test] = note


def _tests_for(tree: _Tree, path: str, exists: bool, follow: bool) -> _Picks:
    """The tests the import closure, the name, a mention and the couplings select for one changed
    file. `follow` is false for a file whose importers wait for the full gate."""
    picks = _Picks()
    if exists and path in tree.tier:
        picks.why[path] = "test changed"
        picks.own.add(path)
    known = path in tree.graph.paths
    users = _helper_users(tree, path) if tree.narrowed and follow and exists else None
    if users is not None:
        _follow_helper(tree, path, users, picks)
    elif known and follow:
        _follow_imports(tree, path, picks)
    if not _is_document(tree, path):
        _follow_text(tree, path, picks)
    elif not _is_unread(tree, path):
        # A document is never a heavy test's own area: its words are every test's words.
        before = set(picks.why)
        _follow_text(tree, path, picks)
        picks.weak = set(picks.why) - before
        picks.own -= picks.weak
    # Added after the rest, so declaring a coupling never takes a test out of a selection.
    for coupling in tree.rules.couplings:
        if _matching([path], coupling.paths):
            for test in _matching(tree.tier, coupling.tests):
                picks.why.setdefault(test, f"{_COUPLED}{path}: {coupling.why}")
                picks.own.add(test)
    if tree.narrowed and _nameless(tree, path):
        named = _tests_for(replace(tree, rules=replace(tree.rules, not_ids=())), path, exists, follow)
        picks.silenced = {*named.why, *named.cut} - {*picks.why, *picks.cut}
    return picks


def _hold_for_the_merge(why: dict[str, str]) -> dict[str, str]:
    return {test: f"{note}; heavy, left to the merge (--all-heavy runs it)" for test, note in why.items()}


@dataclass
class _Found:
    """What `select` gathers over the changed files."""

    picked: set[str] = field(default_factory=set)
    cut: dict[str, str] = field(default_factory=dict)
    reasons: dict[str, dict[str, str]] = field(default_factory=dict)
    unattributed: list[str] = field(default_factory=list)
    outside: list[str] = field(default_factory=list)
    skipped: dict[str, str] = field(default_factory=dict)
    held: dict[str, dict[str, str]] = field(default_factory=dict)
    forced: dict[str, str] = field(default_factory=dict)
    triggers: list[str] = field(default_factory=list)
    left: dict[str, str] = field(default_factory=dict)
    hubs: dict[str, int] = field(default_factory=dict)
    silenced: dict[str, set[str]] = field(default_factory=dict)

    def give_up(self, tree: _Tree, path: str, why: str) -> None:
        """A change nothing can place: every test in `safe`, and said to wait for the full gate in a
        narrowed scope."""
        if tree.narrowed:
            self.left.setdefault(path, why)
        else:
            self.forced[path] = why
            self.triggers.append(f"{path} {why}")


def _place(tree: _Tree, found: _Found, path: str, exists: bool, held_back: frozenset[str]) -> None:
    """Select for one changed file."""
    full_only = tree.narrowed and bool(_matching([path], tree.rules.full_run_only))
    if full_only:
        found.left[path] = "is listed in full-run-only: its importers are not followed"
    elif trigger := _trigger(path, exists, tree.tier_dirs):
        found.give_up(tree, path, trigger)
        if not tree.narrowed:
            found.reasons[path] = {}
            return
    picks = _tests_for(tree, path, exists, follow=not full_only)
    # Judged before the heavy ones are set aside: a file whose only tests are heavy has tests. In a
    # narrowed scope so has one whose tests are all left for a later step.
    attributed = bool(picks.why) or picks.by_name or (tree.narrowed and bool(picks.cut))
    if tree.branch:
        held = _hold_for_the_merge({test: note for test, note in picks.why.items() if test in held_back})
        why = {test: note for test, note in picks.why.items() if test not in held}
    else:
        why, held = _hold_back_heavy(picks.why, picks.own, held_back, picks.weak)
    found.skipped = {**held, **found.skipped}
    found.held[path] = held
    found.reasons[path] = why
    found.picked.update(why)
    if picks.hub:
        found.hubs[path] = picks.hub
    found.silenced[path] = picks.silenced
    for test, note in picks.cut.items():
        found.cut.setdefault(test, note)
    # A deleted test has nothing to run and nothing left to attribute.
    if attributed or full_only or (not exists and _is_test_file(path)):
        return
    if _outside_tier(path, tree.tier_dirs):
        found.outside.append(path)
        return
    found.unattributed.append(path)
    if unmapped := _left_over(tree, path):
        found.give_up(tree, path, unmapped)


def _left_over(tree: _Tree, path: str) -> str | None:
    """Why a changed file no test reaches still cannot be left out, or None where it can."""
    if _is_unread(tree, path):
        return "is a document, read by name only under [test] mentioned or a coupling"
    return _unmapped_trigger(path, tree.graph, tree.tier_dirs)


class Selector:
    """`select` over one tree, with the graph and the test texts read once: for a caller that asks
    about many changes, such as `inv imports.report`."""

    def __init__(
        self,
        root: Path,
        *,
        depth: int | None = None,
        heavy: frozenset[str] = frozenset(),
        include_heavy: bool = False,
        scope: str = "safe",
        rules: Rules = NO_RULES,
        gone: Sequence[str] = (),
        before: Mapping[str, str] | None = None,
    ) -> None:
        self.root = root
        self.tier = tier_tests(root, rules.tiers)
        graph = _build_graph(root, gone, eager_inits=scope != "safe")
        self._tree = _Tree(
            root=root,
            graph=graph,
            tier=self.tier,
            tier_dirs=_tier_dirs(root, rules.tiers),
            unit_dir=_tier_dir(root),
            texts=_test_texts(root, self.tier),
            depth=depth,
            scope=scope,
            rules=rules,
            fixtures=_Fixtures(root, self.tier, graph.asks, None if scope == "safe" else graph.names),
            hubs=_Hubs(graph, rules.hub) if scope == "merge" and rules.hub else None,
            before=before or {},
        )
        self._held_back = frozenset[str]() if include_heavy else heavy

    def select(self, changed: Sequence[str]) -> Selection:
        """`select`'s answer for these changed paths."""
        root, tree, tier, held_back = self.root, self._tree, self.tier, self._held_back
        scope, rules, graph = tree.scope, tree.rules, tree.graph
        paths = tuple(sorted(set(changed)))
        found = _Found()
        for path in graph.broken:
            found.give_up(tree, path, "does not parse")
        for path in paths:
            _place(tree, found, path, (root / path).is_file(), held_back)

        tiers = declared_tiers(root, rules.tiers)
        if found.triggers:
            extra = f" (and {len(found.triggers) - 1} more)" if len(found.triggers) > 1 else ""
            return Selection(
                changed=paths,
                tests=tuple(tier),
                total=len(tier),
                indirect=(),
                unattributed=tuple(found.unattributed),
                reasons=found.reasons,
                fallback=found.triggers[0] + extra,
                triggers=found.forced,
                out_of_tier=tuple(found.outside),
                tiers=tiers,
            )
        smoke = tuple(_matching(tier, rules.smoke)) if paths else ()
        if tree.branch:
            held = _hold_for_the_merge({test: "smoke" for test in smoke if test in held_back})
            found.skipped = {**held, **found.skipped}
            smoke = tuple(test for test in smoke if test not in held)
        picked = found.picked | set(smoke)
        # A test the bound cut for one file but another file selected is not missing.
        indirect = tuple(sorted(set(found.cut) - picked - set(found.skipped)))
        return Selection(
            changed=paths,
            tests=tuple(sorted(picked)),
            total=len(tier),
            indirect=indirect,
            unattributed=tuple(found.unattributed),
            reasons=found.reasons,
            cut_reasons={test: found.cut[test] for test in indirect},
            out_of_tier=tuple(found.outside),
            # One that another file's own-area rule selected is running, so it is not skipped.
            skipped_heavy={test: found.skipped[test] for test in sorted(found.skipped) if test not in picked},
            held_heavy={path: held for path, held in found.held.items() if held},
            scope=scope,
            tiers=tiers,
            left=found.left,
            hubs=found.hubs,
            smoke=smoke,
            # Only what nothing else brought in: a test another file picked was not lost.
            silenced={path: tuple(sorted(tests - picked)) for path, tests in found.silenced.items() if tests - picked},
        )


def select(
    root: Path,
    changed: Sequence[str],
    *,
    depth: int | None = None,
    heavy: frozenset[str] = frozenset(),
    include_heavy: bool = False,
    scope: str = "safe",
    rules: Rules = NO_RULES,
    before: Mapping[str, str] | None = None,
) -> Selection:
    """The tests the `changed` paths (posix, relative to `root`) make relevant.

    In the `safe` scope it falls back to every test, naming the first file that caused it, for a
    change to shared configuration (`pyproject.toml`, `uv.lock`, `pytest.ini`, `tox.ini`), any
    `conftest.py`, a deleted or renamed Python file that is not itself a test, a Python file under
    `src/` or `tests/` that does not parse (an import graph with a hole in it proves nothing), and a
    non-Python file that no test mentions. Whether a file was deleted is read off the disk, so the
    caller should list a rename as its two paths — `git diff --no-renames` does.

    `merge` and `branch` never fall back: each such file is listed in `Selection.left` as waiting for
    the full gate, and a deleted module is followed to whatever still imports it. They read
    `rules.full_run_only` and `rules.depth`; `branch` also takes only a unit test's direct import
    (none at all for a module more than `rules.hub` unit tests import), no text mention and no heavy
    file. Couplings and smoke tests count in every scope.

    In a narrowed scope, `before` (path -> the file as it was) lets a changed test helper reach only
    the tests that take a name the change touched; a data file's id counts as a mention; and with
    `rules.hub` declared, `merge` follows no chain of three imports through a hub.

    `depth` bounds how many import hops count. None, the default, is no bound; a bounded run
    reports the tests it left out in `Selection.indirect` instead of dropping them.

    `heavy` is the set of expensive test files (`resolve_heavy`). Outside `branch` a heavy test runs
    when it is the change's own area — it changed, is named for a changed file, mentions one or is
    coupled to one — and not for an import alone, since heavy tests import widely; it is listed in
    `Selection.skipped_heavy` instead, with the reason. `include_heavy` turns that off. A fallback
    runs every test, heavy files included, and the full gate and `--verify` run them too: skipped is
    never ignored."""
    gone = [path for path in changed if path.endswith(".py") and not (root / path).is_file()] if scope != "safe" else []
    selector = Selector(
        root,
        depth=depth,
        heavy=heavy,
        include_heavy=include_heavy,
        scope=scope,
        rules=rules,
        gone=gone,
        before=before,
    )
    return selector.select(changed)


def select_everything(root: Path, reason: str, changed: Sequence[str] = (), *, rules: Rules = NO_RULES) -> Selection:
    """The whole unit tier, for a caller that could not tell what changed (no merge base, not a
    git checkout). Same shape as a fallback `select` returns, so everything downstream treats the
    two alike."""
    tier = tier_tests(root, rules.tiers)
    return Selection(
        changed=tuple(sorted(set(changed))),
        tests=tuple(tier),
        total=len(tier),
        indirect=(),
        unattributed=(),
        reasons={},
        fallback=reason,
        tiers=declared_tiers(root, rules.tiers),
    )


def outside_selection(root: Path, selection: Selection) -> tuple[str, ...]:
    """The unit-tier test files a selection left out: what `--verify` runs to see whether any of
    them fails."""
    chosen = set(selection.tests)
    return tuple(test for test in tier_tests(root, selection.tiers) if test not in chosen)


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
        names.extend(name for name in module_names(path)[0] if "." in name)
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
        narrowed = {"branch": "left to the merge", "merge": "left out of reach"}
        beyond = narrowed.get(selection.scope, "beyond the depth bound")
        line += f"; {len(selection.indirect)} {beyond}"
    if selection.out_of_tier:
        line += f"; {len(selection.out_of_tier)} {_outside_title(selection)}"
    if selection.skipped_heavy:
        line += f"; {len(selection.skipped_heavy)} heavy skipped (--all-heavy runs them)"
    return line


def _outside_title(selection: Selection) -> str:
    return "outside the selected tiers" if selection.tiers else "outside the unit tier"


_MISSES = {
    "merge": (
        "scope merge: imports only as deep as [test.depth] says, "
        "no import a package's __init__.py makes inside a function, none of three or more through a [test] hub "
        "module, a test helper only to the tests taking a changed name, and no change runs every test; "
        "`inv quality.check` covers the rest before a push"
    ),
    "branch": (
        "scope branch: changed, named, coupled and smoke tests and a unit test's direct import, no heavy "
        "file; `inv test.related --scope merge` covers the rest at the merge, `inv quality.check` everything"
    ),
}


# The most test files one line about a silenced name lists.
_NAMED = 3


def scope_lines(selection: Selection) -> list[str]:
    """What a narrowed scope accepts missing, then each thing it left for a later step. Nothing in
    `safe`, and nothing for a selection that fell back to every test."""
    if selection.scope not in _MISSES or selection.fallback:
        return []
    lines = [_MISSES[selection.scope]]
    lines.extend(
        f"left to the merge: {path} is imported directly by {count} unit tests, more than [test] hub"
        for path, count in selection.hubs.items()
    )
    lines.extend(f"left to the full gate: {path} {why}" for path, why in selection.left.items())
    lines.extend(
        f"not-ids: the name of {path} ties it to no test, so {len(tests)} it would have tied are not run: "
        f"{', '.join(tests[:_NAMED])}{' ...' if len(tests) > _NAMED else ''}"
        for path, tests in selection.silenced.items()
    )
    return lines


def wide_causes(selection: Selection, limit: int) -> list[tuple[str, int]]:
    """The single causes that selected more than `limit` test files, widest first. A cause is a
    changed file, or a coupling's own reason, so ten changed files under one coupling count once.
    A `limit` of 0 names nothing."""
    selected = set(selection.tests)
    tests: dict[str, set[str]] = {}
    for path, picks in selection.reasons.items():
        for test, note in picks.items():
            if test not in selected:
                continue
            coupled = note.startswith(_COUPLED)
            cause = f'the coupling "{note.partition(": ")[2]}"' if coupled else path
            tests.setdefault(cause, set()).add(test)
    found = ((cause, len(files)) for cause, files in tests.items() if limit and len(files) > limit)
    return sorted(found, key=lambda item: (-item[1], item[0]))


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
            lines.append(f"  ({_outside_title(selection)}: not run here)")
        elif path in selection.left:
            lines.append(f"  (left to the full gate, because it {selection.left[path]})")
        else:
            lines.append("  (no test)")
    cut = [f"{test}  <- {selection.cut_reasons.get(test, 'beyond the depth bound')}" for test in selection.indirect]
    if selection.smoke:
        lines.append("smoke:")
        lines.extend(f"  {test}" for test in selection.smoke)
    for title, items in (
        ("unattributed:", selection.unattributed),
        ("beyond depth:", tuple(cut)),
        (f"{_outside_title(selection)}:", selection.out_of_tier),
        ("skipped heavy:", tuple(f"{test}  <- {why}" for test, why in selection.skipped_heavy.items())),
    ):
        lines.append(title)
        lines.extend(f"  {item}" for item in items or ("none",))
    return lines
