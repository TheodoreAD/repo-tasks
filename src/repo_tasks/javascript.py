"""The JavaScript half of the repo: Biome for format and lint, `tsc --checkJs` for types, `node --test`
for tests, a lockfile check, and a dependency audit.

Python has `ruff`/`dprint`/`basedpyright`/`pytest` through `quality.py` and `testing.py`; this is the
same shape for a repo that also keeps some JavaScript — a Herdr mod, a build script, a small front
end. `js_check` and `js_apply` live in the `quality` namespace and in `check`/`precommit`/`fix` for
every consumer, `test` and `lock-check` are steps of the same gate, and all of them **no-op cleanly
where no JavaScript is declared**, so no consumer opts out and a Python-only repo never needs Node.

The roots are declared, in `repo-tasks.toml`:

    [javascript]
    roots = ["config/herdr-app"]
    test-dirs = ["tests/unit"]               # the fast tier: `*.test.js` beneath each
    integration-dirs = ["tests/integration"] # the slow tier, run on its own
    test-import = ["tests/support/fake-home.js"]  # preloaded before every test file
    versioned = ["."]                        # roots whose package.json carries the repo's version

and each root is a folder owning its own `package.json`, `package-lock.json`, `biome.json` and any
`tsconfig*.json`. What this module shares is the discovery, the way the tools are run and the
messages when one is missing. What a root checks is the root's own business: Biome reads the
`biome.json` there (which can extend the shipped `biome-base.json`), and `tsc` is run once per
`tsconfig*.json` beside it, so a repo that wants a lenient pass and a stricter one for files it has
annotated writes two files and needs nothing from here.

The tools are npm packages pinned by the root's lockfile, installed into its own `node_modules/` by
`javascript.install` (`npm ci`) and never globally. See `contributing/javascript.md` for why these two
tools, what the test and audit tasks do, and what was rejected."""

import json
import shutil
import tempfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from functools import partial
from pathlib import Path
from typing import cast

from invoke import Collection, Context, Exit, task

from .nextsteps import next_steps
from .projects import (
    discover_python_projects,
    javascript_integration_dirs,
    javascript_roots,
    javascript_test_dirs,
    javascript_test_imports,
    javascript_versioned,
)
from .requirements import NETWORK, requires
from .runner import every
from .version import semver

# What bounds a test that waits on something that never answers: without it the runner blocks for
# good (measured: over two minutes, then "test timed out" once the flag was given). One generous
# value for every test; a single slow test sets its own `timeout` option.
_TEST_TIMEOUT_MS = 60_000

# The sections of a package.json that `npm ci` compares with the lockfile's root entry.
_DEPENDENCY_SECTIONS = ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies")

_INSTALL_NODE = "install Node.js (https://nodejs.org/ or your package manager), then `inv javascript.install`"


def _roots() -> list[Path]:
    """The declared roots, each checked to be a folder — a typo in `repo-tasks.toml` is an ordinary
    mistake, and a missing path would otherwise surface as npm's own message about a directory it
    cannot enter."""
    found = [Path(entry) for entry in javascript_roots()]
    for root in found:
        if not root.is_dir():
            raise Exit(f"[javascript] repo-tasks.toml's [javascript] roots names {root}, which is not a folder", code=1)
    return found


def _tsconfigs(root: Path) -> list[str]:
    """Every `tsconfig*.json` in `root`, `tsconfig.json` first: the plain one is the base the others
    extend, so its failures are the ones to read first."""
    return sorted((p.name for p in root.glob("tsconfig*.json")), key=lambda name: (name != "tsconfig.json", name))


def _require_tools(root: Path) -> None:
    """Stop with the command that fixes it, not the shell's bare 'not found' or `npx` reaching for
    the registry. `require_tool` cannot do this: it maps a missing binary to a Python distribution,
    and these are npm packages in a folder."""
    if shutil.which("node") is None or shutil.which("npx") is None:
        print("[javascript] node and npx are not on PATH, and this repo declares JavaScript roots.")
        next_steps(_INSTALL_NODE)
        raise Exit(code=1)
    if not (root / "node_modules" / ".bin").is_dir():
        print(f"[javascript] {root} has no node_modules/ — its tools are not installed here yet.")
        next_steps("inv javascript.install")
        raise Exit(code=1)


def _npx(c: Context, root: Path, args: str) -> None:
    # `--no-install`: a missing tool is an error, never a silent download of whatever the registry
    # serves today. `in_stream=False`: npx must not read the terminal invoke is echoing stdin from.
    with c.cd(str(root)):
        c.run(f"npx --no-install {args}", echo=True, in_stream=False)


