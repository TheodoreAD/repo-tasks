"""Shared, reproducible quality-tooling invoke tasks. Every command is echoed (`echo=True`) so both
a human and an agent see exactly what ran — the only exception is a step that would involve a
secret, and none here do.

Under `REPO_TASKS_RUN_REPORT` that echo becomes a one-line report per command, with output folded
on success and replayed on failure, and the two gates end with a verdict line. Nothing in this
module knows about that: `runner.py` owns it, keyed off the `echo=True` these calls already pass,
and `verdict` is a no-op when the mode is off.

Running tests is not this module's job — that lives in testing.py, under its own `test` namespace
with one task per tier. `check` pulls in only the unit tier from there, since it is the only tier
with no prerequisites beyond the dev dependency group."""

import re
import shutil
import sys
import time
import traceback
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path

from invoke import Collection, Context, Exit, task
from invoke.exceptions import UnexpectedExit

from .configs import require_tool

# Aliased: this module has its own `check`, and the gate needs deps' one in its pre-chain.
from .deps import check as deps_check

# Aliased for the same reason as deps' check: `build` alone in a gate's pre-chain says nothing
# about what is being built.
from .docs import build as docs_build
from .docs import generate as docs_generate
from .docs import generate_check as docs_generate_check
from .docs import link_check
from .javascript import js_apply, js_check, lock_check, run_tests
from .nextsteps import next_steps
from .projects import tracked_files
from .requirements import composes
from .runner import every, interrupted, take_failed, verdict
from .testing import related as related_tests
from .testing import reserve_for_gate, unit, untested_modules
from .typecheck import config_problems, uses_pyrefly


def _nothing_to_check(task_name: str, what: str) -> None:
    """Say that a step ran on nothing. Silent, a file listing broken on one platform looked exactly
    like a passing check: five of these matched no files on Windows until 0.9.1."""
    print(f"[quality.{task_name}] no {what} — nothing to check")


def _run_each(c: Context, *commands: str) -> None:
    """A step of several commands runs all of them, whichever is red."""
    every(partial(c.run, command, echo=True) for command in commands)


def _sh_files(c: Context) -> list[str]:
    return tracked_files(c, "*.sh")


def _workflow_files(c: Context) -> list[str]:
    return tracked_files(c, ".github/workflows/*.yml", ".github/workflows/*.yaml")


def _dockerfiles(c: Context) -> list[str]:
    """Every Dockerfile in the repo, at any depth. Both spellings the family actually uses: a bare
    `Dockerfile` (the zero-config root image `projects.discover_docker_images` finds) and the
    `<name>.Dockerfile` suffix a repo with several images, or a test fixture, reaches for.

    Three pathspecs rather than one `*Dockerfile`: git's default pathspec matching lets `*` cross
    directory separators, so the one-liner works — and also matches a `my-notes-on-Dockerfile`
    somebody adds later, which would be handed to hadolint as though it were one."""
    return tracked_files(c, "Dockerfile", "*/Dockerfile", "*.Dockerfile")


@task
def lint_check(c: Context):
    """Run ruff's linter (no fixes)."""
    require_tool("ruff")
    c.run("ruff check .", echo=True)


@task
def lint_apply(c: Context):
    """Run ruff's linter and apply auto-fixes."""
    require_tool("ruff")
    c.run("ruff check --fix .", echo=True)


@task
def format_check(c: Context):
    """Check formatting (ruff format, dprint) without writing changes."""
    require_tool("ruff")
    require_tool("dprint")
    _run_each(c, "ruff format --check .", "dprint check --config-discovery=ignore-descendants")


@task
def format_apply(c: Context):
    """Apply formatting: ruff format, then dprint fmt."""
    require_tool("ruff")
    require_tool("dprint")
    _run_each(c, "ruff format .", "dprint fmt --config-discovery=ignore-descendants")


