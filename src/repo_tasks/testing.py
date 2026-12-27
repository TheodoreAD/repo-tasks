"""Test-running tasks, one per tier. Nested as `test` on the CLI (`inv test.unit`), while the
module keeps the longer name — `test.py` inside an installed package would sit next to CPython's
own stdlib `test` package, and the collection name is set explicitly anyway.

Only `unit` belongs in `quality.check`'s gate: it is the tier with no prerequisites beyond the dev
dependency group, and `contributing/test-tiers.md`'s rule is that the default gate must stay
runnable anywhere. Everything else here needs a Docker daemon, except `related`, which is the unit
tier narrowed to what a change can affect (`related.py` is the selector, `contributing/related-tests.md`
the reasoning) and is not in `check` either: it is the inner-loop shortcut, and `check` stays the net.

`unit` deliberately runs a bare `pytest` and names no path. `pytest.ini`'s `testpaths` points at
tests/unit, and pytest's own behaviour when that directory is absent is to warn
("No files were found in testpaths ... Searching recursively from the current directory instead")
and search from the working directory — which is exactly the fallback a simple project with a flat
`tests/` needs, from the tool rather than hand-rolled. Naming the path explicitly would break that:
an explicit path that does not exist is a hard exit-4 usage error, not a warning.
"""

import ast
import contextlib
import os
import re
import shutil
import subprocess
from collections.abc import Generator, Sequence
from dataclasses import dataclass
from pathlib import Path

from invoke import Context, Exit, task

from .ci import SHARED_REF
from .configs import require_tool
from .ledger import Grant, ask_again, default_ledger, held_workers, hold, hold_for_the_run, lower_priority
from .ledger import enabled as ledger_enabled
from .nextsteps import next_steps
from .projects import heavy_tests, locked_dev_packages, selection_rules, trunk_branch
from .related import (
    SCOPES,
    Rules,
    Selection,
    explain_lines,
    find_misses,
    heavy_problems,
    outside_selection,
    resolve_heavy,
    rules_problems,
    scope_lines,
    select,
    select_everything,
    summary_line,
    wide_causes,
)
from .requirements import DOCKER, requires

_INTEGRATION_DIR = Path("tests/integration")

_NO_INTEGRATION = f"no {_INTEGRATION_DIR.as_posix()} directory — nothing to do"

_WORKFLOWS_DIR = Path(".github/workflows")

# This repository, which holds the workflows every other one calls, and how they call them.
_SHARED_REPO = "TheodoreAD/repo-tasks"
# Named, because act without a config of its own stops and asks which image to use.
_ACT_IMAGE = "ubuntu-latest=catthehacker/ubuntu:act-latest"
_SELF_REFERENCE = re.compile(r"(uses:\s*)\$/(\S+)")

_NO_WORKFLOWS = f"no {_WORKFLOWS_DIR} directory — nothing to do"

# pytest's "no tests were collected" exit code. Treated as success everywhere here, so a repo with
# no python tests at all (a quality-gates-only repo bootstrapped via configs.ensure-deps, say)
# still passes `check` — the same safe-to-run-unconditionally contract shell_check has.
_NO_TESTS_COLLECTED = 5

_SRC_DIR = Path("src")

_UNIT_DIR = Path("tests/unit")

_NO_LAYOUT = f"no {_SRC_DIR.as_posix()} or {_UNIT_DIR.as_posix()} directory — nothing to do"

# Characters of test paths on one pytest command line. cmd.exe, which invoke runs on Windows, stops
# at 8191 for the whole command; this leaves room for the flags and the word pytest.
_BATCH_LIMIT = 6000

# Refs tried, in this order, as the branch a change is measured against, after whatever origin/HEAD
# names. `main` is not assumed: a repo on `master`, or one whose trunk is only on the remote, works.
_BASE_CANDIDATES = ("main", "master", "origin/main", "origin/master")

# A line of pytest's short test summary (`-rfE`): the status word, then the node id, whose path runs
# up to `::` or the space before ` - reason`.
_SUMMARY_LINE = re.compile(r"^(?:FAILED|ERROR) ([^\s:]+)", re.MULTILINE)