def _nothing_to_check(task_name: str) -> None:
    # The shape `quality._nothing_to_check` prints. Not imported: quality.py imports this module.
    print(f"[quality.{task_name}] no JavaScript root declared in repo-tasks.toml — nothing to check")


@task
def js_check(c: Context):
    """Check the JavaScript without changing it.

    That is Biome's lint and format check, then `tsc --checkJs` once per `tsconfig*.json` in each
    root declared in `repo-tasks.toml`'s `[javascript] roots`. No-ops cleanly on a repo that
    declares none, so it is safe in every consumer's `check`."""
    roots = _roots()
    if not roots:
        _nothing_to_check("js-check")
        return
    every(partial(_check_root, c, root) for root in roots)


def _check_root(c: Context, root: Path) -> None:
    # Here and never before the roots are known: preflighting unconditionally would turn "this repo
    # has no JavaScript" into a hard failure and cost the no-op contract `js_check` promises.
    _require_tools(root)
    commands = ["biome check .", *(f"tsc -p {config}" for config in _tsconfigs(root))]
    every(partial(_npx, c, root, command) for command in commands)


@task
def js_apply(c: Context):
    """Format the JavaScript with Biome and apply its safe lint fixes and import sorting, in each
    declared root. Types are never "fixed" — `js_check` reports them. No-ops cleanly on a repo that
    declares no root."""
    roots = _roots()
    if not roots:
        _nothing_to_check("js-apply")
        return
    for root in roots:
        _require_tools(root)
        _npx(c, root, "biome check --write .")


@requires(NETWORK)
@task
def install(c: Context):
    """Install each declared root's tools from its `package-lock.json` into its own `node_modules/`.

    `npm ci`, so the lockfile decides the versions and a `package.json` it does not match is an error
    rather than a quiet upgrade — the JavaScript counterpart of `venv.sync`'s `--locked`, which
    never rewrites `uv.lock` either. `--ignore-scripts`: Biome and TypeScript need no install
    script, and a package that wants one is a reason to look first. The one task here that needs
    the network. No-ops cleanly on a repo that declares no root."""
    roots = _roots()
    if not roots:
        print("[javascript.install] no JavaScript root declared in repo-tasks.toml — nothing to install")
        return
    if shutil.which("npm") is None:
        print("[javascript.install] npm is not on PATH, and this repo declares JavaScript roots.")
        next_steps(_INSTALL_NODE)
        raise Exit(code=1)
    for root in roots:
        if not (root / "package-lock.json").is_file():
            print(f"[javascript.install] {root} has no package-lock.json — `npm ci` needs one.")
            next_steps(f"cd {root} && npm install --package-lock-only --ignore-scripts, then commit the lockfile")
            raise Exit(code=1)
        with c.cd(str(root)):
            c.run("npm ci --ignore-scripts --no-audit --no-fund", echo=True)


def _require_node() -> None:
    if shutil.which("node") is None:
        print("[javascript] node is not on PATH, and this repo declares JavaScript tests.")
        next_steps(_INSTALL_NODE)
        raise Exit(code=1)


def _test_dirs(tier: str) -> list[str]:
    """The declared directories of one tier, each checked to be a folder: a typo in
    `repo-tasks.toml` would otherwise match nothing, and a test step that matches nothing passes."""
    if tier not in ("unit", "integration"):
        raise Exit(f"[javascript] unknown tier {tier!r} (expected unit or integration)", code=2)
    try:
        dirs = javascript_test_dirs() if tier == "unit" else javascript_integration_dirs()
    except ValueError as error:
        raise Exit(f"[javascript] {error}", code=1) from error
    for entry in dirs:
        if not Path(entry).is_dir():
            key = "test-dirs" if tier == "unit" else "integration-dirs"
            raise Exit(f"[javascript] repo-tasks.toml's [javascript] {key} names {entry}, not a folder", code=1)
    return dirs


def _node_test_args(dirs: list[str]) -> str:
    """The arguments `node --test` is started with: the timeout, the preloads, and one glob per
    declared directory. **Named, never discovered**: a bare `node --test` also runs `test/` folders
    and `test-*.js` helpers as tests. The globs are quoted so the shell leaves `**` to Node, which
    expands them itself on every OS."""
    try:
        preloads = javascript_test_imports()
    except ValueError as error:
        raise Exit(f"[javascript] {error}", code=1) from error
    imports = "".join(f' --import "{Path(entry).resolve().as_uri()}"' for entry in preloads)
    globs = " ".join(f'"{Path(entry).as_posix()}/**/*.test.js"' for entry in dirs)
    return f"--test-timeout={_TEST_TIMEOUT_MS}{imports} {globs}"


