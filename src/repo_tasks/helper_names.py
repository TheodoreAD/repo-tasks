"""Which of a test helper's users a change to it can reach, by name; and the names a test file takes
from modules and asks fixtures by. Read by `related.py`, with `ast` alone.

A helper such as `tests/unit/builders.py` is imported by most of its tier, and most changes to it add
one builder. A test is affected only through a name it takes, so the selection follows names: the
top-level definitions that differ from the merge base, everything in the helper that refers to one,
and then the files that say one of those names. **Sound only for a helper under `tests/`**, where a
test has to name what it takes: a production module is reached through objects nobody names. Whenever
a use cannot be read (the module passed around, another helper passing a name on, a top-level
statement that defines nothing) the answer is None, which means every user."""

import ast
from collections.abc import Iterable, Mapping, Sequence
from pathlib import PurePosixPath
from typing import TypedDict

_CONFTEST = "conftest.py"


def absolute_import(node: ast.ImportFrom, package: str) -> str | None:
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


def _parsed(source: str) -> ast.Module | None:
    try:
        return ast.parse(source)
    except (SyntaxError, ValueError):
        return None


def _decorator_call(node: ast.expr, name: str) -> ast.Call | None:
    """The expression as a call of something named `name`, else None."""
    if isinstance(node, ast.Call) and ast.unparse(node.func).rpartition(".")[2] == name:
        return node
    return None


def fixture_names(source: str) -> frozenset[str]:
    """The fixtures a module defines, by the name a test asks for them."""
    tree = _parsed(source)
    functions = (ast.FunctionDef, ast.AsyncFunctionDef)
    nodes = (node for node in (ast.walk(tree) if tree else ()) if isinstance(node, functions))
    return frozenset(name for node in nodes if (name := _declared_fixture(node)))


def _import_bindings(nodes: Iterable[ast.AST], package: str, known: frozenset[str]) -> dict[str, set[str]]:
    """name -> the modules an import statement among `nodes` binds it to. `from a import b` is the
    module `a.b` where there is one, else `a`, which `b` is a name in."""
    found: dict[str, set[str]] = {}
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                bound = alias.asname or alias.name.partition(".")[0]
                found.setdefault(bound, set()).add(alias.name)
        elif isinstance(node, ast.ImportFrom) and (base := absolute_import(node, package)) is not None:
            for alias in node.names:
                full = f"{base}.{alias.name}" if base else alias.name
                found.setdefault(alias.asname or alias.name, set()).add(full if full in known else base)
    return found