def _has_code(module: Path) -> bool:
    """Whether a module contains anything a test could exercise — any statement beyond its own
    docstring.

    The case this exists for is a package's `__init__.py`. A generated project's is often exactly
    one line, `\"\"\"<description>\"\"\"`, and demanding a `test_init.py` for it buys a placeholder
    assertion in every repo rather than coverage of anything. Stated generally because it is
    generally true: a module with no code has nothing to test. One with re-exports does — an
    `__all__` or an import someone depends on is a contract, and `repo_tasks/__init__.py`'s own
    collection wiring is exactly that, so this package keeps needing its `test_init.py`.

    A file that does not parse counts as having code: reporting it as "nothing to test" would hide
    it, and it is not this check's job to be the one that finds a syntax error."""
    try:
        tree = ast.parse(module.read_text(encoding="utf-8"))
    except SyntaxError:
        return True
    body = tree.body[1:] if ast.get_docstring(tree) else tree.body
    return bool(body)


def _expected_test_name(stem: str) -> str:
    """The unit-test file a module is expected to have. `__init__.py` maps to `test_init.py`, which
    is what this package and every consumer already call it — `test___init__.py` reads badly and
    nobody writes it."""
    return "test_init.py" if stem == "__init__" else f"test_{stem}.py"


def _pytest(c: Context, args: str = "", *, stream: bool = False) -> None:
    """Run pytest, treating "no tests collected" as a pass.

    That tolerance is correctness rather than presentation, so it lives here and holds in both
    output modes — `warn=True` says this call site owns the exit code, and it does.

    `stream` forces the output to be shown even under `REPO_TASKS_RUN_REPORT`: `coverage` sets it
    because its output *is* the report, and the integration tiers because they run for minutes with
    a human usually watching. See `runner.py` for why an explicit `hide` is what says so."""
    # `unit` runs inside quality.check, so a dev group behind the repo-tasks-quality manifest
    # reaches this the same way it reaches the tools in quality.py — same preflight, same fix.
    require_tool("pytest")
    command = f"pytest {args}".strip()
    # `hide=False` is not redundant: it is the marker that keeps this command streaming in report
    # mode. Dropping it folds a coverage report away. Absent, the runner decides.
    result = c.run(command, echo=True, warn=True, hide=False) if stream else c.run(command, echo=True, warn=True)
    if not result.ok and result.exited != _NO_TESTS_COLLECTED:
        raise Exit(code=result.exited)


def _integration(c: Context, args: str, label: str) -> None:
    """Run part of the integration tier, or no-op cleanly when the repo has no such tier. The
    existence check is not decoration: unlike `unit`, these targets name a path, and pytest exits
    4 (usage error) on a path that isn't there."""
    if not _INTEGRATION_DIR.exists():
        print(f"[test.{label}] {_NO_INTEGRATION}")
        return
    # `as_posix()` wherever a path is spelled into a command or a message: on Windows `str(Path)` is
    # `tests\integration`, which no doc, test or copy-pasted command in this family ever writes.
    _pytest(c, f"{_INTEGRATION_DIR.as_posix()} {args}".strip(), stream=True)


def _xdist_args() -> str:
    """The flags that run the unit tier in parallel, or nothing where the project does not develop
    with `pytest-xdist`. One decision, read by `unit` and `related` alike: a selection that ran
    serially where the full tier ran in parallel would be slower exactly when it should be fast."""
    return "-n auto --dist worksteal" if "pytest-xdist" in locked_dev_packages() else ""


# The worker count in an xdist argument string, which is what a ledger grant replaces.
_WORKERS_FLAG = re.compile(r"-n (auto|\d+)")


def _wished_workers(args: str) -> int | None:
    """How many workers these pytest arguments would start: the number after `-n`, None for `auto`
    (the ledger then offers its per-run cap), and 1 where there is no `-n` and the run is serial."""
    found = _WORKERS_FLAG.search(args)
    if found is None:
        return 1
    return None if found.group(1) == "auto" else int(found.group(1))