def _has_tests(dirs: list[str]) -> bool:
    return any(next(Path(entry).rglob("*.test.js"), None) is not None for entry in dirs)


def junit_times(report: Path) -> tuple[int, dict[str, float]]:
    """The test count and the seconds per file from the JUnit report Node wrote beside its own
    output: `(0, {})` for a report that is missing or empty, which happens when the runner itself
    died. The time of a file is the sum of its tests', which is what the file costs a person
    waiting, less the process start every file also pays."""
    try:
        root = ET.parse(report).getroot()
    except (OSError, ET.ParseError):
        return 0, {}
    per_file: dict[str, float] = defaultdict(float)
    count = 0
    for case in root.iter("testcase"):
        count += 1
        per_file[case.get("file", "?")] += float(case.get("time", "0"))
    return count, dict(per_file)


def _slowest_line(times: dict[str, float], how_many: int) -> str:
    ranked = sorted(times.items(), key=lambda item: item[1], reverse=True)[:how_many]
    return "; ".join(f"{Path(name).name} {seconds:.1f}s" for name, seconds in ranked)


@task(
    name="test",
    help={
        "tier": "unit (the gate's tier, default) or integration (test-dirs or integration-dirs)",
        "slowest": "How many of the slowest test files to name afterwards (default: 5)",
    },
)
def run_tests(c: Context, tier: str = "unit", slowest: int = 5):
    """Run the JavaScript tests of one tier with `node --test`: the unit tier is a step of the gate.

    Runs over the directories `repo-tasks.toml`'s `[javascript]` declares (`test-dirs`, or
    `integration-dirs` for `--tier integration`), each a glob of its `*.test.js` files, with a
    per-test timeout and the declared preloads. Files run in parallel, which is Node's own default
    and was measured at 4.6 s against 12.0 s serial for 26 files, so nothing here adds a worker
    count. Afterwards it names the slowest files, which is how a heavy one is found rather than
    guessed. No-ops cleanly where the repo declares none, and fails a run that matched files but
    ran no tests, because `node --test` answers a glob that matches nothing with success.

    Installs nothing and needs no `node_modules/`: the runner and the assertions are Node's."""
    dirs = _test_dirs(tier)
    if not dirs:
        print(f"[javascript.test] no JavaScript {tier} tests declared in repo-tasks.toml — nothing to do")
        return
    if not _has_tests(dirs):
        print(f"[javascript.test] no *.test.js under {', '.join(dirs)} — nothing to do")
        return
    _require_node()
    with tempfile.TemporaryDirectory() as scratch:
        report = Path(scratch) / "junit.xml"
        reporters = (
            "--test-reporter=spec --test-reporter-destination=stdout "
            f'--test-reporter=junit --test-reporter-destination="{report}"'
        )
        result = c.run(f"node --test {reporters} {_node_test_args(dirs)}", echo=True, warn=True)
        count, times = junit_times(report)
    if not result.ok:
        raise Exit(code=result.exited)
    if count == 0:
        raise Exit(f"[javascript.test] node ran no tests, though {', '.join(dirs)} holds *.test.js files", code=1)
    print(f"[javascript.test] {count} tests in {len(times)} files; slowest: {_slowest_line(times, slowest)}")


@task(help={"tier": "unit (default) or integration"})
def coverage(c: Context, tier: str = "unit"):
    """Report line, branch and function coverage of the JavaScript tests (Node's own, no package).

    A report and never a gate, with no threshold, for the reason `test.coverage` gives: a number
    that fails a build rewards the test that touches a line and asserts nothing, and the question a
    percentage cannot answer (which file has no tests at all) is a different check. Streams its
    output, since the output is the report. No-ops cleanly where no tests are declared."""
    dirs = _test_dirs(tier)
    if not dirs or not _has_tests(dirs):
        print(f"[javascript.coverage] no JavaScript {tier} tests found — nothing to do")
        return
    _require_node()
    # `hide=False` is the marker that keeps this streaming under report mode (see runner.py).
    c.run(f"node --test --experimental-test-coverage {_node_test_args(dirs)}", echo=True, hide=False)


def _read_json(path: Path) -> dict[str, object]:
    return cast(dict[str, object], json.loads(path.read_text(encoding="utf-8")))


