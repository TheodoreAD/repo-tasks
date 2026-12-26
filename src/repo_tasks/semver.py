"""The rules a version file has to keep on each kind of branch, checked rather than remembered.

`contributing/versioning.md` says what a version may hold and where; this module is that table as
code. `check` is a pure function of the facts, so every rule is a test case; `verify` is the task that
gathers the facts from git and the project and says what is wrong. It is what a pull request's CI
runs, so a careless merge that carries a released number onto the development branch fails a check
instead of reaching the next release.
"""

from invoke import Context, task

from .projects import current_branch, develop_branch, next_part, trunk_branch
from .refusal import Refusal
from .tags import latest_release, released_versions
from .version import Version, current_version, later, next_development, set_version

_RELEASE_LINES = ("release/", "hotfix/")


def _branch_version(branch: str, prefix: str) -> Version | None:
    try:
        return Version.parse(branch.removeprefix(prefix))
    except ValueError:
        return None


def _develop(have: Version, current: str, develop: str, highest: Version | None) -> list[str]:
    problems: list[str] = []
    if not have.is_development:
        problems.append(
            f"{develop} holds {current!r}, which is not a development version — it should hold a `.dev0` above "
            "every release, so work that has not shipped never carries a released number (`inv semver.set-next`)"
        )
    if highest is not None and have.key() <= highest.key():
        problems.append(
            f"{develop} holds {current!r}, which is not above the latest release v{highest.pep440()} — "
            "a merge probably took the released version onto it (`inv semver.set-next`)"
        )
    return problems


def _trunk(have: Version, current: str, trunk: str, reachable_latest: Version | None) -> list[str]:
    problems: list[str] = []
    if not have.is_final:
        problems.append(f"{trunk} holds {current!r}, which is not final — only a release lands on {trunk}")
    if reachable_latest is not None and have.key() < reachable_latest.key():
        problems.append(
            f"{trunk} holds {current!r}, which is below the latest release it contains "
            f"(v{reachable_latest.pep440()}) — a merge took the version backwards"
        )
    return problems


def _release_line(
    have: Version, current: str, branch: str, named: Version, reachable_latest: Version | None
) -> list[str]:
    problems: list[str] = []
    if (have.major, have.minor, have.patch) != (named.major, named.minor, named.patch) or have.dev is not None:
        shape = f"{named.pep440()}rcN or {named.pep440()}"
        problems.append(f"{branch} is named for {named.pep440()}, so its version is {shape}, not {current!r}")
    if reachable_latest is not None and named.key() <= reachable_latest.key():
        problems.append(f"{branch} would ship {named.pep440()}, which is not above v{reachable_latest.pep440()}")
    return problems


def _support_line(have: Version, current: str, branch: str, reachable_latest: Version | None) -> list[str]:
    """A support line only ever holds shipped patches: a final version, never below the latest release
    it contains. (Its hotfix branches are checked like any other release line.)"""
    problems: list[str] = []
    if not have.is_final:
        problems.append(f"{branch} holds {current!r}, which is not final — a support line holds shipped patches only")
    if reachable_latest is not None and have.key() < reachable_latest.key():
        problems.append(
            f"{branch} holds {current!r}, which is below the latest release it contains (v{reachable_latest.pep440()})"
        )
    return problems


def _sync(have: Version, current: str, branch: str, carried: Version) -> list[str]:
    """A sync carries a release into a branch that is ahead of it: `develop`, on the development version
    after it, or an open release, on a candidate of a later one. The branch name does not say which, but
    either way the version is above the one carried, and a conflict resolved to the released side is not."""
    if have.key() > carried.key():
        return []
    return [
        f"{branch} holds {current!r}, so merging it would put a released number on the branch it goes into, which "
        f"must stay above {carried.pep440()}. Check out the finished release/{carried.pep440()} or "
        f"hotfix/{carried.pep440()} and run its finalize again (`inv gitflow.release-finalize` or "
        "`inv gitflow.hotfix-finalize`), which settles it; when that branch is gone, a sync into the development "
        "branch is settled by `inv semver.set-next`"
    ]


def _topic(have: Version, current: str, branch: str, trunk: str, develop: str, tagged: set[str]) -> list[str]:
    """Any other branch (a feature, a topic) is not a release line, so it must not hold a version that
    has been tagged: that is a released number carried by unreleased work."""
    if have.pep440() in tagged:
        return [
            f"{branch} holds {current!r}, which a tag already names — it is not a release line, so it should "
            f"hold what {develop} holds. A merge of {trunk} probably carried it in"
        ]
    return []


def _by_kind(branch: str, have: Version, current: str, reachable_latest: Version | None) -> list[str] | None:
    """The rule for a branch whose name says what it is (a release, a hotfix, a support line or one of
    its patches, a sync), or None for a branch that does not: a feature or topic branch."""
    for prefix in _RELEASE_LINES:
        if branch.startswith(prefix):
            named = _branch_version(branch, prefix)
            return _release_line(have, current, branch, named, reachable_latest) if named is not None else []
    if branch.startswith("support-hotfix/"):  # support-hotfix/<line>/<version>
        named = _branch_version(branch.rsplit("/", maxsplit=1)[1], "")
        return _release_line(have, current, branch, named, reachable_latest) if named is not None else []
    if branch.startswith("support/"):
        return _support_line(have, current, branch, reachable_latest)
    if branch.startswith("sync/"):
        carried = _branch_version(branch, "sync/v")
        return _sync(have, current, branch, carried) if carried is not None else []
    return None