def _clamped(args: str, grant: Grant | None) -> str:
    """The arguments with `-n` set to what the ledger granted, never more than they asked for. One
    worker is `-n 0`, which runs in the controller and skips starting a process to hold one test.
    Unchanged without a grant: no ledger, a nested run, or a ledger that could not be used."""
    if grant is None or _WORKERS_FLAG.search(args) is None:
        return args

    def pick(found: re.Match[str]) -> str:
        asked = None if found.group(1) == "auto" else int(found.group(1))
        workers = grant.workers if asked is None else min(asked, grant.workers)
        return f"-n {workers if workers > 1 else 0}"

    return _WORKERS_FLAG.sub(pick, args, count=1)


@contextlib.contextmanager
def _ledger_slot(label: str, args: str) -> Generator[Grant | None]:
    """Hold a slot in the machine-wide capacity ledger for a test run, when this machine has opted in
    (`REPO_TASKS_LEDGER`; see `ledger.py`). Yields the grant, or None, which `_clamped` leaves alone.
    Says so only when it grants fewer workers than the run wanted, since that is the one thing the
    person watching it would otherwise take for a slow machine."""
    if not ledger_enabled():
        yield None
        return
    wished, shared = _wished_workers(args), default_ledger()
    if held := held_workers():
        # A gate above this run holds the slot: start no more than it was granted.
        yield Grant(shared.directory, ask_again(wished, ledger=shared) or held)
        return
    with hold(label, ledger=shared, want=wished) as grant:
        wanted = wished or shared.worker_cap()
        if grant is not None and grant.workers < wanted:
            print(f"[ledger] {label}: {grant.workers} of the {wanted} workers it wanted, the rest are in use")
        if grant is not None:
            lower_priority()
        yield grant


def _asked_again(grant: Grant | None) -> Grant | None:
    """The grant for the next command of a run that holds a slot: with the workers that have freed
    since it was taken, or without those a run first in line lacks."""
    if grant is None:
        return None
    shared = default_ledger()
    workers = ask_again(_wished_workers(_xdist_args()), ledger=shared)
    return Grant(grant.path, workers) if workers else grant


def reserve_for_gate(label: str) -> None:
    """Take the slot a whole gate runs under, sized for its test step, and keep it to the end."""
    if ledger_enabled():
        hold_for_the_run(label, _wished_workers(_xdist_args()))


@task
def unit(c: Context):
    """Run the unit tier — no Docker, no network, nothing outside tmp_path. The one test task in
    `quality.check`/`precommit`. Falls back to searching from the working directory (with pytest's
    own warning) in a repo whose tests aren't split into tests/unit.

    Runs in parallel only where the project develops with `pytest-xdist`, which is how a repo asks
    for it (opt-in, decided 2026-11-29). This tier alone: the others share a cluster, a registry or
    a daemon. `worksteal` because `loadfile` puts one large file on one worker. For a single test,
    or serial output, run `pytest` directly."""
    args = _xdist_args()
    with _ledger_slot("test.unit", args) as grant:
        _pytest(c, _clamped(args, grant))


def _git(c: Context, args: str) -> str | None:
    """Stdout of a read-only git query, stripped, or None when git said no. `core.quotepath=off`
    keeps a non-ASCII file name from arriving as an escaped, quoted string no path matches."""
    result = c.run(f"git -c core.quotepath=off {args}", hide=True, warn=True)
    return result.stdout.strip() if result.ok else None


def _detect_base(c: Context) -> str | None:
    """The branch a change is measured against: where `origin/HEAD` points, else the repo's declared
    trunk (`repo-tasks.toml`'s `[branches] trunk`, `main` when it declares none) local then remote,
    else the first of `_BASE_CANDIDATES` that exists, else this branch's upstream. None when the checkout has none of
    them, which `related` answers with the whole tier rather than a guess."""
    origin_head = _git(c, "symbolic-ref --quiet --short refs/remotes/origin/HEAD")
    trunk = trunk_branch()
    # The declared trunk goes right after origin/HEAD, local then remote, so a repo that names its
    # trunk gets exactly that branch whatever else is called `main` or `master` beside it. Without a
    # declaration `trunk_branch` answers `main`, which leads the list anyway: nothing changes.
    candidates = [origin_head] if origin_head else []
    candidates += [trunk, f"origin/{trunk}", *_BASE_CANDIDATES]
    for ref in dict.fromkeys(candidates):
        if _git(c, f"rev-parse --verify --quiet {ref}"):
            return ref
    return _git(c, 'rev-parse --abbrev-ref --symbolic-full-name "@{upstream}"')