@task(help={"python_version": "Check against this Python instead of the config's (e.g. 3.13)"})
def type_check(c: Context, python_version: str | None = None):
    """Run the type checker this repo has a config for: pyrefly where there is a `pyrefly.toml`
    (`inv typecheck.adopt` creates one), basedpyright otherwise.

    Which checker runs is decided by the config the repo has, not by a flag, so adopting is one
    commit in one repo and a repo that has not adopted is untouched by the package moving on. See
    `typecheck.py` for what a pyrefly repo's file is checked for before it runs.

    The version checked normally comes from the config — `pyrefly.toml`'s `python-version`, which
    this task compares with `requires-python` first, or pyrightconfig.json's `pythonVersion`, which
    `configs.pull` derives. `--python-version` overrides it for one run, which is the escape hatch
    for a repo running a Python matrix in CI and wanting each entry checked. Verified against
    basedpyright 1.39.10 that the flag beats the config file, it does not merely fill in for an
    absent value; pyrefly's `--python-version` is the same flag by the same name.

    Nothing wires this into the shipped workflow, and that is deliberate — static analysis checks
    source against the *declared floor*, and the floor is one value however many interpreters the
    tests run on. A second version only catches a `sys.version_info`-gated branch, which is real but
    too narrow to pay for everywhere. See plans/2026-08-29-python-floor-in-the-shipped-configs.md."""
    if uses_pyrefly():
        require_tool("pyrefly")
        if problems := config_problems():
            for problem in problems:
                print(f"[quality.type-check] {problem}")
            next_steps("inv typecheck.check-config   # the same findings, without running pyrefly")
            raise Exit(code=1)
        override = f" --python-version {python_version}" if python_version else ""
        c.run(f"pyrefly check{override}", echo=True)
        return
    require_tool("basedpyright")
    override = f" --pythonversion {python_version}" if python_version else ""
    c.run(f"basedpyright{override}", echo=True)


@task
def verify_types(c: Context):
    """Report basedpyright's type-completeness for each package under src/ — how much of the
    published API a consumer sees with a known type.

    A diagnostic, not a gate step, and deliberately does not propagate its exit code:
    `--verifytypes` exits non-zero at anything short of 100%, which every real package is, so
    gating on it would mean either permanent red or a committed baseline number — and a baseline is
    what `contributing/type-checking.md` already rejected for this repo. Run it when working on the
    typed surface; `tests/unit/test_types.py` is what actually pins the signatures that matter.

    No-ops cleanly where there is no src/ layout to inspect."""
    src = Path("src")
    if not src.is_dir():
        print("[quality.verify-types] no src directory — nothing to do")
        return
    require_tool("basedpyright")
    for package in sorted(p for p in src.iterdir() if p.is_dir() and (p / "__init__.py").exists()):
        c.run(f"basedpyright --verifytypes {package.name}", echo=True, warn=True)


@task
def shell_check(c: Context):
    """Run shellcheck against every *.sh file in the repo.

    No-ops cleanly on a repo with no shell scripts, so this is safe to run
    unconditionally in every consumer's `check` — no per-repo opt-out needed.
    """
    files = _sh_files(c)
    if files:
        # Inside the branch, never above it: preflighting unconditionally would turn "this repo has
        # no shell scripts" into a hard failure and cost the no-op contract the docstring promises.
        # Same in every file-gated step below.
        require_tool("shellcheck")
        c.run(f"shellcheck {' '.join(files)}", echo=True)
    else:
        _nothing_to_check("shell-check", "*.sh file")


@task
def shell_format_check(c: Context):
    """Check shell script formatting (shfmt) without writing changes. No-ops
    cleanly on a repo with no shell scripts."""
    files = _sh_files(c)
    if files:
        require_tool("shfmt")
        c.run(f"shfmt -d {' '.join(files)}", echo=True)
    else:
        _nothing_to_check("shell-format-check", "*.sh file")


