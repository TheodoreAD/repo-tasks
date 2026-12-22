"""Trunk-based releasing: bump on the trunk, tag it, push. No release branch, no `develop`.

The sibling of `gitflow.py`, and the `-flow` suffix is the class marker — both modules implement a
git branching model, and a third (`githubflow`, `gitlabflow`) would join them by the same naming.
Which one a repo uses is a property of the repo, so the two never both apply; nothing here is a mode
of `gitflow`, and `inv --list` advertising twelve gitflow tasks in a repo with no `develop` is
exactly what having a second namespace avoids.

One task, because that is genuinely all this model is. Where gitflow spends a branch, a PR and an rc
cycle stabilising a release, trunk-based development ships whatever is on the trunk once it is
green — so `cut` bumps and tags, locally, and stops. Both publishing steps live in `release.py` and
are deliberate acts of their own: `release.push-tag` sends the tag, `release.create` turns it into a
GitHub Release. See that module for why they are not here.

**A protected trunk** cannot take the bump commit or the tag from a local `cut`, so `cut --pr`
branches `release/<version>` off the trunk, bumps there, and opens the pull request; `finalize` tags
the commit that pull request left on the trunk once someone has merged it. A trunk has no second
branch to bring the release back into, so unlike gitflow there is no sync, no development version and
no need for a merge commit: squash is right here, and the version file always names the last release.

No rc cycle here by construction. A release candidate needs somewhere to live while it stabilises,
and the whole point of this model is that there is no such place — a repo that wants one wants
gitflow.
"""

from invoke import Context, task

from . import pullrequest

# Patching an old release is the one part of gitflow a trunk repository needs as well, and it needs
# nothing of `develop`: a support line is cut from a tag on the trunk, patched through its own pull
# requests and never reconverges. These are gitflow's public tasks under the same names in this
# namespace, so a trunk repository never has to list a gitflow it does not use.
from .gitflow import support_hotfix_finalize, support_hotfix_finish, support_hotfix_start, support_start
from .nextsteps import next_steps
from .projects import current_branch, trunk_branch
from .requirements import GH, NETWORK, requires
from .version import bump_version, current_version, next_version


def _require_clean_tree(c: Context) -> None:
    """A bump commits every file the version appears in, so an unrelated staged or modified file
    would ride along in the release commit under a message describing only the bump."""
    if c.run("git status --porcelain", hide=True).stdout.strip():
        raise ValueError("working tree is not clean — commit or stash before cutting a release")


def _require_in_sync(c: Context, branch: str) -> None:
    """Refuse to tag a trunk that is behind its remote.

    The tag would name a commit that is not what the remote calls the release, and unlike a
    misnamed branch that cannot be cleanly undone once anything has fetched it.
    """
    c.run("git fetch --quiet origin", echo=True)
    behind = c.run(f"git rev-list --count {branch}..origin/{branch}", hide=True).stdout.strip()
    if behind != "0":
        raise ValueError(f"{branch} is {behind} commit(s) behind origin/{branch} — pull before cutting a release")
    ahead = c.run(f"git rev-list --count origin/{branch}..{branch}", hide=True).stdout.strip()
    if ahead != "0":
        print(f"[trunkflow.cut] {branch} is {ahead} commit(s) ahead of origin — they ship in this release")