@dataclass(frozen=True)
class Changes:
    """What `read_changes` found, public for a repo's own command built on top of it, with
    `text_before`. The changed files, or the reason they could not be read — which is an answer to act on, not
    an error: nothing known about what changed means every test."""

    files: tuple[str, ...] = ()
    unreadable: str | None = None
    # The commit the change is measured from, where a file is read as it was.
    since: str | None = None


def _lines(output: str | None) -> list[str] | None:
    return None if output is None else [line for line in output.splitlines() if line]


def read_changes(c: Context, base: str | None = None, staged: bool = False) -> Changes:
    """What changed, read through git: with `staged`, the index against HEAD, which is what a commit
    is about to contain. Otherwise the branch against its merge base with `base` (detected when not
    given), plus the working tree and the files git has never tracked, so a file written a moment ago
    counts before it is added.

    `--no-renames`, so a rename arrives as the old path, which is gone and makes the selector fall
    back, and the new one. Detected renames would hide the old path, and with it the one fact that
    says what could no longer be imported."""
    if _git(c, "rev-parse --is-inside-work-tree") != "true":
        return Changes(unreadable="not a git checkout, so nothing says what changed")
    if staged:
        names = _lines(_git(c, "diff --cached --name-only --no-renames"))
        if names is None:
            return Changes(unreadable="git could not list the staged files")
        return Changes(tuple(names), since="HEAD")
    ref = base or _detect_base(c)
    if ref is None:
        return Changes(unreadable="no base branch found (origin/HEAD, main, master, an upstream)")
    merge_base = _git(c, f"merge-base HEAD {ref}")
    if not merge_base:
        return Changes(unreadable=f"no merge base with {ref}")
    tracked = _lines(_git(c, f"diff --name-only --no-renames {merge_base}"))
    untracked = _lines(_git(c, "ls-files --others --exclude-standard"))
    if tracked is None or untracked is None:
        return Changes(unreadable=f"git could not list what changed since {ref}")
    return Changes(tuple(sorted({*tracked, *untracked})), since=merge_base)


def text_before(changes: Changes, path: str) -> str | None:
    """A file's text where `changes` is measured from, or None where it did not exist there or
    nothing could be read. `path` is relative to the working directory, as `changes.files` are.
    Through `subprocess`, which decodes the whole file at once."""
    if changes.since is None:
        return None
    shown = subprocess.run(
        ["git", "show", f"{changes.since}:./{path}"], capture_output=True, encoding="utf-8", check=False
    )
    return shown.stdout if shown.returncode == 0 else None


def _before(changes: Changes, scope: str) -> dict[str, str]:
    """Each changed test helper as it was, which a narrowed scope reads to follow names."""
    if scope == "safe":
        return {}
    found: dict[str, str] = {}
    for path in changes.files:
        name = path.rpartition("/")[2]
        if not path.startswith("tests/") or not name.endswith(".py") or name.startswith(("test_", "conftest")):
            continue
        if (text := text_before(changes, path)) is not None:
            found[path] = text
    return found


def _quote(path: str) -> str:
    return f'"{path}"' if " " in path else path


def _batched_args(tests: Sequence[str], flags: str = "") -> list[str]:
    """The pytest arguments for these test files, one string per command: the xdist rule, any
    `flags`, then the files. A long list is split across commands rather than handed to a shell that
    would truncate it."""
    lead = " ".join(part for part in (_xdist_args(), flags) if part)
    batches: list[list[str]] = []
    size = 0
    for test in tests:
        quoted = _quote(test)
        if not batches or size + len(quoted) + 1 > _BATCH_LIMIT:
            batches.append([])
            size = 0
        batches[-1].append(quoted)
        size += len(quoted) + 1
    return [" ".join(part for part in (lead, *batch) if part) for batch in batches]


def _tier_args(tests: Sequence[str], tiers: tuple[str, ...], flags: str = "") -> list[str]:
    """`_batched_args`, with each declared tier in its own command: a tier may guard what its tests
    open, which it can only do in a process of its own."""
    if not tiers:
        return _batched_args(tests, flags)
    return [
        args
        for tier in tiers
        if (mine := [test for test in tests if test.startswith(f"{tier}/")])
        for args in _batched_args(mine, flags)
    ]