def _declared_fixture(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str | None:
    """The name a test asks for this function by, or None when it is no fixture."""
    for decorator in node.decorator_list:
        call = _decorator_call(decorator, "fixture")
        if call is None and ast.unparse(decorator).rpartition(".")[2] != "fixture":
            continue
        renamed = next((kw.value for kw in call.keywords if kw.arg == "name"), None) if call else None
        return str(renamed.value) if isinstance(renamed, ast.Constant) else node.name
    return None


def fixture_modules(source: str, package: str, known: frozenset[str]) -> dict[str, frozenset[str]]:
    """Each fixture of a conftest -> the modules it names: in its body and annotations, and in the
    conftest's own definitions it refers to or takes as fixtures, however far. Not every import of
    the file: one a plugin hook uses would tie every test with a fixture to it."""
    tree = _parsed(source)
    if tree is None:
        return {}
    defined: dict[str, list[ast.stmt]] = {}
    fixtures: dict[str, str] = {}  # the name a test asks for -> the function's
    for node in tree.body:
        for name in _assigned(node) or ():
            defined.setdefault(name, []).append(node)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and (asked := _declared_fixture(node)):
            fixtures[asked] = node.name
    top = (node for node in ast.walk(tree) if isinstance(node, ast.Import | ast.ImportFrom))
    imported = _import_bindings(top, package, known)

    found: dict[str, frozenset[str]] = {}
    for asked, function in fixtures.items():
        referred = _closure(function, defined, fixtures)
        found[asked] = frozenset(module for name in referred for module in imported.get(name, ())) & known
    return found


def _closure(start: str, defined: Mapping[str, list[ast.stmt]], fixtures: Mapping[str, str]) -> set[str]:
    """Every name `start` refers to, through the definitions of its module. An argument is a fixture
    taken, asked by its declared name."""
    seen: set[str] = set()
    todo = [start]
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        for part in (part for node in defined.get(name, ()) for part in ast.walk(node)):
            if isinstance(part, ast.Name):
                todo.append(part.id)
            elif isinstance(part, ast.arg):
                todo.append(fixtures.get(part.arg, part.arg))
    return seen


def _arguments(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    given = node.args
    return [arg.arg for arg in [*given.posonlyargs, *given.args, *given.kwonlyargs]]


def requested(source: str) -> frozenset[str]:
    """`requested_in` a whole module."""
    tree = _parsed(source)
    return requested_in(ast.walk(tree)) if tree else frozenset()


def requested_in(nodes: Iterable[ast.AST]) -> frozenset[str]:
    """Every name a test module's nodes may ask a fixture by: the arguments of its functions, its
    local fixtures' included, and the strings given to `usefixtures`."""
    found: set[str] = set()
    for node in nodes:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            found.update(_arguments(node))
        elif isinstance(node, ast.expr) and (call := _decorator_call(node, "usefixtures")):
            found.update(str(arg.value) for arg in call.args if isinstance(arg, ast.Constant))
    return frozenset(found)


def _assigned(node: ast.stmt) -> list[str] | None:
    """The names a top-level statement defines, or None when it is not one that defines names."""
    match node:
        case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
            return [node.name]
        case ast.Assign(targets=targets) if all(isinstance(target, ast.Name) for target in targets):
            return [target.id for target in targets if isinstance(target, ast.Name)]
        case ast.AnnAssign(target=ast.Name(id=name)):
            return [name]
        case _:
            return None


def _is_type_checking(node: ast.stmt) -> bool:
    return isinstance(node, ast.If) and ast.unparse(node.test).endswith("TYPE_CHECKING") and not node.orelse


def _bindings(source: str) -> dict[str, str] | None:
    """name -> what defines it at the top level; None when a statement there defines no name (an
    `if`, a loop, a call), since what it changes cannot be told by name."""
    tree = _parsed(source)
    if tree is None:
        return None
    found: dict[str, str] = {}
    for position, node in enumerate(tree.body):
        if isinstance(node, ast.Import | ast.ImportFrom):
            module = node.module if isinstance(node, ast.ImportFrom) else None
            for alias in node.names:
                bound = alias.asname or alias.name.partition(".")[0]
                found[bound] = found.get(bound, "") + f"import {module} {alias.name};"
            continue
        docstring = position == 0 and isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
        if docstring or _is_type_checking(node):
            continue
        names = _assigned(node)
        if names is None:
            return None
        for name in names:
            found[name] = found.get(name, "") + ast.dump(node)
    return found


_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
_COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)


def _parameters(given: ast.arguments) -> set[str]:
    every = [*given.posonlyargs, *given.args, *given.kwonlyargs, given.vararg, given.kwarg]
    return {arg.arg for arg in every if arg is not None}


def _bound_in(node: ast.AST) -> set[str]:
    """The names this part of a function's body binds in the function's own scope. A nested function,
    class or comprehension keeps what it binds to itself, all but its own name."""
    match node:
        case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
            return {name}
        case ast.Lambda() | ast.ListComp() | ast.SetComp() | ast.GeneratorExp() | ast.DictComp():
            return set()
        case ast.Name(id=name, ctx=ast.Store() | ast.Del()):
            found = {name}
        case ast.Import() | ast.ImportFrom():
            found = {alias.asname or alias.name.partition(".")[0] for alias in node.names}
        case ast.ExceptHandler(name=str(name)) | ast.MatchAs(name=str(name)) | ast.MatchStar(name=str(name)):
            found = {name}
        case _:
            found = set()
    return found.union(*(_bound_in(child) for child in ast.iter_child_nodes(node)))


def _globals_of(body: Iterable[ast.AST]) -> set[str]:
    return {name for part in body for node in ast.walk(part) if isinstance(node, ast.Global) for name in node.names}


def _function_refers(node: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda, local: frozenset[str]) -> set[str]:
    """`_refers` of a function: its decorators, defaults and annotations are read outside it, its
    body without the names the function binds itself. A fixture and a test are handed their
    parameters by name, so for those a parameter is a use of the fixture it names."""
    body: list[ast.AST] = [node.body] if isinstance(node, ast.Lambda) else list(node.body)
    parameters = _parameters(node.args)
    inside = local | parameters.union(*(_bound_in(part) for part in body))
    inside -= _globals_of(body)
    outer = [part for part in ast.iter_child_nodes(node) if part not in body]
    found = set[str]().union(*(_refers(part, local) for part in outer))
    found |= set[str]().union(*(_refers(part, inside) for part in body))
    if not isinstance(node, ast.Lambda) and (node.name.startswith("test_") or _declared_fixture(node)):
        found |= parameters
    return found


def _refers(node: ast.AST, local: frozenset[str] = frozenset()) -> set[str]:
    """The names `node` says that may be its module's own: every name but those a function or a
    comprehension around the mention binds. A class body hides nothing, since its methods do not see
    its names."""
    if isinstance(node, ast.Name):
        return set() if node.id in local else {node.id}
    if isinstance(node, _FUNCTIONS):
        return _function_refers(node, local)
    if isinstance(node, _COMPREHENSIONS):
        targets = (part for generator in node.generators for part in ast.walk(generator.target))
        local = local | {part.id for part in targets if isinstance(part, ast.Name)}
    return set[str]().union(*(_refers(child, local) for child in ast.iter_child_nodes(node)))


def changed_names(before: str, after: str) -> frozenset[str] | None:
    """The top-level names that differ between two versions of a module, and every name defined in
    it that refers to one of those (`_refers`: a local of the same name is not a use); None when that
    cannot be told."""
    old, new = _bindings(before), _bindings(after)
    tree = _parsed(after)
    if old is None or new is None or tree is None:
        return None
    changed = {name for name in old.keys() | new.keys() if old.get(name) != new.get(name)}
    refers: dict[str, set[str]] = {}
    for node in tree.body:
        for name in _assigned(node) or ():
            refers.setdefault(name, set()).update(_refers(node))
    while more := {name for name, said in refers.items() if name not in changed and said & changed}:
        changed |= more
    return frozenset(changed)


class Uses(TypedDict):
    """What one file imports and how it uses what it binds: enough to tell the names it takes from
    any module without parsing it again, so `related.py` keeps one per test file in its cache."""

    plain: list[list[str | None]]  # [name, as] of each `import name`
    froms: list[tuple[str, list[list[str | None]]]]  # (module, [name, as]) of each `from`
    attrs: dict[str, list[str]]  # bound name -> the attributes read from it
    whole: list[str]  # bound names used as a value of their own


_Named = list[list[str | None]]  # [name, as] pairs


def _import_statements(nodes: Iterable[ast.AST], package: str) -> tuple[_Named, list[tuple[str, _Named]]]:
    plain: _Named = []
    froms: list[tuple[str, _Named]] = []
    for node in nodes:
        if isinstance(node, ast.Import):
            plain.extend([alias.name, alias.asname] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and (base := absolute_import(node, package)) is not None:
            froms.append((base, [[alias.name, alias.asname] for alias in node.names]))
    return plain, froms


def uses(nodes: Sequence[ast.AST], package: str) -> Uses:
    """The `Uses` of a module's nodes (`ast.walk` of its tree)."""
    plain, froms = _import_statements(nodes, package)
    pairs = [*plain, *(pair for _, names in froms for pair in names)]
    bound = {as_ or name for name, as_ in pairs}
    attrs: dict[str, set[str]] = {}
    read: set[int] = set()  # the bound name, where an attribute is taken from it
    for node in nodes:
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in bound:
            attrs.setdefault(node.value.id, set()).add(node.attr)
            read.add(id(node.value))
    whole = {node.id for node in nodes if isinstance(node, ast.Name) and node.id in bound and id(node) not in read}
    return Uses(
        plain=plain,
        froms=froms,
        attrs={name: sorted(found) for name, found in sorted(attrs.items())},
        whole=sorted(whole),
    )


def taken_from(used: Uses, modules: frozenset[str]) -> frozenset[str] | None:
    """The names a file takes from the module known by any of `modules`, by `from module import x`
    or `alias.x`; None when it may take any of them: a star, `import a.b.c`, or the module used as
    a value."""
    taken: set[str] = set()
    aliases: set[str] = set()
    for name, as_ in used["plain"]:
        if name in modules:
            if name is None or ("." in name and as_ is None):
                return None
            aliases.add(as_ or name)
    for base, names in used["froms"]:
        if base in modules:
            if any(name == "*" for name, _ in names):
                return None
            taken.update(name for name, _ in names if name)
        else:
            aliases.update(
                as_ or name for name, as_ in names if name and (f"{base}.{name}" if base else name) in modules
            )
    if aliases & set(used["whole"]):
        return None
    taken.update(attr for alias in aliases for attr in used["attrs"].get(alias, ()))
    return frozenset(taken)


def names_taken(source: str, modules: frozenset[str], package: str = "") -> frozenset[str] | None:
    """`taken_from` a module's source; None also where it does not parse."""
    tree = _parsed(source)
    return taken_from(uses(list(ast.walk(tree)), package), modules) if tree else None


def _fixtures_reaching(conftest: str, changed: frozenset[str]) -> frozenset[str] | None:
    """The fixtures of a conftest that use a changed name, themselves or through another of its
    functions; None when the conftest uses one outside a function (every test under it)."""
    tree = _parsed(conftest)
    if tree is None:
        return None

    def says(node: ast.AST) -> set[str]:
        found: set[str] = set()
        for part in ast.walk(node):
            if isinstance(part, ast.Name):
                found.add(part.id)
            elif isinstance(part, ast.Attribute):
                found.add(part.attr)
        return found

    functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)}
    for node in tree.body:
        if isinstance(node, ast.Import | ast.ImportFrom) or node in functions.values() or _is_type_checking(node):
            continue
        if says(node) & changed:
            return None
    hit: set[str] = set()
    while more := {
        name
        for name, node in functions.items()
        if name not in hit and (says(node) & (changed | hit) or set(_arguments(node)) & hit)
    }:
        hit |= more
    return frozenset(hit)


