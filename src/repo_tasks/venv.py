"""Venv lifecycle tasks — never writes uv.lock. `deps.py` is the only module allowed to run
`uv lock`; every sync here passes --locked, so a stale/missing lock fails loudly instead of uv's
own default of silently rewriting it."""

import os
import re
import shutil
import sys
from pathlib import Path

from invoke import Context, Exit, task

from .nextsteps import next_steps
from .projects import python_floor
from .requirements import NETWORK, requires

_VENV_DIR = Path(".venv")
_PYTHON_VERSION_FILE = Path(".python-version")

_PYTHON_HELP = "Build .venv against this Python (e.g. 3.11), replacing it if it is on another version"


def venv_bin(venv: Path) -> Path:
    """Where a venv keeps its executables: `Scripts` on Windows, `bin` everywhere else."""
    return venv / ("Scripts" if sys.platform == "win32" else "bin")


def _project_dirs(start: Path) -> list[Path]:
    """`start` and its parents up to the repository root, or `start` alone outside a repository, so
    the search never reaches a `.venv` in a home directory."""
    for index, directory in enumerate((start, *start.parents)):
        if (directory / ".git").exists():
            return [start, *start.parents][: index + 1]
    return [start]


def expose_project_venv(start: Path | None = None) -> Path | None:
    """Put the project's `.venv` on this process's `PATH` and `VIRTUAL_ENV`, and return it, when
    nothing has activated it yet. Returns None when there is no venv or it is already active.

    The global `inv` runs a configs-only consumer, whose venv has the gate's tools but no invoke,
    so nothing had put it on `PATH`: every tool was "not found" with the venv fully synced. Fixed
    here rather than in a shell shim, so it holds however `inv` was started (decided 2026-11-29)."""
    for directory in _project_dirs((start or Path.cwd()).resolve()):
        venv = directory / ".venv"
        if (venv / "pyvenv.cfg").is_file():
            break
    else:
        return None
    bin_dir = str(venv_bin(venv))
    entries = os.environ.get("PATH", "").split(os.pathsep)
    active = os.environ.get("VIRTUAL_ENV")
    if active and Path(active).resolve() == venv and bin_dir in entries:
        return None
    os.environ["PATH"] = os.pathsep.join([bin_dir, *(entry for entry in entries if entry != bin_dir)])
    os.environ["VIRTUAL_ENV"] = str(venv)
    return venv


def _venv_python() -> str | None:
    """The `major.minor` .venv was built with, or None when there is no venv (or an unreadable one).

    Read out of `pyvenv.cfg`'s `version_info` rather than by running `.venv/bin/python -V`: no
    subprocess, and it still answers for a venv too broken to execute — which is one of the states
    worth reporting rather than crashing on."""
    cfg = _VENV_DIR / "pyvenv.cfg"
    if not cfg.exists():
        return None
    match = re.search(r"^version_info\s*=\s*(\d+\.\d+)", cfg.read_text(encoding="utf-8"), re.MULTILINE)
    return match.group(1) if match else None


def _register_github_path(bin_dir: Path) -> None:
    """CI's equivalent of direnv: GitHub Actions has no shell-hook mechanism, so a freshly-synced
    .venv/bin needs to be added to PATH explicitly for later steps' bare `inv <task>` calls (e.g.
    quality.check's ruff/pytest/basedpyright) to resolve it — appending to $GITHUB_PATH is the
    documented way a step extends PATH for the rest of the job. No-ops outside GitHub Actions
    (GITHUB_PATH unset), so this is always safe to call unconditionally after a sync."""
    github_path = os.environ.get("GITHUB_PATH")
    if not github_path:
        return
    with Path(github_path).open("a", encoding="utf-8") as f:
        f.write(f"{bin_dir.resolve()}\n")