def _related_args(selection: Selection) -> list[str]:
    """The pytest arguments for a selection, one string per command. The whole tier is what `unit`
    runs, flags and all, so a fallback and a plain `test.unit` are the same command; with declared
    tiers, a fallback names each folder instead."""
    if selection.everything:
        xdist = _xdist_args()
        return [f"{xdist} {tier}".strip() for tier in selection.tiers] or [xdist]
    return _tier_args(selection.tests, selection.tiers)


def _failing_files(output: str) -> list[str]:
    """The test files pytest's short summary names as failed or errored (`FAILED path::test - why`,
    `ERROR path - why`), once each, as posix paths. `-rfE` is what makes the summary say so, and it
    is a line format pytest documents, so reading it needs no plugin."""
    found = (match.group(1).replace("\\", "/") for match in _SUMMARY_LINE.finditer(output))
    return list(dict.fromkeys(found))


def _verify(c: Context, root: Path, selection: Selection, grant: Grant | None) -> None:
    """Run the tests the selection left out, after the selection itself passed, and say which of
    them fail and which changed file should have selected each. A selector that selects too little
    is a silent pass, and this is the one way to see it: the miss is printed here, where the full
    gate would only have gone red later without saying what the selection got wrong.

    A miss exits with the failing run's own exit code (1 for a test), because the full gate fails on
    the same test: a miss is a failure that the selection hid, not a warning about a green run.
    Whether the test was already red before this change is not something a single run can tell, and
    the next steps say how to check."""
    if selection.everything:
        print("[test.related] verify: the selection is the whole tier, so nothing lies outside it to check")
        return
    rest = outside_selection(root, selection)
    if not rest:
        print("[test.related] verify: the selection is every test file, so nothing lies outside it to check")
        return
    print(f"[test.related] verify: running the {len(rest)} test files outside the selection")
    require_tool("pytest")
    failed: list[str] = []
    exited = 0
    for args in _tier_args(rest, selection.tiers, "-rfE"):
        grant = _asked_again(grant)
        # `hide=False` is the marker that keeps the run streaming under report mode, and the output
        # is still captured on the result, which is where the failing files are read from.
        result = c.run(f"pytest {_clamped(args, grant)}", echo=True, warn=True, hide=False)
        failed.extend(_failing_files(result.stdout))
        if not result.ok and result.exited != _NO_TESTS_COLLECTED:
            exited = exited or result.exited
    if not exited:
        print(f"[test.related] verify: ok — the {len(rest)} test files outside the selection pass")
        return
    misses = find_misses(root, selection, failed)
    if not misses:
        print(
            f"[test.related] verify: the run outside the selection failed (exit {exited}), "
            "and no failing test file could be read from its output"
        )
        raise Exit(code=exited)
    print(f"[test.related] verify: MISS — {len(misses)} test file(s) outside the selection fail:")
    for miss in misses:
        print(f"  {miss.test}")
        print(f"    should have been selected by: {', '.join(miss.suspects) or '(nothing changed)'}")
        print(f"    because {miss.basis}")
    next_steps(
        "run the failing test on the base branch, in a separate checkout: red there means it was already "
        "broken, not a miss",
        "otherwise make the link visible to the selector by importing the module in that test; "
        "`inv quality.check` is the full gate that catches what is left",
    )
    raise Exit(code=exited)


def _declared(root: Path) -> tuple[Rules, frozenset[str]]:
    """What `repo-tasks.toml`'s `[test]` table declares, with a warning printed for every entry that
    does nothing. A value of the wrong shape stops the task with the file and key named."""
    try:
        rules = selection_rules(root)
        declared = heavy_tests(root)
    except ValueError as error:
        raise Exit(f"[test.related] {error}", code=1) from error
    for problem in [*rules_problems(root, rules), *heavy_problems(root, declared, rules.tiers)]:
        print(f"[test.related] warning: {problem}")
    return rules, resolve_heavy(root, declared, rules.tiers)[0]


def _scope(asked: str | None, rules: Rules) -> str:
    """The scope to run in: the flag, else the repo's own default, else `safe`."""
    chosen = asked or rules.scope or "safe"
    if chosen not in SCOPES:
        raise Exit(f"[test.related] --scope must be one of {', '.join(SCOPES)}, not {chosen!r}", code=1)
    return chosen