@task
def shell_format_apply(c: Context):
    """Apply shell script formatting (shfmt). No-ops cleanly on a repo with
    no shell scripts."""
    files = _sh_files(c)
    if files:
        require_tool("shfmt")
        c.run(f"shfmt -w {' '.join(files)}", echo=True)


@task
def workflow_check(c: Context):
    """Check every GitHub Actions workflow file (.github/workflows/*.yml): actionlint for
    correctness, zizmor for security. No-ops cleanly on a repo with no workflows, so it is safe in
    every consumer's `check`.

    Two binaries under one task name, the same way `format_check` runs ruff and dprint: the
    developer asks one question ("are my workflows OK?"), and both tools gate on the same file list,
    so the no-op contract is unchanged. They do not overlap — actionlint reads workflow syntax and
    expression correctness, zizmor reads the security properties (credential persistence,
    template injection, permission scope, cache poisoning) that a syntactically perfect workflow
    can still get wrong.

    `--offline` is passed explicitly rather than relied on. zizmor already defaults to offline, but
    it enables its online audits whenever a `GH_TOKEN`/`GITHUB_TOKEN` is visible in the environment
    — which is exactly the case inside CI. A gate step whose rule set depends on whether a token
    happened to be exported is not the deterministic, offline step `check` promises."""
    files = _workflow_files(c)
    if files:
        require_tool("actionlint")
        require_tool("zizmor")
        _run_each(c, f"actionlint {' '.join(files)}", f"zizmor --offline {' '.join(files)}")
    else:
        _nothing_to_check("workflow-check", "GitHub Actions workflow")


@task
def dockerfile_check(c: Context):
    """Run hadolint against every Dockerfile in the repo. No-ops cleanly on a repo with no images,
    so it is safe in every consumer's `check`.

    hadolint and `docker build --check` are not substitutes, and this repo runs both at different
    tiers. Docker's built-in checks are ~21 rules about build semantics and casing; hadolint is
    ~100 `DL####` rules plus ShellCheck over every `RUN` body — apt pinning, layer merging,
    `--no-install-recommends`, `ADD` vs `COPY`, `latest` base tags, a root user. Only hadolint's
    half is static: `docker build --check` needs a daemon, so it lives in `docker.check` and is
    exercised from the integration tier.

    A finding that does not apply gets `# hadolint ignore=DL####` on the line above it, with the
    reason in a comment beside it — never a flag on this call, and no repo-wide `.hadolint.yaml`
    until an exclusion is genuinely repo-wide. The declining is then visible to whoever next reads
    the Dockerfile, which is where the question comes up."""
    files = _dockerfiles(c)
    if files:
        require_tool("hadolint")
        c.run(f"hadolint {' '.join(files)}", echo=True)
    else:
        _nothing_to_check("dockerfile-check", "Dockerfile")


# `[tool.importlinter]`, `[[tool.importlinter.contracts]]` or setup.cfg's `[importlinter]`.
_CONTRACTS_TABLE = re.compile(r"^\[+(tool\.)?importlinter", re.MULTILINE)


def _declares_contracts() -> bool:
    """Whether this repo has written import-linter contracts, in any of the three places it reads."""
    for name in ("pyproject.toml", "setup.cfg"):
        config = Path(name)
        if config.is_file() and _CONTRACTS_TABLE.search(config.read_text(encoding="utf-8")):
            return True
    return Path(".importlinter").is_file()


@task
def imports_check(c: Context):
    """Check the import contracts this repo declares (import-linter): layers, forbidden imports,
    independence and cycles. No-ops cleanly on a repo that declares none.

    The contracts live where import-linter reads them: `[tool.importlinter]` in pyproject.toml, an
    `.importlinter` file or `setup.cfg`. What a repo tolerates today goes in a contract's
    `ignored_imports`, which can only shrink: import-linter fails on an entry that no longer matches
    anything. import-linter is not in the repo-tasks-quality manifest, so a repo that writes
    contracts adds it to its dev group. See `contributing/imports.md`."""
    if not _declares_contracts():
        _nothing_to_check("imports-check", "import contracts declared")
        return
    if shutil.which("lint-imports") is None:
        raise Exit(
            "[quality.imports-check] this repo declares import contracts and `lint-imports` is not on PATH: "
            "add import-linter to dependency-groups.dev, then run `inv deps.lock` and `inv venv.sync`",
            code=1,
        )
    # No cache: the gate writes nothing into the tree.
    c.run("lint-imports --no-cache", echo=True)


