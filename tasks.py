"""Dogfoods this repo's own quality tasks against itself — the exact same wiring
every consumer repo uses (see README.md)."""

import difflib
from pathlib import Path

from invoke import Context, Exit, task

from repo_tasks import ns
from repo_tasks.configs import PROMOTABLE_FILES, repo_path, restore_derived_lines

__all__ = ["ns"]


@task(
    help={
        "file": f"The one config file to write root -> package, required with --apply ({', '.join(PROMOTABLE_FILES)})",
        "apply": "Write root -> package for --file (default: print-only diff of every file)",
    }
)
def promote(c: Context, file: str | None = None, apply: bool = False):
    """Diff this repo's own config files against src/repo_tasks/configs/* (the shipped baseline) —
    the copied ones at the root, the bases in `.repo-tasks/` — print-only by default; `--apply --file
    <name>` writes that one file repo -> package once a tuning is ready to ship to every consumer.
    Never more than the file named: the print-only diff lists everything that differs so a second
    in-flight tuning is seen, not promoted alongside. The other direction from `configs.pull`: this
    repo is the one place root and package are allowed to diverge in-flight (see AGENTS.md). The layered files this repo
    owns at the root (ruff.toml, dprint.json, pyrefly.toml) extend the bases and are not promoted.

    The lines `configs.pull` derives per consumer never promote — they are resolved against
    whichever repo ran the pull, so shipping this one's values back as canonical would put this
    repo's Python floor into every consumer's config. `restore_derived_lines` puts them back to the
    package's own values first, and refuses outright when the two sides disagree about whether such
    a line is there at all."""
    package_dir = Path("src/repo_tasks/configs")
    if file is not None and file not in PROMOTABLE_FILES:
        raise Exit(f"[configs.promote] --file must be one of {', '.join(PROMOTABLE_FILES)}, got {file!r}")
    if apply:
        if file is None:
            raise Exit("[configs.promote] --apply writes exactly one file — name it with --file <name>")
        package_path = package_dir / file
        package_text = package_path.read_text(encoding="utf-8") if package_path.exists() else ""
        promotable = restore_derived_lines(repo_path(file).read_text(encoding="utf-8"), package_text)
        if promotable is None:
            raise Exit(
                f"[configs.promote] {file}: root and package disagree about a line configs.pull derives "
                "per consumer — promote it by hand, or run `inv configs.pull` first if the root copy is stale"
            )
        if package_text == promotable:
            print(f"[configs.promote] {file} already matches package")
            return
        package_path.write_text(promotable, encoding="utf-8", newline="\n")
        print(f"[configs.promote] {file}: root -> package")
        return
    changed = False
    for name in PROMOTABLE_FILES if file is None else [file]:
        package_path = package_dir / name
        package_text = package_path.read_text(encoding="utf-8") if package_path.exists() else ""
        # The derived lines are normalized out of the comparison too, so a repo whose floor differs
        # from the packaged placeholder does not report drift on every run with nothing to promote.
        repo_text = repo_path(name).read_text(encoding="utf-8")
        root_text = restore_derived_lines(repo_text, package_text) or repo_text
        if root_text == package_text:
            continue
        changed = True
        print(f"[configs.promote] {name} differs:")
        lines = difflib.unified_diff(
            package_text.splitlines(keepends=True),
            root_text.splitlines(keepends=True),
            fromfile=f"{name} (package)",
            tofile=f"{name} (root)",
        )
        print("".join(lines))
    if not changed:
        print("[configs.promote] root already matches package")


# Added into the shipped `configs` collection rather than as a top-level task: `promote` is the
# other direction of `configs.pull` and reads as one subject with two verbs. It stays out of the
# package itself (see configs.py) — this is repo-tasks' own tasks.py, so the task exists only here.
#
# No cast: invoke-stubs types `Collection.collections` as `Lexicon[Collection]`, so the lookup comes
# back typed. (`promote` itself is a properly typed Task thanks to the same stubs — see the quality
# dependency group.)
ns.collections["configs"].add_task(promote, name="promote")
