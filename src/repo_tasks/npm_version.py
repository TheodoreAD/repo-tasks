"""Move a JavaScript root's `package.json` and `package-lock.json` to a version, with npm's own writer.

`python -m repo_tasks.npm_version <root> <semver>` is what `version.bump_version` puts in
bump-my-version's `pre_commit_hooks`, and `set_dev` calls `set_version` directly. It is a module and
not the `npm` command in the hook for one reason, measured on Windows: bump-my-version starts a hook
without a shell, and `CreateProcess` cannot find `npm`, which there is `npm.cmd` (`FileNotFoundError:
[WinError 2]`). Python's `shutil.which` resolves the real file, and `subprocess` runs a `.cmd` given
by its full name, so the same hook works on every OS.

Why `npm version` and not a text search and replace in the two files: a search for `"version": "X"`
in a lockfile also matches every dependency locked at the same number, and the two places the root's
own version sits differ in indentation. npm writes both and nothing else.

Not a task and not published: it has no `@task`, so `inv` never lists it. `repo_tasks/__init__.py`
does not import it, so running it with `-m` does not warn about a module found in `sys.modules`.
"""

import shutil
import subprocess
import sys
from pathlib import Path

_FILES = ("package.json", "package-lock.json")


def npm_version_command(npm: str, root: str, semver: str) -> list[str]:
    """The argument list. `--ignore-scripts` keeps a `version` lifecycle script from running in the
    middle of a bump, `--no-git-tag-version` leaves the commit and the tag to bump-my-version, and
    `--allow-same-version` makes a re-run (or a root already at the version) a no-op rather than an
    error. `--prefix` names the root, so no working-directory change is needed."""
    flags = ["--no-git-tag-version", "--allow-same-version", "--ignore-scripts"]
    return [npm, "--prefix", root, "version", semver, *flags]


def set_version(root: str, semver: str, *, stage: bool = False) -> None:
    """Write `semver` into the root's two files. With `stage`, `git add` them as well: bump-my-version
    stages only the files its own config lists, so without this the bump commit would leave them
    modified beside it. Raises `SystemExit` with a message where npm is missing or fails."""
    npm = shutil.which("npm")
    if npm is None:
        raise SystemExit(f"npm is not on PATH, so {root} cannot be moved to {semver}")
    done = subprocess.run(npm_version_command(npm, root, semver), capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise SystemExit(f"npm version {semver} failed in {root}:\n{done.stdout}{done.stderr}")
    if stage:
        paths = [(Path(root) / name).as_posix() for name in _FILES]
        staged = subprocess.run(["git", "add", "--", *paths], capture_output=True, text=True, check=False)
        if staged.returncode != 0:
            raise SystemExit(f"git add {' '.join(paths)} failed:\n{staged.stdout}{staged.stderr}")


def main(argv: list[str]) -> int:
    """`<root> <semver>`, staged: the form the bump hook uses."""
    if len(argv) != 2:
        print("usage: python -m repo_tasks.npm_version <root> <semver>", file=sys.stderr)
        return 2
    set_version(argv[0], argv[1], stage=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