def check(
    branch: str,
    current: str,
    trunk: str,
    develop: str | None,
    released: list[Version],
    reachable_latest: Version | None,
) -> list[str]:
    """What is wrong with `current` for `branch`, as sentences that say how to fix it; empty when
    nothing is. `released` is every final version any tag names, `reachable_latest` the latest one
    this branch contains. `develop` is None in a trunk-based repository, which has no development
    branch: its topic branches come off the trunk and hold the released version, so they have no rule."""
    try:
        have = Version.parse(current)
    except ValueError as err:
        return [str(err)]
    if have.commit is not None:
        return [f"{current!r} is a dev build, which is never committed — `git restore` what `version.set-dev` wrote"]
    if develop is not None and branch == develop and develop != trunk:
        return _develop(have, current, develop, released[-1] if released else None)
    if branch == trunk:
        return _trunk(have, current, trunk, reachable_latest)
    by_kind = _by_kind(branch, have, current, reachable_latest)
    if by_kind is not None:
        return by_kind
    if develop is None:
        return []
    return _topic(have, current, branch, trunk, develop, {v.pep440() for v in released})


def _develop_or_none(c: Context) -> str | None:
    """The development branch if the repository has one, here or on origin, else None: a trunk-based
    repository never created it, and its branches are not held to a development version."""
    develop = develop_branch()
    refs = c.run(
        f'git for-each-ref --format="%(refname)" refs/heads/{develop} refs/remotes/origin/{develop}', hide=True
    )
    return develop if refs.stdout.strip() else None


def _history_of(c: Context, name: str) -> str:
    """The ref whose tags are the releases a branch contains: the branch itself, here or on origin, and the checked-out
    commit when there is neither. CI checks a pull request out as a detached merge commit, where the head branch is
    only a name, and `git tag --merged <name>` on a name git cannot resolve exits 128."""
    for ref in (name, f"origin/{name}"):
        if c.run(f'git rev-parse --verify --quiet "{ref}"', hide=True, warn=True).ok:
            return ref
    return "HEAD"


@task(
    help={
        "group": "Version group to check (default: the repo's own root project)",
        "branch": "The branch to check as (default: the one checked out)",
    }
)
def verify(c: Context, group: str | None = None, branch: str | None = None):
    """Check the version file against the rules for this kind of branch, and fail naming each
    violation and its fix.

    Read-only. Run it in CI on pull requests: a merge that moves the development branch back onto a
    released number, or a hotfix branch onto a version that has already shipped, is caught there and
    not by the release that follows. The rules are the table in contributing/versioning.md."""
    name = branch or current_branch(c)
    trunk, develop = trunk_branch(), _develop_or_none(c)
    problems = check(
        name,
        current_version(c, group=group),
        trunk,
        develop,
        released_versions(c),
        latest_release(c, ref="HEAD") if branch is None else latest_release(c, ref=_history_of(c, name)),
    )
    if problems:
        raise Refusal("\n".join(problems))
    print(f"[semver.verify] {name}: {current_version(c, group=group)} is right for this branch")


@task(
    help={
        "group": "Version group to move (default: the repo's own root project)",
        "version": "The development version to state, X.Y.Z.dev0 (default: the one after the latest release)",
    }
)
def set_next(c: Context, group: str | None = None, version: str | None = None):
    """Put the version file on the development line: the next minor after the latest release, as
    `X.Y.0.dev0`, committed. What the sync after a release does for you, for a repository that is
    adopting this or whose branch was moved off it by a careless merge. With `[branches] next = "patch"`
    in `repo-tasks.toml` it is the next patch instead.

    Never lowers the version: when the file already holds a later one (a development base raised to a
    major on purpose) that stays, since the later of two always wins. `--version` states one outright
    and still has to be a `.dev` of a base above every release."""
    current = current_version(c, group=group)
    latest = latest_release(c, ref="HEAD")
    if version is None:
        if latest is None:
            raise Refusal("no release has been tagged yet, so there is no next version to derive — pass --version")
        version = next_development(latest.pep440(), next_part())
    wanted = Version.parse(version)
    if not wanted.is_development:
        raise Refusal(f"{version!r} is not a development version — expected X.Y.Z.dev0")
    if latest is not None and wanted.key() <= latest.key():
        raise Refusal(f"{version!r} is not above the latest release v{latest.pep440()}")
    chosen = later(current, wanted.pep440()) if Version.parse(current).is_development else wanted.pep440()
    if chosen == current:
        print(f"[semver.set_next] already {current} — nothing to write")
        return
    set_version(c, chosen, group=group)
    print(f"[semver.set_next] {current} -> {chosen}")