@requires(NETWORK)
@task(
    help={
        "project": "Workspace member to sync (default: the whole workspace root)",
        "no_editable": "Install the project (and workspace members) non-editable — CI/docker mode",
        "no_dev": "Skip the dev dependency group — slim runtime-only install",
        "no_install_project": "Sync only third-party dependencies, skipping the local project entirely",
        "python": _PYTHON_HELP,
        "extra": "Include this optional-dependency extra; repeat for several (e.g. --extra store --extra api)",
        "group": "Include this dependency group; repeat for several",
    },
    iterable=["extra", "group"],
)
def sync(
    c: Context,
    project: str | None = None,
    no_editable: bool = False,
    no_dev: bool = False,
    no_install_project: bool = False,
    python: str | None = None,
    extra: list[str] | None = None,
    group: list[str] | None = None,
):
    """Sync .venv from uv.lock (uv sync --locked). Fails loudly on a stale or missing lock
    instead of silently rewriting it — run `inv deps.lock` first if that happens.

    `--project` narrows the sync to one workspace member's own dependencies (uv's `--package`),
    which is what a runtime image for that member wants: the root project's dependency tree has
    no business in it. Omitted, the behaviour is unchanged — the workspace root, as before.

    `--python` names the interpreter to build against. Omitted — the default, and what every
    existing caller gets — nothing is said and uv keeps whatever .venv already has, or picks the
    newest interpreter satisfying `requires-python` when there is no venv yet. Given a version, uv
    removes a venv on any other version and recreates it, in that order, so an interpreter it cannot
    obtain leaves the existing venv untouched rather than deleting it first and failing after.

    `--extra` and `--group` select what a runtime image needs from a project that keeps its
    deployable layers in extras — a deps layer wanting two of four, say, under `--no-dev`. Each is
    repeatable and passed to uv as given; neither is set by default, so no existing caller moves.
    There is deliberately no `--all-extras`: an image carrying every extra is the fat default this
    exists to avoid, and a project that wants them all can name them."""
    cmd = "uv sync --locked"
    if project:
        cmd += f" --package {project}"
    if python:
        cmd += f" --python {python}"
    cmd += "".join(f" --extra {name}" for name in extra or [])
    cmd += "".join(f" --group {name}" for name in group or [])
    if no_editable:
        cmd += " --no-editable"
    if no_dev:
        cmd += " --no-dev"
    if no_install_project:
        cmd += " --no-install-project"
    c.run(cmd, echo=True)
    _register_github_path(venv_bin(_VENV_DIR))


@task(pre=[sync])
def create(c: Context):
    """Create/refresh .venv from uv.lock — the first-time-after-clone entrypoint."""


@task
def delete(c: Context):
    """Remove .venv."""
    if not _VENV_DIR.exists():
        print("[venv.delete] .venv not present — nothing to clean")
        return
    shutil.rmtree(_VENV_DIR)
    print("[venv.delete] .venv removed")


@task
def check(c: Context):
    """Report whether the interpreter this project declares in `requires-python` is the one its
    `.venv` was built with, and the one any `.python-version` pins. Reads only — exits nonzero when
    either disagrees, naming the fix for each (`venv.recreate`, `venv.pin`). Both can be wrong at
    once, and both are reported before it exits.

    `.python-version` is optional and its absence is never a finding; a repo that has one is
    asserting an interpreter in two places, and the copy that is not derived is the one that drifts.

    The mismatch is silent by construction and outlives whatever caused it: uv builds a venv with
    the newest interpreter satisfying the floor, so a repo declaring `>=3.11` gets 3.14 and every
    local run — pytest included — exercises a version no consumer is promised. Since `configs.pull`
    started deriving `pythonVersion` from the same declaration, the type checker and the test run
    disagree about which Python this project is, which is the state worth being able to see.

    Deliberately not in `quality.check`. CI's gate job builds its venv from whatever uv picks and
    would fail this on every run, and a developer's local interpreter choice is not something a
    shared gate should have an opinion about — the four-interpreter unit matrix is what actually
    holds `requires-python` to its claim."""
    declared = python_floor()
    actual = _venv_python()
    if declared is None:
        print("[venv.check] no requires-python declared — nothing to check against")
        return
    if actual is None:
        print(f"[venv.check] no .venv (this project declares Python {declared})")
        next_steps("inv venv.create")
        raise Exit(code=1)
    steps: list[str] = []
    if actual == declared:
        print(f"[venv.check] .venv is on Python {actual}, as declared")
    else:
        print(f"[venv.check] .venv is on Python {actual}, but this project declares {declared}")
        steps.append(f"inv venv.recreate  # rebuild .venv on Python {declared}")

    # Only when the file exists: it is optional, and a repo without one is not misconfigured.
    # A repo that has one, though, is asserting an interpreter twice, and the copy that is not
    # derived is the one that drifts — which is how a sibling ended up pinning 3.14 while declaring
    # >=3.11.
    pinned = _PYTHON_VERSION_FILE.read_text(encoding="utf-8").strip() if _PYTHON_VERSION_FILE.exists() else None
    if pinned is not None and pinned != declared:
        print(f"[venv.check] .python-version pins {pinned}, but this project declares {declared}")
        steps.append(f"inv venv.pin  # rewrite .python-version as {declared}")

    if not steps:
        return
    next_steps(*steps)
    raise Exit(code=1)


