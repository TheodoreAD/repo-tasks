"""Finding and running the script of an agent skill that a task can use and does not need.

Two skills write what a release says to people: `pr-scribe` describes a pull request from its diff,
and `release-herald` drafts the release notes. Both ship as one stdlib Python script inside the
skill's folder, so using one is running a file, not depending on a package. **Neither is a
requirement**: a task asks `find` first, does what it always did when the answer is None, and says in
one line what it left out (`say_skipped`).

Where a skill lives is the `skills` CLI's layout: the repository's own install folders first, then
the same two under the home directory. A variable naming the script outright wins over both, for a
checkout of the skill under development and for a test's fake.
"""

import os
import sys
from dataclasses import dataclass
from pathlib import Path

from invoke import Context, Result

from .shell import quote, quote_program

_INSTALL_FOLDERS = (".agents", ".claude")


@dataclass(frozen=True)
class SkillScript:
    """One skill's script: the skill's name, its file under `scripts/`, and the variable that names a
    script to use instead of an installed one."""

    skill: str
    file: str
    variable: str


PR_SCRIBE = SkillScript("pr-scribe", "pr_scribe.py", "REPO_TASKS_PR_SCRIBE")
RELEASE_HERALD = SkillScript("release-herald", "herald.py", "REPO_TASKS_RELEASE_HERALD")


def find(script: SkillScript) -> Path | None:
    """Where the script is, or None when the skill is not installed.

    A variable that names a missing file is None too, not a fall through to an installed copy: whoever
    set it asked for that file, and running another one silently is the surprising answer. It also
    makes the variable the way to switch a skill off."""
    named = os.environ.get(script.variable)
    if named:
        path = Path(named).expanduser()
        return path.absolute() if path.is_file() else None
    for base in (Path.cwd(), Path.home()):
        for folder in _INSTALL_FOLDERS:
            path = base / folder / "skills" / script.skill / "scripts" / script.file
            if path.is_file():
                return path
    return None


def say_skipped(script: SkillScript, what: str) -> None:
    """The one line a task prints when it goes on without the skill."""
    named = os.environ.get(script.variable)
    why = f"{script.variable} names no file ({named})" if named else f"the {script.skill} skill is not installed"
    print(f"[{script.skill}] {why}: {what}")


def run(c: Context, path: Path, *args: str) -> Result:
    """Run the script with this interpreter and hand back the result, whatever it exited with: 1 and 2
    are answers here (a person has to act, it could not run), and the caller says what each means.

    `encoding`, because both scripts write UTF-8 to a pipe on every OS and invoke would otherwise
    decode it as the platform's own code page."""
    line = " ".join([quote_program(sys.executable), *(quote(arg) for arg in (path.as_posix(), *args))])
    return c.run(line, echo=True, warn=True, encoding="utf-8")


def command(path: Path, *args: str) -> str:
    """The same call as a line for a person to copy: `python` rather than this interpreter's path, and
    plain double quotes around anything with a space, which bash, PowerShell and cmd.exe all read."""
    python = "python" if os.name == "nt" else "python3"
    return " ".join([python, *(f'"{arg}"' if " " in arg else arg for arg in (path.as_posix(), *args))])