def _print_left_out(selection: Selection, rules: Rules) -> None:
    """What a narrowed scope left for later, and any one cause that selected too much."""
    for line in scope_lines(selection):
        print(f"[test.related] {line}")
    for cause, count in wide_causes(selection, rules.wide_cause):
        print(f"[test.related] wide: {count} test files for one cause, {cause}")


@task(
    help={
        "scope": "How much to select: safe (default, or [test] scope), merge or branch; the narrower two "
        "print what they leave out",
        "base": "Branch to measure the change against (merge base); default: origin/HEAD, main, master, an upstream",
        "staged": "Only what is staged: the index against HEAD, as a commit is about to contain",
        "explain": "Print each changed file, the tests it selects and why, then what nothing maps to",
        "dry-run": "Print the pytest command and run nothing",
        "all-heavy": "Also run the heavy tests (repo-tasks.toml [test] heavy) the change only reaches by import",
        "verify": "After the selection passes, run the rest of the unit tier and name any test outside the selection "
        "that fails, with the changed file that should have selected it",
    }
)
def related(
    c: Context,
    base: str | None = None,
    staged: bool = False,
    explain: bool = False,
    dry_run: bool = False,
    verify: bool = False,
    all_heavy: bool = False,
    scope: str | None = None,
):
    """Run the unit tests this change makes relevant, instead of all of them.

    Reads the change through git — the branch against its merge base, plus the working tree and
    untracked files, or with `--staged` the index alone — and selects by test file changed, import
    closure (any depth) and the test_<module>.py name. Anything it cannot attribute — a shared
    config, a conftest, a deleted module, a file that does not parse, a non-Python file no test
    mentions — runs the whole tier, and the line it prints names the file that caused it. See
    `contributing/related-tests.md`. Runs with the same xdist rule as `test.unit`, and an empty
    selection is a pass like pytest's own exit 5.

    Tests listed in `repo-tasks.toml`'s `[test] heavy` run only when they are the change's own area
    (they changed, are named for a changed file, or mention one), not for an import alone;
    `--all-heavy` runs them anyway, and the full gate and `--verify` always do. An entry that
    matches no unit-tier file is printed as a warning on every run, never dropped silently.

    `--scope` picks how much to take. `safe`, the default, is everything above. `merge` and `branch`
    are narrower, never run every test, and print what they leave to a later step; `repo-tasks.toml`'s
    `[test]` table tunes them (`scope` sets this repo's default), and adds `tiers`, `couplings` and
    `smoke`, which count in every scope.

    `--verify` is how the selection is checked against reality: it runs the selection, and when that
    passes, the rest of the unit tier as well. A test outside the selection that fails is a **miss**,
    printed with the changed file that should have selected it, and the task exits with the failing
    run's code. Costs the full tier on top of the selection, so it is for a change worth the proof,
    for CI, or after changing the selector itself.

    A shortcut for the inner loop: `quality.check` stays the full gate and the net under it."""
    changes = read_changes(c, base, staged)
    root = Path.cwd()
    rules, heavy = _declared(root)
    chosen = _scope(scope, rules)
    selection = (
        select_everything(root, changes.unreadable, rules=rules)
        if changes.unreadable
        else select(
            root,
            changes.files,
            heavy=heavy,
            include_heavy=all_heavy,
            scope=chosen,
            rules=rules,
            before=_before(changes, chosen),
        )
    )
    commands = _related_args(selection)
    if explain:
        lines = explain_lines(selection)
        print(f"[test.related] {lines[0]}")
        print("\n".join(lines[1:]))
    elif not dry_run or not commands:
        print(f"[test.related] {summary_line(selection)}")
    _print_left_out(selection, rules)
    if dry_run:
        for args in commands:
            print(f"pytest {args}".strip())
        if verify and not selection.everything:
            for args in _tier_args(outside_selection(root, selection), selection.tiers, "-rfE"):
                print(f"pytest {args}")
        return
    with _ledger_slot("test.related", _xdist_args()) as grant:
        current = grant
        for index, args in enumerate(commands):
            current = _asked_again(current) if index else current
            _pytest(c, _clamped(args, current))
        if verify:
            _verify(c, root, selection, current)