@requires(NETWORK)
@task(
    help={
        "bump": "Version part to bump: major, minor or patch",
        "branch": "The trunk to release from (default: this repo's trunk)",
        "group": "Version group to bump (default: the repo's own root project)",
        "push": "Push the branch and tag as well. Off by default -- see the docstring",
        "pr": "A protected trunk: bump on release/<version> and open a pull request, tag with `finalize`",
        "title": "(--pr) The pull request's title (default: a placeholder)",
        "body_file": "(--pr) A file holding the pull request's description (default: a placeholder)",
    }
)
def cut(
    c: Context,
    bump: str = "minor",
    branch: str | None = None,
    group: str | None = None,
    push: bool = False,
    pr: bool = False,
    title: str | None = None,
    body_file: str | None = None,
):
    """Bump the version on the trunk and tag it, locally.

    Straight to a final version — no release candidate, since this model has no branch to stabilise
    one on.

    **Nothing is pushed unless you ask.** Across this ecosystem the tag push *is* the release gate:
    requests, flask and httpx all publish on a tag push, and PyPA's own guide tells you to push a
    tagged commit to publish. So a bump that pushed its own tag would make publication a side effect
    of asking for a version number. `--push` opts in; `inv release.push-tag` is the same act as its
    own deliberate step, and is what the next-steps output points at.

    Which part to bump follows this repo's surface rule rather than SemVer's breakage rule — minor
    when anything a consumer inherits changed, patch when it did not. See
    contributing/release-flow.md.

    **`--pr` is for a trunk that refuses direct pushes** (a ruleset requiring a pull request): it
    branches `release/<version>`, bumps on it without tagging, pushes it and opens the pull request
    into the trunk. Run `trunkflow.finalize` from that branch once it is merged.
    """
    branch = branch or trunk_branch()
    current = current_branch(c)
    if current != branch:
        raise ValueError(f"on {current}, not {branch} — check out {branch} first, or pass --branch")
    _require_clean_tree(c)
    _require_in_sync(c, branch)

    version = next_version(current_version(c, group), bump, rc=False)
    print(f"[trunkflow.cut] {current_version(c, group)} -> {version}")
    if pr:
        _open_release_pr(c, bump, version, branch, group, title, body_file)
        return
    _ = bump_version(c, bump, group=group, tag=True, rc=False)

    if push:
        c.run(f"git push origin {branch}", echo=True)
        c.run(f"git push origin v{version}", echo=True)
        next_steps(f"inv release.create --tag v{version}   # publish as a GitHub Release, if wanted")
        return

    next_steps(
        f"inv release.push-tag --tag v{version}   # publish the tag: this is the release gate",
        f"inv release.create --tag v{version}     # then a GitHub Release, if wanted",
        preamble="Nothing pushed.",
    )


def _open_release_pr(
    c: Context, bump: str, version: str, trunk: str, group: str | None, title: str | None, body_file: str | None
) -> None:
    pullrequest.require_tag_absent(c, f"v{version}")
    branch = f"release/{version}"
    c.run(f"git checkout -b {branch}", echo=True)
    _ = bump_version(c, bump, group=group, tag=False, rc=False)
    title, body = pullrequest.pr_text(title, body_file, f"Release {version}", f"Releasing {version} from {trunk}.")
    url = pullrequest.open_pr(c, branch, trunk, title, body)
    next_steps(
        f"PR opened: {url}",
        f"Once it is merged on GitHub, run: inv trunkflow.finalize (from the {branch} branch). "
        "Any merge method works: a trunk has nothing to reconverge with",
    )


@requires(GH, NETWORK)
@task(help={"branch": "The trunk the release was merged into (default: this repo''s trunk)"})
def finalize(c: Context, branch: str | None = None):
    """Run once the pull request from `cut --pr` has been merged: tag the commit it left on the trunk
    and push the tag, then remove the release branch.

    The tag goes on the pull request''s own merge commit, not on the trunk''s tip: other pull requests
    may have merged since, and a release tagged at a commit that holds more than the one reviewed is
    the wrong-commit tag, which cannot be undone once a tag-triggered publish has seen it."""
    trunk = branch or trunk_branch()
    current = _require_release_branch(c)
    tag = f"v{current.removeprefix('release/')}"
    pullrequest.require_merged(c, current, trunk)
    oid = pullrequest.merge_commit(c, current)
    pullrequest.require_tag_absent(c, tag)
    c.run(f"git fetch origin {trunk}", echo=True)
    c.run(f"git checkout {trunk}", echo=True)
    c.run(f"git merge --ff-only origin/{trunk}", echo=True)
    c.run(f"git tag {tag} {oid}", echo=True)
    c.run(f"git push origin {tag}", echo=True)
    pullrequest.delete_finished_branch(c, current)
    next_steps(f"inv release.create --tag {tag}   # a GitHub Release, if wanted")


def _require_release_branch(c: Context) -> str:
    current = current_branch(c)
    if not current.startswith("release/"):
        raise ValueError(
            f"not on a release/* branch (currently on {current!r}) — check out the branch `cut --pr` made, "
            "whose pull request you just merged, then re-run this"
        )
    return current


__all__ = [
    "cut",
    "finalize",
    "support_hotfix_finalize",
    "support_hotfix_finish",
    "support_hotfix_start",
    "support_start",
]