@dataclass(frozen=True)
class _Step:
    """One step of a gate: the name to run it alone by, the task, and the two rules that can keep it
    from running."""

    name: str
    run: Callable[..., object]
    # The step of the same gate that fixes what this one checks. When that one is red, this one
    # would print the same finding again.
    fixer: str | None = None
    # The tests wait while any other step is red: fixing it takes another full run anyway.
    tests: bool = False
    options: Mapping[str, object] = field(default_factory=dict[str, object])


@dataclass(frozen=True)
class _Red:
    name: str
    exited: int
    command: str | None


def _attempt(c: Context, step: _Step) -> _Red | None:
    """Run one step and say how it went red, if it did. Only `KeyboardInterrupt` gets through."""
    take_failed()
    command: str | None = None
    try:
        step.run(c, **step.options)
    except Exit as error:
        exited = error.code
        if error.message:
            sys.stdout.flush()
            print(error.message, file=sys.stderr, flush=True)
    except UnexpectedExit as error:
        exited = error.result.exited
        command = error.result.command
        if error.result.hide:
            sys.stdout.flush()
            print(error, file=sys.stderr, flush=True)
    except Exception:  # a step that broke is a red step, and the others still have things to say
        sys.stdout.flush()
        traceback.print_exc()
        sys.stderr.flush()
        exited = 1
    else:
        return None
    return _Red(step.name, exited, take_failed() or command) if exited else None


def run_gate(c: Context, gate: str, steps: Sequence[_Step]) -> None:
    """Run every step, then name each red one and each one that did not run, and exit with the first
    red one's code. A green run prints nothing here but the report mode's PASS line.

    The steps run here and not as `pre` tasks, because invoke ends the whole run at the first
    pre-task that fails. See `contributing/quality-gate.md`."""
    started = time.perf_counter()
    red: list[_Red] = []
    skipped: list[tuple[str, str]] = []
    passed = 0
    for step in steps:
        if step.fixer and any(found.name == step.fixer for found in red):
            skipped.append((step.name, f"{step.fixer} was red"))
            continue
        if step.tests and any(found.name not in _TEST_STEPS for found in red):
            skipped.append((step.name, "waits for the steps above"))
            continue
        found = _attempt(c, step)
        if interrupted(found.exited if found else 0):
            print(f"{gate} | INTERRUPTED | at {step.name}", flush=True)
            raise Exit(code=130)
        if found:
            red.append(found)
        else:
            passed += 1
    if not red:
        verdict(gate)
        return
    sys.stderr.flush()
    for found in red:
        command = f" | {found.command}" if found.command else ""
        print(f"FAIL | {found.name} | exit={found.exited}{command}")
    for name, reason in skipped:
        print(f"not run | {name} | {reason}")
    counts = [f"{len(red)} red", *([f"{len(skipped)} not run"] if skipped else []), f"{passed} ok"]
    print(f"{gate} | FAIL | {', '.join(counts)} | {time.perf_counter() - started:.1f}s", flush=True)
    raise Exit(code=red[0].exited)


# Generation first: see `fix`.
_FIXES = (
    _Step("docs.generate", docs_generate),
    _Step("quality.lint-apply", lint_apply),
    _Step("quality.format-apply", format_apply),
    _Step("quality.shell-format-apply", shell_format_apply),
    _Step("quality.js-apply", js_apply),
)

