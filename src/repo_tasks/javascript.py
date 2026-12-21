"""The JavaScript half of the quality gate: Biome for format and lint, `tsc --checkJs` for types.

Python has `ruff`/`dprint`/`basedpyright` through `quality.py`; this is the same shape for a repo
that also keeps some JavaScript — a Herdr mod, a build script, a small front end. `js_check` and
`js_apply` live in the `quality` namespace and in `check`/`precommit`/`fix` for every consumer, and
**no-op cleanly where no JavaScript is declared**, so no consumer opts out and a Python-only repo
never needs Node.

The roots are declared, in `repo-tasks.toml`:

    [javascript]
    roots = ["config/herdr-app"]

and each root is a folder owning its own `package.json`, `package-lock.json`, `biome.json` and any
`tsconfig*.json`. What this module shares is the discovery, the way the tools are run and the
messages when one is missing. What a root checks is the root's own business: Biome reads the
`biome.json` there (which can extend the shipped `biome-base.json`), and `tsc` is run once per
`tsconfig*.json` beside it, so a repo that wants a lenient pass and a stricter one for files it has
annotated writes two files and needs nothing from here.

The tools are npm packages pinned by the root's lockfile, installed into its own `node_modules/` by
`javascript.install` (`npm ci`) and never globally. See `contributing/javascript.md` for why these two
tools, and what was rejected."""

import shutil
from pathlib import Path

from invoke import Collection, Context, Exit, task

from .nextsteps import next_steps
from .projects import javascript_roots
from .requirements import NETWORK, requires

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
    for root in roots:
        # Inside the loop, never above it: preflighting unconditionally would turn "this repo has no
        # JavaScript" into a hard failure and cost the no-op contract the docstring promises.
        _require_tools(root)
        _npx(c, root, "biome check .")
        for config in _tsconfigs(root):
            _npx(c, root, f"tsc -p {config}")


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


# Explicit namespace, not Collection.from_module's auto-scan, for the reason dev_env.py gives:
# `js_check` and `js_apply` are published under `quality`, and the auto-scan would publish them a
# second time as `inv javascript.js-check`. One task, one name. The unnested `install` is the one
# thing this collection owns.
ns: Collection = Collection(install)
