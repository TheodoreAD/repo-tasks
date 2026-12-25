"""Carrying a release or a hotfix back onto the branch that has to know about it, and keeping that
branch's version right while doing so.

`gitflow.py` finalizes a release by tagging the trunk and then opening a pull request that brings the
trunk back into `develop` (or, for a hotfix, into an open release branch). Until this module that
pull request's branch was cut from the *trunk*, so what it proposed was "replace the target with the
trunk", and its version line was whatever the trunk held: a released number, on a branch holding
unreleased work. This cuts the branch from the *target* instead and merges the tag into it, which is
what nvie's "merge back" means, and settles the version file afterwards by one rule:

**The later version wins, and `develop` never ends below the development version after the release.**
Order is `Version.key()`'s, so a release can never take a branch backwards and a hotfix can never
move a release candidate to a patch number.

Everything here is plain git and no `gh`, so the real behaviour is tested against local repositories
(`tests/integration/test_gitflow_lab.py`) rather than assumed from command strings.
"""

import re
from pathlib import Path

from invoke import Context

from .projects import current_branch, next_part
from .refusal import Refusal
from .shell import quote
from .version import Version, current_version, later, next_development, set_version

# The two spellings of one version a repo's files hold: PEP 440 (`1.4.0rc1`, `1.4.0.dev0`) in
# pyproject.toml and SemVer 2 (`1.4.0-rc.1`, `1.4.0-dev.0`) in a chart or a package.json.
_VERSION = re.compile(r"\d+\.\d+\.\d+(?:rc\d+|-rc\.\d+)?(?:\.dev\d+|-dev\.\d+)?")


def _as_pep440(text: str) -> str:
    return text.replace("-rc.", "rc").replace("-dev.", ".dev")


def _version_of(line: str) -> Version | None:
    found = _VERSION.search(line)
    if found is None:
        return None
    try:
        return Version.parse(_as_pep440(found.group()))
    except ValueError:
        return None


def _later_side(ours: str, theirs: str) -> str | None:
    """The one of two lines that differ only by a version, the one holding the later version; the
    first when the versions tie. None when they differ by anything else, or hold no version."""
    if _VERSION.sub("V", ours) != _VERSION.sub("V", theirs):
        return None
    a, b = _version_of(ours), _version_of(theirs)
    if a is None or b is None:
        return None
    return theirs if b.key() > a.key() else ours


# One conflict block, with or without diff3's base section. Lines end in \n or \r\n, and the ^ anchors are
# per line, so a marker inside a line is never one.
_BLOCK = re.compile(
    r"^<<<<<<< [^\n]*\n(?P<ours>.*?)(?:^\|\|\|\|\|\|\| [^\n]*\n.*?)?^=======\r?\n(?P<theirs>.*?)^>>>>>>> [^\n]*\n",
    re.MULTILINE | re.DOTALL,
)
# What is left of a block this could not read. `=======` alone is not looked for: a setext heading is
# made of it.
_LEFTOVER = re.compile(r"^(<<<<<<< |>>>>>>> )", re.MULTILINE)


def _settle_block(ours: list[str], theirs: list[str]) -> list[str] | None:
    """The lines to keep for one block: each pair's later side, or None if any pair is more than a
    version or the sides are not the same length."""
    if len(ours) != len(theirs):
        return None
    chosen = [_later_side(mine, other) for mine, other in zip(ours, theirs, strict=True)]
    return None if None in chosen else [line for line in chosen if line is not None]


def resolve_version_conflicts(text: str) -> str | None:
    """`text` with every merge-conflict block settled by taking the later version, or None when any
    block is more than a version (so a person has to look) or a marker is left unread.

    A block is settled only when both sides have the same number of lines and each pair of lines
    differs by nothing but the version in it. That is the whole of what is automatic: a conflict in a
    dependency list or a changelog is never guessed at, which is the reason this is not
    `git merge -X ours`."""
    unsettled = False

    def settle(block: re.Match[str]) -> str:
        nonlocal unsettled
        chosen = _settle_block(block["ours"].splitlines(keepends=True), block["theirs"].splitlines(keepends=True))
        if chosen is None:
            unsettled = True
            return block.group()
        return "".join(chosen)

    settled = _BLOCK.sub(settle, text)
    return None if unsettled or _LEFTOVER.search(settled) else settled


def _unmerged(c: Context) -> list[str]:
    return c.run("git diff --name-only --diff-filter=U", hide=True).stdout.split()


