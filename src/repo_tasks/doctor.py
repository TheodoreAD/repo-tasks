"""Is this checkout set up so repo-tasks works the way it is meant to? One line per question, a fix
for each that is not fine, and a non-zero exit when one is broken.

`inv doctor` is the one command a developer or an agent runs when a task misbehaves and the message
does not say why. It composes answers other modules already own and adds none of its own: the venv
reader is `venv.py`'s, the drift report is `configs.py`'s, the roots and the mode are `projects.py`'s.
Modelled on `mise doctor`, the only one of seven task runners read for this that has such a command
(see `plans/2026-12-13-ux-pass-on-repo-tasks-the-backbone-of-the-python-repos.md`): it says what is in
use and prints the fix beside each warning.

Read-only, offline and fast, so it is safe to run anywhere and to run first. The subprocesses are
`uv lock --check`, which the gate already runs offline, and each layered tool's own report of the
settings it resolved (`layering_probes.py`), which is how a base that exists and is not read is told
from one that is."""

import os
import shutil
import sys
import tomllib
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as installed_version
from pathlib import Path

from invoke import Context, Exit, task

import repo_tasks
from repo_tasks_pytest import full_speed

from .configs import drift_summary
from .javascript import lock_problems
from .layering import GITIGNORE_FIX, REPO_TASKS_DIR, gitignore_hides_repo_tasks
from .layering_probes import layering_probes
from .ledger import default_ledger, describe
from .ledger import enabled as ledger_enabled
from .nextsteps import next_steps
from .projects import heavy_tests, javascript_roots, mode, python_floor, selection_rules
from .related import heavy_problems, rules_problems
from .runner import FailureNoteLocal, ReportingLocal, enabled
from .venv import venv_python


@dataclass(frozen=True)
class Finding:
    """One answer: how it is, in words, and what to run when that is not fine."""

    level: str  # "ok", "warn" or "fail"
    what: str
    fix: str | None = None


def _own_name() -> str | None:
    pyproject = Path("pyproject.toml")
    if not pyproject.is_file():
        return None
    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError:
        return None
    project = data.get("project")
    return str(project["name"]) if isinstance(project, dict) and "name" in project else None


def _running_copy() -> Finding:
    try:
        version = installed_version("repo-tasks")
    except PackageNotFoundError:
        version = "unknown"
    return Finding("ok", f"repo-tasks {version}, running from {Path(repo_tasks.__file__).resolve().parent}")


def _mode_findings() -> list[Finding]:
    if mode() == "global":
        return [Finding("ok", "mode: global (no pyproject.toml here, so no venv is kept; the shipped configs apply)")]
    findings = [Finding("ok", "mode: repo (pyproject.toml here, so repo-tasks is a pinned dev dependency in .venv)")]
    venv = Path(".venv")
    if not (venv / "pyvenv.cfg").is_file():
        findings.append(Finding("fail", "no .venv in this project", "inv venv.sync"))
        return findings
    running = Path(repo_tasks.__file__).resolve()
    # This repo develops repo-tasks itself, from its own source tree: running outside .venv is normal.
    if not running.is_relative_to(venv.resolve()) and _own_name() != "repo-tasks":
        findings.append(
            Finding(
                "warn",
                "this run is not the project's own repo-tasks but another copy (the global tool?), so the version "
                "the lock pins is not the one that ran",
                "inv venv.sync, then run `inv` with the project's venv first on PATH (direnv does it)",
            )
        )
    floor, actual = python_floor(), venv_python()
    if floor is not None and actual is not None and floor != actual:
        findings.append(
            Finding("warn", f".venv is on Python {actual}, but requires-python declares {floor}", "inv venv.recreate")
        )
    return findings


def _runner_finding(c: Context) -> Finding:
    """Whether the namespace that ran this was wired with `runner.configure`. Without it the two
    dials, report mode and the failure line, are silently off however the environment is set: the
    failure `contributing/quality-gate.md` records as "nothing says so"."""
    installed: object
    try:
        installed = c.config["runners"]["local"]
    except KeyError:
        installed = None
    if installed is ReportingLocal:
        return Finding("ok", "output: report mode (REPO_TASKS_RUN_REPORT is set), one line per step and a verdict")
    if installed is FailureNoteLocal:
        return Finding("ok", "output: invoke's own, plus a last line naming a command that failed (report mode off)")
    asked = " (and REPO_TASKS_RUN_REPORT is set, which does nothing here)" if enabled() else ""
    return Finding(
        "warn",
        f"output: stock invoke; this namespace never called `runner.configure`{asked}, so neither the failure line "
        "nor report mode is active",
        "add `runner.configure(namespace)` to this repo's tasks module",
    )


def _lock_finding(c: Context) -> Finding | None:
    if not Path("uv.lock").is_file():
        return None
    if c.run("uv lock --check", hide=True, warn=True).ok:
        return Finding("ok", "uv.lock matches pyproject.toml")
    return Finding("fail", "uv.lock does not match pyproject.toml", "inv deps.lock")