# The read-only checks, in order. Not split further: `related` takes these with its own test step.
_STATIC_CHECKS = (
    _Step("quality.lint-check", lint_check, fixer="quality.lint-apply"),
    _Step("quality.format-check", format_check, fixer="quality.format-apply"),
    _Step("quality.type-check", type_check),
    _Step("quality.shell-check", shell_check),
    _Step("quality.shell-format-check", shell_format_check, fixer="quality.shell-format-apply"),
    _Step("quality.workflow-check", workflow_check),
    _Step("quality.dockerfile-check", dockerfile_check),
    # Not held back by a red `js-apply`: it also runs `tsc`, which the fixer does not.
    _Step("quality.js-check", js_check),
    _Step("javascript.lock-check", lock_check),
    _Step("quality.imports-check", imports_check),
    _Step("docs.link-check", link_check),
    _Step("docs.generate-check", docs_generate_check, fixer="docs.generate"),
    _Step("deps.check", deps_check),
    _Step("test.untested-modules", untested_modules),
)

# The JavaScript tier runs in full in `related` too: nothing selects JavaScript tests, and the whole
# tier measured 4.6 s on the first consumer.
_JAVASCRIPT_TESTS = _Step("javascript.test", run_tests, tests=True)

_CHECKS = (*_STATIC_CHECKS, _JAVASCRIPT_TESTS, _Step("test.unit", unit, tests=True))

# `precommit` flattens `fix` and `check` rather than calling them, so there is one list at the end
# and one verdict. The docs build is one of the cheap steps, so it comes before the tests.
_PRECOMMIT = (*_FIXES, *_STATIC_CHECKS, _Step("docs.build", docs_build), *_CHECKS[len(_STATIC_CHECKS) :])

_TEST_STEPS = frozenset({"javascript.test", "test.unit", "test.related"})


@task
def fix(c: Context):
    """Fix everything auto-fixable: generate the docs blocks, then ruff --fix, ruff format,
    dprint fmt, shfmt -w, and Biome's fixes for each declared JavaScript root.

    Generation runs **first**, and the order is the decision rather than an arrangement. A generator
    that runs after the formatters has to emit output already in the formatter's own style — the
    alternative being a file the two rewrite in turn forever — and that pre-padding is a workaround
    somebody has to maintain in the renderer, in a repo where the formatter is configurable. Running
    it first makes generated markdown ordinary markdown: dprint formats it like anything else.

    A red fixer does not stop the others, so a finding ruff cannot fix still leaves the files
    formatted."""
    run_gate(c, "quality.fix", _FIXES)


@task
def reserve_capacity(c: Context):
    """The first step of a gate: where this machine has switched the capacity ledger on, take the
    gate's slot before any step runs and keep it until the process ends. Not a task of its own."""
    reserve_for_gate("quality.gate")


@task(pre=[reserve_capacity])
def check(c: Context):
    """CI-style gate: every check, no changes written. Safe on a read-only checkout and to run
    twice; `precommit` is the one that also fixes.

    Every check runs, whatever was red before it, and the end names each red one. The tests are the
    exception: they wait while anything else is red, and are named as not run.

    Shell formatting is checked here as well as linted — python has always had both `format_check`
    and a formatter in the gate, and shell without the check half meant drift was only ever
    surfaced by `fix` mutating the file (a written script that shfmt disagreed with oscillated in
    `git status` for weeks, unseen by CI).

    Lock drift (`deps.check`) is gated here for the same reason: CI covered it only by accident,
    through `bootstrap.sh`'s `uv sync --locked`, so a pyproject.toml edit without a re-lock passed
    locally and failed in CI. Every step here stays deterministic — `deps.audit`, whose answer moves
    with the OSV database rather than with the code, is deliberately not in this list.

    Offline holds for every step but the first `dprint` run on a given machine: its formatting
    plugins are remote `.wasm` URLs fetched once into `~/.cache/dprint` and read from there
    afterwards, so a cold cache needs the network and a warm one does not. CI is a fresh machine
    every run, so CI is always the cold case. The URLs carry `@<sha256>` checksums, which dprint
    enforces, so what arrives is pinned even though it arrives over the wire.

    "No changes written" is literal and load-bearing: this half is safe to run concurrently, on a
    read-only checkout, and twice with the same answer. `docs.build` is deliberately **not** here
    for that reason — it writes a built site into the working tree — and lives in `precommit`
    instead. See that task's docstring for the argument it beat."""
    run_gate(c, "quality.check", _CHECKS)