@task
def untested_modules(c: Context):
    """Check every module in a src-layout package has a tests/unit/test_<module>.py.

    Answers the one question a coverage percentage cannot: which module has no tests at all. This
    tier asserts on mocked command strings, so line coverage would mostly measure how much mocking
    got written — a module with no test file is unambiguous, and contributing/test-tiers.md already
    states the convention this enforces.

    Top-level modules of each package under src/ only: it does not recurse, since a nested package
    is a different unit with its own layout question. A module with no code in it — a docstring-only
    `__init__.py`, typically — is skipped, since the only test it could have is a placeholder. No-ops
    cleanly on a repo with no src/ or no tests/unit — a flat-layout consumer is not doing anything
    wrong."""
    if not _SRC_DIR.is_dir() or not _UNIT_DIR.is_dir():
        print(f"[test.untested-modules] {_NO_LAYOUT}")
        return
    missing = [
        f"{module.as_posix()} has no {(_UNIT_DIR / _expected_test_name(module.stem)).as_posix()}"
        for package in sorted(p for p in _SRC_DIR.iterdir() if p.is_dir())
        for module in sorted(package.glob("*.py"))
        if _has_code(module) and not (_UNIT_DIR / _expected_test_name(module.stem)).exists()
    ]
    if not missing:
        return
    for entry in missing:
        print(f"[test.untested-modules] {entry}")
    raise Exit(f"[test.untested-modules] {len(missing)} module(s) with no unit test file", code=1)


@task(help={"html": "Also write a browsable report to htmlcov/ (git-ignored, never committed)"})
def coverage(c: Context, html: bool = False):
    """Report line coverage for the unit tier (pytest --cov, needs pytest-cov from the
    repo-tasks-quality group). A report, never a gate step, and deliberately no `--cov-fail-under`.

    This tier asserts on the command string a task builds against a MockContext, so the number
    largely measures how much mocking got written rather than how much behaviour is covered —
    contributing/test-tiers.md records two real dist.py bugs that survived full unit coverage. A
    threshold on that number is metric-gaming with extra steps. `test.untested-modules` is the half
    with a true answer, and it is the half in `quality.check`.

    Scoped to the packages under src/, so the report is about this project's own code rather than
    about its tests and its dependencies. A repo with no src/ layout falls back to the working
    directory, which is what a flat project wants."""
    packages = (
        sorted(p.name for p in _SRC_DIR.iterdir() if p.is_dir() and (p / "__init__.py").exists())
        if _SRC_DIR.is_dir()
        else []
    )
    args = " ".join(f"--cov={name}" for name in packages) or "--cov=."
    args += " --cov-report=term-missing"
    if html:
        args += " --cov-report=html"
    _pytest(c, args, stream=True)


@requires(DOCKER)
@task
def integration(c: Context):
    """Run the whole integration tier against real local services (Docker, a package index). Needs
    a reachable Docker daemon; no-ops cleanly in a repo with no tests/integration directory."""
    _integration(c, "", "integration")


@requires(DOCKER)
@task
def smoke(c: Context):
    """Run the fast, happy-path slice of the integration tier (`-m smoke`) — enough to know the
    system is wired up at all. No-ops cleanly with no integration tier, and is not an error when
    nothing is marked yet."""
    _integration(c, "-m smoke", "smoke")


@requires(DOCKER)
@task
def regression(c: Context):
    """Run everything in the integration tier that isn't smoke (`-m "not smoke"`) — the broad,
    slower half. No-ops cleanly with no integration tier."""
    _integration(c, '-m "not smoke"', "regression")