def users(
    modules: frozenset[str],
    before: str,
    after: str,
    importers: Mapping[str, tuple[str, str]],
    tests: Mapping[str, str],
    asks: Mapping[str, frozenset[str]],
    used: Mapping[str, Uses],
) -> frozenset[str] | None:
    """The tests a change from `before` to `after` in a helper can reach: of `importers` (path ->
    its source and package), the ones taking a changed name, and under an importing conftest the
    tests asking for a fixture that uses one (`asks`: each test's `requested`; `used`: the `uses` of
    the files already read). None: it cannot be told, so every user."""
    changed = changed_names(before, after)
    if changed is None:
        return None
    found: set[str] = set()
    for path, (source, package) in importers.items():
        taken = taken_from(used[path], modules) if path in used else names_taken(source, modules, package)
        if PurePosixPath(path).name == _CONFTEST:
            fixtures = None if taken is None else _fixtures_reaching(source, changed)
            if fixtures is None:
                return None
            found.update(_under(path, tests, asks, fixtures))
        elif taken is None or taken & changed:
            if path not in tests:
                return None  # another helper passes it on, under names of its own
            found.add(path)
    return frozenset(found)


def _under(
    conftest: str, tests: Iterable[str], asks: Mapping[str, frozenset[str]], fixtures: Iterable[str]
) -> list[str]:
    """The tests at or below a conftest's directory that ask for one of these fixtures."""
    parent = PurePosixPath(conftest).parent.as_posix()
    below = "" if parent == "." else f"{parent}/"
    wanted = frozenset(fixtures)
    return [test for test in tests if test.startswith(below) and wanted & asks.get(test, frozenset())]