@task(pre=[reserve_capacity])
def precommit(c: Context):
    """Fix what can be fixed, run every check, and build the docs site: the command to run before a
    change is done.

    It needs no knowledge of the individual tools.

    `docs.build` is here rather than in `check`, and that placement is the whole decision.
    `zensical build --strict` catches what a renderer objects to and nothing else here sees, but it
    writes a built site into the working tree, and `check` is the read-only CI-style half by
    construction — safe on a concurrent run, on a read-only checkout, and twice with the same
    answer. Building into the tree from a task documented as "no changes written" is a category
    error whatever `.gitignore` thinks of the output, and zensical offers no way to avoid it: its
    `build` takes only `--config-file`, `--clean` and `--strict`, with no output directory at all,
    so the best achievable property is "leaves no net change" rather than "writes nothing".

    The argument this beat, recorded because it is the one that gets re-derived: only `check` runs
    in CI, so putting the build there is the cheapest way to make a docs failure fail the run people
    already watch. The cost is real for a consumer with a docs site and no docs CI job of its own —
    such a repo now needs one, which is what `power-user-linux-setup` did rather than take the
    mutation. A gate half that quietly stopped being read-only would have been the worse trade, for
    every consumer including the majority with no docs site."""
    run_gate(c, "quality.precommit", _PRECOMMIT)


@task(
    pre=[reserve_capacity],
    help={"scope": "How much the test step selects, as test.related --scope; default: safe, or [test] scope"},
)
def related(c: Context, scope: str | None = None):
    """Run the gate with its test step narrowed to what the change can affect. The one to run while
    working; `precommit` is the full gate before a commit.

    Every step of `check`, with `test.unit` swapped for `test.related`, not added to it, so the
    unit tier is paid once. The inner-loop gate, for the commit that touches two files in a repo
    whose tests take minutes. `check` and `precommit` are unchanged and stay the full gate, which is
    also what CI runs and the net under this one: a selector that selects too little is a green run
    on a broken change, and the only protection is that the full run still exists. It falls back to
    every test, naming the file, wherever a change cannot be attributed, unless the scope is a
    narrower one, which says what it left out. Nothing is fixed here, as in `check`. `--scope` is
    its one option: the change is read as `test.related` reads it by default, so run
    `inv test.related --staged` or `--base` for the others. See `contributing/related-tests.md`.

    Ends as `check` does."""
    selected = _Step("test.related", related_tests, tests=True, options={"scope": scope})
    run_gate(c, "quality.related", (*_STATIC_CHECKS, _JAVASCRIPT_TESTS, selected))


composes(fix, *(step.run for step in _FIXES))
composes(check, *(step.run for step in _CHECKS))
composes(precommit, *(step.run for step in _PRECOMMIT))
composes(related, *(step.run for step in _STATIC_CHECKS), run_tests, related_tests)


# Explicit namespace, not Collection.from_module's auto-scan: `unit` is imported above for
# `check`'s pre-chain, and the auto-scan adds every Task object it finds in the module — which
# published testing.py's `unit` a second time as `inv quality.unit`. One task, one name.
ns: Collection = Collection(
    lint_check,
    lint_apply,
    format_check,
    format_apply,
    type_check,
    verify_types,
    shell_check,
    shell_format_check,
    shell_format_apply,
    workflow_check,
    dockerfile_check,
    js_check,
    js_apply,
    imports_check,
    fix,
    check,
    related,
    precommit,
)
