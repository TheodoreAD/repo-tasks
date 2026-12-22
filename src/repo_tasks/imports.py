"""The repo's own import graph, measured: `inv imports.report`.

A test selection grows with the graph it reads, so what makes a run slow is visible there before it
is visible in the minutes: a module everything imports, a cycle, a file that keeps getting longer.
The report prints them, and `--write` puts it in a marked block of a doc, so growth shows in git.
The **rules** about who may import whom are not here: they are import-linter contracts, which
`quality.imports-check` runs. `contributing/imports.md` says why it is split that way.

Read with `ast`, nothing is imported or run unless `--timing` asks, and without it the output is the
same for the same tree. An edge is
an import that runs, at import time or inside a function; one under `if TYPE_CHECKING:` costs nothing
and couples nothing, so it is left out here (test selection follows it, `related.py`). `from a import
b`, where `a.b` is a module, is an edge to `a.b` alone: the parent `__init__` it also runs would turn
every package into a hub and a cycle."""

import ast
import re
import statistics
import subprocess
import sys
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from invoke import Context, Exit, task

from .helper_names import absolute_import
from .projects import heavy_tests, selection_rules
from .related import Selector, module_names, python_files, resolve_heavy

_START = "<!-- imports-report:start -->"
_END = "<!-- imports-report:end -->"
# Rows per table: enough to show what stands out, short enough that a diff is read.
_TOP = 12
_MEMBERS_SHOWN = 8
# A change selecting this many test files or more runs most of a large suite; this few is tight.
_WIDE_SELECTION = 250
_TIGHT_SELECTION = 20


@dataclass(frozen=True)
class Graph:
    """Who imports whom among the repo's own Python files, by posix path."""

    imports: Mapping[str, frozenset[str]]
    importers: Mapping[str, frozenset[str]]
    lazy: int = 0  # edges made only inside a function
    typed: int = 0  # edges made only under `if TYPE_CHECKING:`, not among `imports`

    def closure(self, start: str) -> frozenset[str]:
        """Every file `start` pulls in, directly or not."""
        seen: set[str] = set()
        stack = [start]
        while stack:
            for target in self.imports.get(stack.pop(), ()):
                if target not in seen:
                    seen.add(target)
                    stack.append(target)
        return frozenset(seen - {start})


def _import_statements(tree: ast.AST) -> Iterable[tuple[ast.Import | ast.ImportFrom, str]]:
    """Every import statement with when it runs: `top` at import time, `lazy` inside a function,
    `type` never, under `if TYPE_CHECKING:`."""
    queue: list[tuple[ast.AST, str]] = [(tree, "top")]
    while queue:
        node, kind = queue.pop()
        if isinstance(node, ast.Import | ast.ImportFrom):
            yield node, kind
        elif isinstance(node, ast.If) and ast.unparse(node.test).endswith("TYPE_CHECKING"):
            queue.extend((child, "type") for child in node.body)
            queue.extend((child, kind) for child in node.orelse)
        else:
            inner = "lazy" if kind == "top" and isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) else kind
            queue.extend((child, inner) for child in ast.iter_child_nodes(node))


def _edges(path: Path, package: str, index: Mapping[str, set[str]]) -> dict[str, set[str]]:
    """kind -> the files `path` imports that way. A file that does not parse imports nothing."""
    found: dict[str, set[str]] = {"top": set(), "lazy": set(), "type": set()}
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError, ValueError, OSError):
        return found
    for node, kind in _import_statements(tree):
        found[kind].update(_targets(node, package, index))
    return found


def _targets(node: ast.Import | ast.ImportFrom, package: str, index: Mapping[str, set[str]]) -> Iterable[str]:
    if isinstance(node, ast.Import):
        for alias in node.names:
            yield from index.get(alias.name, ())
        return
    base = absolute_import(node, package)
    if base is None:
        return
    for alias in node.names:
        deeper = f"{base}.{alias.name}" if base else alias.name
        # `from a import b`: the module `a.b` where there is one, else a name inside `a`.
        yield from index.get(deeper) or index.get(base, ())


def build_graph(root: Path) -> Graph:
    """The graph of the tree under `root`. A file that does not parse imports nothing."""
    files = python_files(root)
    index: dict[str, set[str]] = {}
    packages: dict[str, str] = {}
    for path in files:
        names, packages[path] = module_names(path)
        for name in names:
            index.setdefault(name, set()).add(path)
    imports: dict[str, frozenset[str]] = {}
    importers: dict[str, set[str]] = {path: set() for path in files}
    lazy = typed = 0
    for path in files:
        edges = _edges(root / path, packages[path], index)
        running = (edges["top"] | edges["lazy"]) - {path}
        lazy += len(running - edges["top"])
        typed += len(edges["type"] - running - {path})
        imports[path] = frozenset(running)
        for target in running:
            importers[target].add(path)
    return Graph(imports, {path: frozenset(found) for path, found in importers.items()}, lazy, typed)