@requires(DOCKER)
@task(
    help={
        "job": "Run only this job id (act -j); default: every job the event triggers",
        "event": "GitHub event to simulate (default: push)",
        "dry-run": "Print the plan without running any container (act -n)",
        "shared": "A checkout of repo-tasks to take the shared workflows from",
        "offline": "Take the actions, the image and the shared workflows that are already here",
    }
)
def workflows(
    c: Context,
    job: str | None = None,
    event: str = "push",
    dry_run: bool = False,
    shared: str = "",
    offline: bool = False,
):
    """Run the repo's GitHub Actions workflows locally with act (nektos/act), in Docker containers
    standing in for the hosted runners. Needs a reachable Docker daemon; no-ops cleanly in a repo
    with no .github/workflows directory. Not a tier and not in any gate: it re-runs the gate the
    way CI would, which is only worth doing when a workflow file itself changed.

    **A workflow that calls the shared ones runs against a copy of them on this computer.** In
    repo-tasks that is the working tree, so a change to a shared workflow is tried before it is pushed.
    Elsewhere it is the branch the callers follow, fetched once and kept: `--shared <a checkout of
    repo-tasks>` takes that one instead, and `--offline` takes the copy, the actions and the image that
    are already here. A job still downloads its own packages.
    See contributing/shared-ci.md."""
    if not _WORKFLOWS_DIR.exists():
        print(f"[test.workflows] {_NO_WORKFLOWS}")
        return
    # Inside the branch, after the no-op check, exactly as quality.py's file-gated steps preflight:
    # a repo with no workflows must not be told to install act. `act-bin` is in the manifest, so
    # this is the same preflight and the same fix as every other tool that comes from there.
    require_tool("act")
    cmd = f"act {event} -P {_ACT_IMAGE}"
    if job:
        cmd += f" -j {job}"
    if dry_run:
        cmd += " -n"
    if offline:
        cmd += " --action-offline-mode --pull=false"
    if _calls_shared_workflows():
        source = Path(shared) if shared else _shared_source(c, offline=offline)
        cmd += f' --local-repository "{_SHARED_REPO}@{SHARED_REF}={_for_act(source).as_posix()}"'
    c.run(cmd, echo=True)


def _calls_shared_workflows() -> bool:
    files = [path for path in _WORKFLOWS_DIR.iterdir() if path.suffix in {".yml", ".yaml"}]
    texts = [path.read_text(encoding="utf-8") for path in files]
    return any(f"{_SHARED_REPO}/.github/" in text or _SELF_REFERENCE.search(text) for text in texts)


def _act_cache() -> Path:
    base = os.environ.get("XDG_CACHE_HOME")
    return (Path(base) if base else Path.home() / ".cache") / "repo-tasks" / "act"


def _shared_source(c: Context, *, offline: bool) -> Path:
    """A checkout of the shared workflows: this one where they live here, else a clone in the cache."""
    if (_WORKFLOWS_DIR / "check-reusable.yml").is_file():
        return Path()
    clone = _act_cache() / "source"
    if not clone.is_dir():
        if offline:
            raise Exit("[test.workflows] the shared workflows were never fetched here: run it once without --offline")
        clone.parent.mkdir(parents=True, exist_ok=True)
        url = f"https://github.com/{_SHARED_REPO}"
        c.run(f'git clone --quiet --depth 1 --branch {SHARED_REF} {url} "{clone.as_posix()}"', echo=True)
    elif not offline:
        c.run(f'git -C "{clone.as_posix()}" fetch --quiet --depth 1 origin {SHARED_REF}', echo=True)
        c.run(f'git -C "{clone.as_posix()}" reset --quiet --hard FETCH_HEAD', echo=True)
    return clone


def _for_act(source: Path) -> Path:
    """A copy of `source`'s `.github` in which act can follow every reference.

    act takes `uses: $/x`, this repository at the running commit, for an invalid action
    (nektos/act#6189, open 2026-12-23). The copy names the same file the way a caller does, and
    `--local-repository` answers for that name with the copy itself. Remove this when act knows `$/`."""
    copy = _act_cache() / "shared"
    if copy.exists():
        shutil.rmtree(copy)
    _ = shutil.copytree(source / ".github", copy / ".github")
    for path in (copy / ".github").rglob("*.y*ml"):
        text = path.read_text(encoding="utf-8")
        named = _SELF_REFERENCE.sub(rf"\1{_SHARED_REPO}/\2@{SHARED_REF}", text)
        if named != text:
            _ = path.write_text(named, encoding="utf-8", newline="\n")
    return copy


@task(pre=[unit, integration])
def all(c: Context):  # noqa: A001 — shadows the builtin, but `inv test.all` is the name that reads right
    """Run every tier: the unit tests, then the whole integration tier."""