def _settle_conflicts(c: Context, tag: str, target: str, sync_branch: str, original: str, resume: str) -> None:
    """Resolve what the merge left, or put everything back and say how to do it by hand. `resume` is how
    the caller is run again: it takes the resolved branch from there, so the version is settled and the
    pull request opened by the same code as when nothing conflicts."""
    files = _unmerged(c)
    resolved: dict[str, str] = {}
    stuck: list[str] = []
    for name in files:
        try:
            with Path(name).open(encoding="utf-8", newline="") as handle:
                settled = resolve_version_conflicts(handle.read())
        except (OSError, UnicodeDecodeError):  # a file one side deleted, or a binary one
            settled = None
        if settled is None:
            stuck.append(name)
        else:
            resolved[name] = settled
    if stuck or not files:
        c.run("git merge --abort", echo=True, warn=True)
        c.run(f"git checkout {quote(original)}", echo=True)
        c.run(f"git branch -D {quote(sync_branch)}", echo=True, warn=True)
        what = ", ".join(stuck) if stuck else "(git reported a failed merge with no conflicted file)"
        raise Refusal(
            f"merging {tag} into {target} conflicts in more than a version line: {what}. The sync was abandoned "
            f"and its branch removed, and the checkout is back on {original}; {tag} is already tagged and pushed, "
            f"and the finished branch is kept, so only the way back into {target} is open. To finish by hand: "
            f"`git checkout -b {sync_branch} origin/{target}`, `git merge {tag}`, resolve the files (for a version "
            f"line keep either one), `git add` them, `git commit --no-edit`, then {resume}, which settles the "
            "version, opens the pull request and removes the finished branch. A squash-merged release is the usual "
            "cause: it left no ancestry, so every line develop changed since the cut conflicts "
            "(contributing/release-flow.md)"
        )
    for name, settled in resolved.items():
        with Path(name).open("w", encoding="utf-8", newline="") as handle:
            _ = handle.write(settled)
    c.run("git add -- " + " ".join(quote(name) for name in resolved), echo=True)
    c.run("git commit --no-edit", echo=True)


def settle_version(c: Context, before: str, tag: str, develop: bool, group: str | None) -> str:
    """After a merge, put the version file on the later of what the branch held before and what the
    merge brought, and on a development branch not below the version after `tag`. Writes at most one
    commit, and none when the file already says it. Returns the version the file holds."""
    after = current_version(c, group=group)
    chosen = later(before, after)
    if develop:
        chosen = later(chosen, next_development(tag.removeprefix("v"), next_part()))
    if chosen != after:
        return set_version(c, chosen, group=group)
    return after


def _finished_by_hand(c: Context, tag: str, sync_branch: str) -> bool:
    """Whether `sync_branch` already holds the merge, from an earlier run or a person who resolved its
    conflict; checks it out if so. One on origin wins, being what a pull request would show. A local
    one is kept only when it contains the tag: cutting it again would throw a resolution away."""
    if c.run(f"git ls-remote --heads origin {quote(sync_branch)}", hide=True).stdout.strip():
        c.run(f"git fetch origin {quote(sync_branch)}", echo=True)
        c.run(f"git checkout -B {quote(sync_branch)} origin/{quote(sync_branch)}", echo=True)
        if not c.run(f"git merge-base --is-ancestor {quote(tag)} HEAD", hide=True, warn=True).ok:
            raise Refusal(
                f"{sync_branch} is on origin but does not contain {tag}, so it is not the sync. If nobody needs "
                f"it: `git push origin --delete {sync_branch}`, then re-run this"
            )
        return True
    local = f"refs/heads/{sync_branch}"
    if not c.run(f"git merge-base --is-ancestor {quote(tag)} {quote(local)}", hide=True, warn=True).ok:
        return False
    c.run(f"git checkout {quote(sync_branch)}", echo=True)
    return True


def merge_into(
    c: Context, tag: str, target: str, sync_branch: str, develop: bool, group: str | None, resume: str
) -> str:
    """Cut `sync_branch` from `origin/<target>`, merge `tag` into it, and settle the version file.
    Leaves the checkout on `sync_branch`, ready to push; returns the version it holds.

    `develop` says the target is the development branch, whose version must also be moved on to the
    next development version. A conflict that is only a version line is resolved by the later
    version, and any other conflict puts the checkout back as it was and raises with the recovery, which
    ends in `resume`. A branch that already holds the merge is taken as it is and only its version is
    settled: whoever resolved a conflict by hand cannot be expected to know the rule."""
    original = current_branch(c)
    c.run(f"git fetch origin {quote(target)}", echo=True)
    c.run(f"git checkout --detach origin/{quote(target)}", echo=True)
    before = current_version(c, group=group)
    if _finished_by_hand(c, tag, sync_branch):
        return settle_version(c, before, tag, develop, group)
    c.run(f"git branch -D {quote(sync_branch)}", hide=True, warn=True)
    c.run(f"git checkout -b {quote(sync_branch)} origin/{quote(target)}", echo=True)
    message = quote(f"Merge {tag} into {target}")
    if not c.run(f"git merge --no-ff -m {message} {quote(tag)}", echo=True, warn=True).ok:
        _settle_conflicts(c, tag, target, sync_branch, original, resume)
    return settle_version(c, before, tag, develop, group)