def cycles(graph: Graph, files: Iterable[str]) -> list[list[str]]:
    """The groups among `files` that import each other, largest first: strongly connected components
    of more than one file (Tarjan, iterative, so a long chain cannot exhaust the stack)."""
    wanted = set(files)
    edges = {path: sorted(graph.imports.get(path, frozenset()) & wanted) for path in wanted}
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    found: list[list[str]] = []
    for start in sorted(wanted):
        if start in index:
            continue
        work: list[tuple[str, list[str]]] = [(start, list(edges[start]))]
        index[start] = low[start] = len(index)
        stack.append(start)
        on_stack.add(start)
        while work:
            node, todo = work[-1]
            if todo:
                following = todo.pop()
                if following not in index:
                    index[following] = low[following] = len(index)
                    stack.append(following)
                    on_stack.add(following)
                    work.append((following, list(edges[following])))
                elif following in on_stack:
                    low[node] = min(low[node], index[following])
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
            if low[node] == index[node]:
                cut = stack.index(node)
                component = stack[cut:]
                del stack[cut:]
                on_stack.difference_update(component)
                if len(component) > 1:
                    found.append(sorted(component))
    return sorted(found, key=lambda group: (-len(group), group))


def _longest(tree: ast.AST, *kinds: type[ast.stmt]) -> str:
    found = [
        ((node.end_lineno or node.lineno) - node.lineno + 1, str(getattr(node, "name", "")))
        for node in ast.walk(tree)
        if isinstance(node, kinds)
    ]
    if not found:
        return "-"
    lines, name = max(found)
    return f"`{name}` {lines}"


def _sizes(root: Path, files: Iterable[str]) -> list[tuple[str, int, str, str]]:
    """(path, lines, its longest class, its longest function), longest file first."""
    sizes: list[tuple[str, int, str, str]] = []
    for path in files:
        try:
            text = (root / path).read_text(encoding="utf-8")
            tree = ast.parse(text)
        except (SyntaxError, UnicodeDecodeError, ValueError, OSError):
            continue
        functions = _longest(tree, ast.FunctionDef, ast.AsyncFunctionDef)
        sizes.append((path, len(text.splitlines()), _longest(tree, ast.ClassDef), functions))
    return sorted(sizes, key=lambda size: (-size[1], size[0]))


def _table(title: str, header: Sequence[str], rows: Iterable[Sequence[object]]) -> list[str]:
    body = [f"| {' | '.join(str(cell) for cell in row)} |" for row in rows]
    if not body:
        return ["", f"### {title}", "", "None."]
    return ["", f"### {title}", "", f"| {' | '.join(header)} |", f"|{' --- |' * len(header)}", *body]


def _is_test(path: str) -> bool:
    return bool(re.search(r"(^|/)(test_[^/]*|[^/]*_test|conftest)\.py$", path)) or path.startswith("tests/")


def _top(files: Iterable[str], count: Callable[[str], int]) -> list[str]:
    """The files with the highest counts, those with none left out."""
    return [path for path in sorted(files, key=lambda path: (-count(path), path))[:_TOP] if count(path)]


def _packages(group: Iterable[str]) -> str:
    """The folders a cycle's members are in: one is a tangle inside a package, more couples them."""
    return ", ".join(f"`{folder}`" for folder in sorted({PurePosixPath(path).parent.as_posix() for path in group}))


def load_seconds(root: Path, path: str) -> float | None:
    """How long a fresh interpreter takes to import the module at `path`, or None where it fails.
    It runs the module's import-time code, which is why only `--timing` asks."""
    code = f"import sys; sys.path[:0] = ['src', '.']; import {module_names(path)[0][0]}"
    started = time.perf_counter()
    done = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, check=False)
    return time.perf_counter() - started if done.returncode == 0 else None


def _timing(root: Path, modules: Iterable[str]) -> list[str]:
    rows = [(f"`{path}`", load_seconds(root, path)) for path in modules]
    return _table(
        "Load time (one fresh interpreter each)",
        ("Module", "Seconds"),
        [(name, "failed" if took is None else f"{took:.2f}") for name, took in rows],
    )