def lock_problems(root: Path, *, version: str | None = None) -> list[str]:
    """Why `root`'s `package.json` and `package-lock.json` disagree, one line per difference; empty
    when they agree.

    This is the comparison `npm ci` makes first ("can only install packages when your package.json
    and package-lock.json are in sync"), done without the registry. `npm ci --dry-run` was measured
    for this and is no substitute: it builds the whole ideal tree, so it needs the network (or a warm
    cache) and reports a stale pin as a failed fetch instead of as drift. Here the dependency
    sections of the manifest are compared with the lock's root entry. `version`, given for a root
    that is `versioned`, is what the manifest and both places in the lock must carry (the repo's own,
    SemVer-spelled): a hand-edited one is the drift a version bump exists to prevent."""
    manifest_path, lock_path = root / "package.json", root / "package-lock.json"
    for needed in (manifest_path, lock_path):
        if not needed.is_file():
            return [f"{needed.as_posix()} is missing"]
    manifest, lock = _read_json(manifest_path), _read_json(lock_path)
    packages = cast(dict[str, dict[str, object]], lock.get("packages") or {})
    entry = packages.get("")
    if entry is None:
        found = lock.get("lockfileVersion")
        return [f"{lock_path.as_posix()} has no root entry (lockfileVersion {found!r}): regenerate it"]
    problems: list[str] = []
    for section in _DEPENDENCY_SECTIONS:
        wanted = cast(dict[str, str], manifest.get(section) or {})
        locked = cast(dict[str, str], entry.get(section) or {})
        problems.extend(
            f"{section}.{name}: package.json says {wanted.get(name, '(absent)')}, "
            f"the lock says {locked.get(name, '(absent)')}"
            for name in sorted(wanted.keys() | locked.keys())
            if wanted.get(name) != locked.get(name)
        )
    if version is not None:
        for where, found in (
            ("package.json", manifest.get("version")),
            ("lock", lock.get("version")),
            ("lock root entry", entry.get("version")),
        ):
            if found != version:
                problems.append(f"version: the {where} says {found}, the repo's version is {version}")
    return problems


@task(name="lock-check")
def lock_check(c: Context):
    """Check each declared root's `package.json` and `package-lock.json` agree, offline.

    A step of `quality.check`, the JavaScript counterpart of `deps.check`: a dependency edited
    without re-locking passes on the machine that edited it and fails the next `npm ci`, usually in
    CI. Reads two files and starts nothing. No-ops cleanly on a repo that declares no root."""
    roots = _roots()
    if not roots:
        _nothing_to_check("lock-check")
        return
    try:
        versioned = {Path(entry) for entry in javascript_versioned()}
    except ValueError as error:
        raise Exit(f"[javascript] {error}", code=1) from error
    projects = discover_python_projects(c)
    expected = semver(projects[0].version) if projects else None
    failed = False
    for root in roots:
        for problem in lock_problems(root, version=expected if root in versioned else None):
            failed = True
            print(f"[javascript.lock-check] {root.as_posix()}: {problem}")
    if failed:
        next_steps("`npm install --package-lock-only --ignore-scripts` in that root, then commit the lockfile")
        raise Exit(code=1)


@requires(NETWORK)
@task
def audit(c: Context):
    """Check each declared root's locked dependencies for known advisories and for registry signatures.

    `npm audit --package-lock-only` reads the lockfile and asks the advisory database, then
    `npm audit signatures` verifies the registry signatures and provenance attestations of what is
    installed. Both ship with npm, so nothing is added to the machine. Outside `quality.check` for the
    reason `deps.audit` is: the answer moves with the database and not with the code. The second step
    reads the installed tree, so it needs `inv javascript.install` first and says so rather than
    skipping. No-ops cleanly on a repo that declares no root."""
    roots = _roots()
    if not roots:
        print("[javascript.audit] no JavaScript root declared in repo-tasks.toml — nothing to audit")
        return
    if shutil.which("npm") is None:
        print("[javascript.audit] npm is not on PATH, and this repo declares JavaScript roots.")
        next_steps(_INSTALL_NODE)
        raise Exit(code=1)
    for root in roots:
        with c.cd(str(root)):
            c.run("npm audit --package-lock-only", echo=True)
            if not (root / "node_modules").is_dir():
                print(f"[javascript.audit] {root} has no node_modules/ — signatures cannot be verified without it.")
                next_steps("inv javascript.install")
                raise Exit(code=1)
            c.run("npm audit signatures", echo=True)


# Explicit namespace, not Collection.from_module's auto-scan, for the reason dev_env.py gives:
# `js_check` and `js_apply` are published under `quality`, and the auto-scan would publish them a
# second time as `inv javascript.js-check`. One task, one name. `run_tests` and `lock_check` are
# steps of the gate and are published here, once, under the names a person types.
ns: Collection = Collection(install, run_tests, coverage, lock_check, audit)