def _drift_findings() -> list[Finding]:
    drift = drift_summary()
    findings: list[Finding] = []
    if drift.config_files:
        findings.append(
            Finding(
                "warn",
                f"shipped configs behind: {', '.join(drift.config_files)}",
                "inv configs.diff, then inv configs.pull",
            )
        )
    findings.extend(Finding("warn", str(inactive), "inv configs.migrate") for inactive in drift.inactive_layering)
    if drift.missing_deps:
        findings.append(
            Finding(
                "warn",
                f"dev group lacks: {', '.join(drift.missing_deps)}",
                "inv configs.ensure-deps, then inv deps.lock and inv venv.sync",
            )
        )
    return findings or [Finding("ok", "shipped configs and the dev group are current")]


def _layering_findings(c: Context) -> list[Finding]:
    """Whether each layered tool loads its base, from the tool's own report (`layering_probes.py`),
    and whether git would hide the folder the bases sit in."""
    findings = [Finding(probe.level, probe.what, probe.fix) for probe in layering_probes(c, shutil.which)]
    if Path(REPO_TASKS_DIR).is_dir() and gitignore_hides_repo_tasks(c):
        findings.append(Finding("warn", f".gitignore hides new files in {REPO_TASKS_DIR}/", GITIGNORE_FIX))
    return findings


def _javascript_findings() -> list[Finding]:
    roots = javascript_roots()
    if not roots:
        return []
    if shutil.which("node") is None or shutil.which("npx") is None:
        return [Finding("fail", "JavaScript roots are declared but node and npx are not on PATH", "install Node.js")]
    findings: list[Finding] = []
    for root in roots:
        findings.append(
            Finding("ok", f"JavaScript root {root}: tools installed")
            if (Path(root) / "node_modules" / ".bin").is_dir()
            else Finding("fail", f"JavaScript root {root}: tools not installed", "inv javascript.install")
        )
        # Read from the files, so the answer is the one `javascript.lock-check` gives in the gate.
        drift = lock_problems(Path(root))
        findings.append(
            Finding("ok", f"JavaScript root {root}: package.json and package-lock.json agree")
            if not drift
            else Finding(
                "fail",
                f"JavaScript root {root}: {drift[0]}" + (f" (and {len(drift) - 1} more)" if len(drift) > 1 else ""),
                "inv javascript.lock-check, then `npm install --package-lock-only --ignore-scripts` in the root",
            )
        )
    return findings


def _heavy_findings() -> list[Finding]:
    """Whether each `[test] heavy` entry in repo-tasks.toml names a unit-tier test file. One that
    names none holds nothing back and reads as if it did, so it is the one thing here worth a line
    when everything else about the list is fine."""
    try:
        rules = selection_rules()
        declared = heavy_tests()
    except ValueError as error:
        return [Finding("fail", str(error), "fix that key of `[test]` in repo-tasks.toml")]
    problems = [*rules_problems(Path(), rules), *heavy_problems(Path(), declared, rules.tiers)]
    if problems:
        return [Finding("warn", problem, "fix or remove that entry in repo-tasks.toml") for problem in problems]
    if not declared:
        return []
    entries = "entry" if len(declared) == 1 else "entries"
    return [Finding("ok", f"heavy tests: {len(declared)} {entries} in repo-tasks.toml, each naming a unit-tier test")]


def _ledger_findings() -> list[Finding]:
    """What the capacity ledger holds, once this machine has switched it on, and nothing before:
    a feature that is off has no state to report. Read-only: it never creates the directory."""
    if not ledger_enabled():
        return []
    shared = default_ledger()
    holders = shared.holders()
    who = "".join(f"; {holder.get('label')} (pid {holder.get('pid')})" for holder in holders)
    look = shared.warmth()
    heat = f", {describe(look)}" if look else ""
    return [
        Finding(
            "ok",
            f"capacity ledger on: {sum(shared.claimed())} of {shared.capacity()} workers spent, "
            f"{len(holders)} holding{who}{heat} ({shared.directory})",
        )
    ]


def _full_speed_findings(platform: str = sys.platform) -> list[Finding]:
    """Whether test runs ask Windows for every core, and what decided it. Nothing off Windows,
    where there is no such question."""
    if platform != "win32":
        return []
    on, by = full_speed.setting(os.environ, Path())
    state = "on" if on else "off"
    return [Finding("ok", f"full speed for test runs (Windows power throttling lifted): {state}, by {by}")]


@task
def doctor(c: Context):
    """Check this checkout is set up for repo-tasks, one line per question, with a fix beside each
    problem. Read-only and offline; exits 1 when something is broken. Run it first when a task
    misbehaves and its message does not say why."""
    findings = [_running_copy(), *_mode_findings(), _runner_finding(c)]
    if mode() == "repo":
        lock = _lock_finding(c)
        if lock is not None:
            findings.append(lock)
        findings.extend(_drift_findings())
    findings.extend(_layering_findings(c))
    findings.extend(_javascript_findings())
    findings.extend(_heavy_findings())
    findings.extend(_ledger_findings())
    findings.extend(_full_speed_findings())
    marks = {"ok": "ok  ", "warn": "warn", "fail": "FAIL"}
    for finding in findings:
        print(f"[doctor] {marks[finding.level]} {finding.what}")
    fixes = list(dict.fromkeys(finding.fix for finding in findings if finding.fix))
    if fixes:
        next_steps(*fixes)
    if any(finding.level == "fail" for finding in findings):
        raise Exit(code=1)