def report_lines(root: Path, timing: bool = False) -> list[str]:
    """The report as markdown lines. The selection column is what `test.related` picks for a change
    to that file alone, in the repo's declared scope and with its heavy list and couplings."""
    graph = build_graph(root)
    modules = [path for path in graph.imports if not _is_test(path)]
    # Where there is a src/, it is the project; a root tasks/ package is its tooling.
    product = [path for path in modules if path.startswith("src/")] or modules
    rules = selection_rules(root)
    scope = rules.scope or "safe"
    heavy = resolve_heavy(root, heavy_tests(root), rules.tiers)[0]
    selector = Selector(root, heavy=heavy, scope=scope, rules=rules)
    tests = selector.tier
    reached = {test: graph.closure(test) for test in tests}
    reaching = {path: sum(path in found for found in reached.values()) for path in modules}
    picks = {path: selector.select([path]) for path in product}
    selected = {path: len(pick.tests) for path, pick in picks.items()}
    pulled = {path: len(graph.closure(path)) for path in product}

    def fan_in(path: str) -> int:
        return len(graph.importers.get(path, ()))

    def fan_out(path: str) -> int:
        return len(graph.imports.get(path, ()))

    edges = sum(len(found) for found in graph.imports.values())
    out = [
        f"{len(modules)} modules, {len(tests)} test files, {edges} import edges that run "
        f"({graph.lazy} only inside a function), {graph.typed} more only for type checkers."
    ]
    out += _table(
        "Most imported",
        ("Module", "Imported by", "Imports"),
        [(f"`{p}`", fan_in(p), fan_out(p)) for p in _top(product, fan_in)],
    )
    out += _table(
        "Imports the most",
        ("Module", "Imports", "Imports transitively", "Imported by"),
        [(f"`{p}`", fan_out(p), pulled[p], fan_in(p)) for p in _top(product, fan_out)],
    )
    out += _table(
        "Import cycles",
        ("Files", "Packages", "Members"),
        [
            (
                len(group),
                _packages(group),
                ", ".join(f"`{p}`" for p in group[:_MEMBERS_SHOWN]) + ", ..." * (len(group) > _MEMBERS_SHOWN),
            )
            for group in cycles(graph, modules)
        ],
    )
    out += _table(
        "Modules most tests reach",
        ("Module", "Test files"),
        [(f"`{p}`", reaching[p]) for p in _top(modules, reaching.__getitem__)],
    )
    out += _table(
        f"Test files selected by a change to one module (scope {scope})",
        ("Module", "Selected", "Heavy skipped", "Test files reaching it"),
        [
            (f"`{p}`", selected[p], len(picks[p].skipped_heavy), reaching[p])
            for p in sorted(product, key=lambda p: (-selected[p], p))[: _TOP * 2]
            if selected[p]
        ],
    )
    if selected:
        wide = sum(count >= _WIDE_SELECTION for count in selected.values())
        tight = sum(count <= _TIGHT_SELECTION for count in selected.values())
        out += [
            "",
            f"Median {statistics.median(selected.values()):g}, max {max(selected.values())}; {wide} modules "
            f"select {_WIDE_SELECTION} test files or more, {tight} select {_TIGHT_SELECTION} or fewer.",
        ]
    out += _table(
        "Largest modules (lines)",
        ("Module", "Lines", "Largest class", "Largest function"),
        [(f"`{path}`", lines, kind, function) for path, lines, kind, function in _sizes(root, product)[:_TOP]],
    )
    if timing:
        # What pulls in the most costs the most to load.
        out += _timing(root, _top(product, pulled.__getitem__))
    return out


def _collapsed(text: str) -> list[str]:
    """Lines without the layout a markdown formatter owns (cell padding, delimiter width), so a
    written and then formatted block compares equal to a fresh one."""
    return [re.sub(r"-{3,}", "---", "".join(line.split())) for line in text.splitlines() if line.strip()]


def _write_block(doc: Path, lines: Sequence[str]) -> None:
    text = doc.read_text(encoding="utf-8") if doc.is_file() else ""
    head, start, rest = text.partition(_START)
    _, end, tail = rest.partition(_END)
    if not (start and end):
        raise Exit(f"[imports.report] {doc.as_posix()} needs the lines {_START} and {_END}, in that order", code=1)
    written = f"{head}{_START}\n\n" + "\n".join(lines) + f"\n\n{_END}{tail}"
    if _collapsed(written) == _collapsed(text):
        print(f"[imports.report] {doc.as_posix()} is already up to date")
        return
    _ = doc.write_text(written, encoding="utf-8", newline="\n")
    print(f"[imports.report] rewrote the block in {doc.as_posix()}")


@task(
    help={
        "write": "A markdown file whose imports-report block to rewrite, instead of printing",
        "timing": "Also time a fresh import of the modules that pull in the most (runs their import code)",
    }
)
def report(c: Context, write: str | None = None, timing: bool = False):
    """Report the import graph: fan-in and fan-out, cycles, the modules most tests reach, how many
    tests a change to each module selects, and the largest modules.

    For seeing what makes selected test runs grow. It reads the tree with `ast`, runs nothing (but
    what `--timing` imports) and
    judges nothing: the rules are import-linter contracts (`quality.imports-check`). `--write` needs
    the doc to hold an `<!-- imports-report:start -->` and an `<!-- imports-report:end -->` line, and
    leaves the file alone when nothing but the formatter's layout would change."""
    try:
        lines = report_lines(Path.cwd(), timing)
    except ValueError as error:
        raise Exit(f"[imports.report] {error}", code=1) from error
    if write is None:
        print("\n".join(lines))
        return
    _write_block(Path(write), lines)