@requires(NETWORK)
@task(help={"python": "Rebuild against this Python instead of the floor this project declares"})
def recreate(c: Context, python: str | None = None):
    """Rebuild .venv against the Python this project declares in `requires-python` — the fix
    `venv.check` names, and the way to move a venv that was created on the wrong interpreter.

    Not `delete` then `create`: uv resolves the interpreter first and only then swaps the venv, so a
    version it cannot obtain leaves the existing one intact (measured — a request below the declared
    floor is refused outright, with the old venv still in place), whereas deleting first would strand
    the project with no venv and no `inv` in it. `venv.delete` stays for actually wanting it gone.

    Nothing calls this on your behalf. `venv.create` still lets uv choose, because that is what CI's
    unit matrix steers through `setup-uv`'s `python-version` — a floor hardcoded there would quietly
    collapse four interpreters into four runs of the same one."""
    target = python or python_floor()
    if target is None:
        raise Exit("[venv.recreate] this project declares no requires-python — name a version with --python")
    sync(c, python=target)
    print(f"[venv.recreate] .venv is on Python {target}")


@task
def pin(c: Context):
    """Write `.python-version` from the floor this project declares in `requires-python`.

    A fourth reader of that one declaration, alongside `pythonVersion` in the shipped
    pyrightconfig, `venv.recreate`'s interpreter, and ruff's own inference — see
    `projects.python_floor`. Hand-writing this file is what lets it drift from the thing it is
    supposed to restate, which has already happened once in this family.

    Regeneration is deliberate and standalone: the output is committed, never gitignored as
    reproducible, and nothing in `check`/`precommit` calls this. A pinned interpreter is a fact
    about the repo that a reviewer should see change in a diff.

    [PITFALL: `UV_PYTHON` in the environment **overrides this file** — uv reports it as an explicit
    request and resolves it ahead of `.python-version`. Measured 2026-08-30 on uv 0.11.19: with
    `UV_PYTHON=3.14` exported, a project pinned to 3.11 still has its venv destroyed and rebuilt at
    3.14 by a bare `uv run`; with it unset, the same venv survives untouched. So this task is
    prevention for CI, containers and machines without that export, and is inert wherever it is set
    — which is why it says so rather than reporting success into a shell where it will not take.]"""
    declared = python_floor()
    if declared is None:
        print("[venv.pin] no requires-python declared — nothing to pin")
        return

    existing = _PYTHON_VERSION_FILE.read_text(encoding="utf-8").strip() if _PYTHON_VERSION_FILE.exists() else None
    if existing == declared:
        print(f"[venv.pin] .python-version already pins {declared}")
    else:
        _ = _PYTHON_VERSION_FILE.write_text(f"{declared}\n", encoding="utf-8", newline="\n")
        was = f" (was {existing})" if existing else ""
        print(f"[venv.pin] .python-version pins {declared}{was}")

    if override := os.environ.get("UV_PYTHON"):
        print(f"[venv.pin] UV_PYTHON={override} is set and overrides this file — uv will still use {override} here")


@requires(NETWORK)
@task(help={"wheel": "Path (or glob) to the already-built wheel to install"})
def install_wheel(c: Context, wheel: str = "dist/*.whl"):
    """Install an already-built wheel into .venv with --no-deps. Pairs with a deps-only sync
    (venv.sync --no-install-project): adds only the project package on top, never re-resolving or
    touching any dependency that sync already installed."""
    c.run(f"uv pip install --no-deps {wheel}", echo=True)
