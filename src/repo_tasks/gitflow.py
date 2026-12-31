"""Raw git plumbing implementing nvie's gitflow branch-naming and merge-back conventions.

PR mode (the default) is primary: every merge-back goes through a GitHub pull request via the `gh`
CLI, since a real team repo protects the trunk and development branch with required reviews/CI and a direct git
push/merge just gets rejected. Local mode (`local=True`) keeps the old direct-merge-and-push
behavior available for a single-person repo, trunk-based development, or fast local testing — no
`gh`, no network, no waiting on a human reviewer.

release/hotfix branches are cut *before* the version is bumped — the branch exists first, unbumped,
and the bump commit lands on the branch itself — matching nvie's actual sequence from "A successful
Git branching model", not bump-the-base-then-branch.

A PR can't merge synchronously, so PR-mode finish is two steps: `*_finish` opens the PR (into the
trunk) and stops — no tag, no merge back yet. `*_finalize`, run once a human has actually merged
that PR on GitHub, fetches the trunk, tags it, and opens a second PR carrying the release/hotfix
into the development branch — or, per nvie, into any release branch that's still open, if this is a
hotfix.

**"The trunk" and "the development branch" are `main` and `develop` unless the repo says otherwise**
— `repo-tasks.toml`'s `[branches] trunk` / `develop`, resolved by `projects.trunk_branch` and
`projects.develop_branch`. Until 2026-09-06 both were string literals here, roughly twenty of them,
which made this whole module unusable in a repo on `master`: `hotfix_start` branched off a ref that
does not exist there, and there was no flag to say so. Prose below says "the trunk" for the same
reason — a reader on `master` should not have to translate.

Every command that stops short of "the whole flow is done" — a PR was opened, a guard clause
tripped — prints exactly what to run next, so nobody has to read this file to find out."""

import re
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass

from invoke import Context, UnexpectedExit, task

from . import pullrequest
from .nextsteps import next_steps
from .projects import current_branch, develop_branch, held_elsewhere, next_part, require_clean_tree, trunk_branch
from .refusal import Refusal
from .requirements import GH, NETWORK, requires
from .shell import quote
from .skillscripts import PR_SCRIBE, RELEASE_HERALD, command, find, run, say_skipped
from .syncback import merge_into, settle_version
from .tags import floor_part, impact_since, latest_release
from .version import Version, bump_version, current_version, next_version, set_version

_RANK = {"none": -1, "patch": 0, "minor": 1, "major": 2}


def _open_release_branch(c: Context, remote: bool = False) -> str | None:
    """The release branch still in flight, if any — the one a hotfix merges back into instead of
    develop.

    PR mode asks origin (`remote=True`) rather than the clone. A clone's local `release/*` refs are
    not a record of what is in flight: anyone who checked a release out to test it keeps the branch
    after it ships, and `_finalize` left the finisher's own copy behind too until 2026-09-28, so the
    next hotfix's sync PR went into a finished release and never reached develop. Origin is accurate
    because `_finalize` now deletes the branch there, and it is also the only place a PR can target:
    a release that exists only locally could not receive the sync PR anyway. Local mode keeps local
    refs, since it deletes its own branches as it goes and may have no remote at all."""
    if remote:
        refs = c.run('git ls-remote --heads origin "refs/heads/release/*"', hide=True).stdout.splitlines()
        names = [line.split()[1].removeprefix("refs/heads/") for line in refs if line.strip()]
    else:
        names = c.run('git for-each-ref --format="%(refname:short)" refs/heads/release/*', hide=True).stdout.split()
    if len(names) > 1:
        raise Refusal(f"multiple release/* branches exist ({names!r}) — finish or delete the extra one before retrying")
    return names[0] if names else None


@task
def feature_start(c: Context, name: str):
    """Branch feature/<name> off the development branch (`develop` unless `repo-tasks.toml`'s
    `[branches] develop` says otherwise)."""
    # Quoted because `name` is the one argument in this module that is free text from the caller:
    # a space in it made `git checkout -b feature/add login develop` read `login` as the start
    # point, which fails with a message about a ref rather than about the name.
    c.run(f"git checkout -b {quote(f'feature/{name}')} {develop_branch()}", echo=True)
    next_steps(f"When ready: inv gitflow.feature-finish --name={name}")


@requires(GH, NETWORK)
@task
def feature_finish(c: Context, name: str, local: bool = False, title: str | None = None, body_file: str | None = None):
    """Merge feature/<name> back into develop. PR mode (default): opens a PR instead of merging
    directly — a protected develop branch rejects a direct push. --local keeps the old
    direct-merge-and-delete behavior, for a single-person repo or fast local testing.

    `--title` and `--body-file` are the pull request's own text, so a description written elsewhere
    (the pr-scribe skill writes one) is what it carries instead of a placeholder."""
    branch = f"feature/{name}"
    quoted = quote(branch)  # same reason as feature_start: `name` is free text
    develop = develop_branch()
    if local:
        c.run(f"git checkout {develop}", echo=True)
        c.run(f"git merge --no-ff {quoted}", echo=True)
        c.run(f"git branch -d {quoted}", echo=True)
        return

    title, body = pullrequest.pr_text(title, body_file, f"Feature: {name}", f"Merging {branch} into {develop}.")
    url = pullrequest.open_pr(c, branch, develop, title, body)
    next_steps(
        f"PR opened: {url}",
        "Once it's approved and merged on GitHub, there's nothing else to run — this feature is done.",
    )


def _behind_origin(c: Context, base: str, task_name: str) -> int:
    """How many commits origin's `base` has that the local one lacks.

    It fetches, so it needs the network, but it degrades rather than blocks: with no `origin` there
    is nothing to be behind, and a failed fetch is reported and counts as nothing, so an offline
    start still works and says what it could not check."""
    if "origin" not in c.run("git remote", hide=True).stdout.split():
        return 0
    if not c.run(f"git fetch origin {base}", echo=True, warn=True).ok:
        print(f"[gitflow.{task_name}] could not fetch origin/{base}, so not checking whether {base} is behind it")
        return 0
    return int(c.run(f"git rev-list --count {base}..origin/{base}", hide=True).stdout.strip())


def _require_base_current(c: Context, base: str, task_name: str) -> None:
    """Refuse to cut a branch from a local base that is behind origin's.

    A start task branches off whatever the local base holds, so a clone that had not pulled cut its
    release from an old commit, with nothing saying so. Found writing the gitflow twin test, which
    has to pull before every start. Refusing and printing the pull, rather than fast-forwarding
    behind the caller's back, is this package's rule for state a task does not own."""
    behind = _behind_origin(c, base, task_name)
    if behind:
        raise Refusal(
            f"{base} is {behind} commit(s) behind origin/{base}, so the branch would be cut from an old commit — "
            f"run `git pull --ff-only origin {base}`, then re-run this"
        )


def _tip_held_elsewhere(c: Context, base: str, held: str, task_name: str) -> str:
    """The ref to cut from while the worktree at `held` has `base`: origin's where the local branch
    is only behind it, which pull requests merged on the host leave it after every merge, and where
    nothing is lost by passing over it. Refused where each side has commits the other lacks, since
    either one would leave work out."""
    print(f"[gitflow] {base} is checked out in {held}, so the branch is cut without checking it out")
    behind = _behind_origin(c, base, task_name)
    if not behind:
        return base
    if not c.run(f"git merge-base --is-ancestor {base} origin/{base}", hide=True, warn=True).ok:
        raise Refusal(
            f"{base} and origin/{base} have each commits the other lacks, so a branch cut from either would leave "
            f'work out — run `git -C "{held}" pull --no-rebase --no-edit origin {base}`, push it, then re-run this'
        )
    print(
        f"[gitflow] cutting from origin/{base}, {behind} commit(s) ahead of {base} there; that checkout is left as is"
    )
    return f"origin/{base}"


@contextmanager
def _at_the_tip_of(c: Context, base: str, task_name: str) -> Generator[str]:
    """Stand on the tip of `base` while a start reads its version and runs its checks. Yields the ref
    that was checked out, which is what a later check must read in place of `base`.

    A plain checkout of a current `base`, unless another worktree has the branch, where git refuses a
    second one: then its commit, or origin's, is checked out detached, which is all that reading files
    and cutting a branch need. From there a refusal puts the checkout back, since a detached one is a
    state nobody asked for."""
    held = held_elsewhere(c, base)
    if held is None:
        c.run(f"git checkout {base}", echo=True)
        _require_base_current(c, base, task_name)
        yield base
        return
    tip = _tip_held_elsewhere(c, base, held, task_name)
    before = current_branch(c)
    if before == "HEAD":  # already detached: only the commit names where to go back to
        before = c.run("git rev-parse HEAD", hide=True).stdout.strip()
    c.run(f"git checkout --detach {tip}", echo=True)
    try:
        yield tip
    except Exception:
        c.run(f"git checkout {quote(before)}", echo=True, warn=True)
        raise


def _require_impact_floor(c: Context, bump: str, latest: Version | None, tip: str) -> None:
    """Refuse a release whose part is below what the merged work recorded. The record is the
    `Impact:` trailers pr-scribe writes on each squash commit; a repository without them has no floor,
    and neither has one that has never released, since there is nothing yet to be incompatible with."""
    if latest is None:
        return
    if (latest.major, latest.minor) == (0, 0) and next_part() == "patch":
        return  # a repository that stays on 0.0.x by choice: a patch is the only part it has
    impact = impact_since(c, tip, tag=f"v{latest.pep440()}")
    floor = floor_part(impact, latest)
    if floor is not None and _RANK[bump] < _RANK[floor]:
        raise Refusal(
            f"a {bump} release is below what has been merged since v{latest.pep440()}: its commits record "
            f"`Impact: {impact}`, which needs at least a {floor} release. Start it with --bump={floor} "
            "(or a larger part), or correct the trailer on the commit that is wrong"
        )


def _release_version(c: Context, bump: str, group: str | None, tip: str) -> tuple[str, bool]:
    """The final version a release cut from develop ships, and whether develop holds a development
    version (which the release branch then leaves by stating its first candidate outright).

    On a development version the release is the part `bump` of the **latest release**, not of the
    file: develop says "at least 1.4.0", the release says which. It may be that or higher, never lower,
    so a patch cannot be cut from a develop that already promises a minor (a patch ships as a hotfix
    from the trunk). The first release of a repository has nothing to bump, so it is the development
    base itself, or the next major with `--bump=major`."""
    current = Version.parse(current_version(c, group=group))
    latest = latest_release(c)
    if not current.is_development:
        _require_impact_floor(c, bump, latest, tip)
        return next_version(current.pep440(), bump, rc=False), False
    base = Version(current.major, current.minor, current.patch)
    if latest is None:
        return (next_version(base.pep440(), "major", rc=False) if bump == "major" else base.pep440()), True
    if current.key() <= latest.key():
        raise Refusal(
            f"{develop_branch()} holds {current.pep440()}, which is not above the latest release "
            f"v{latest.pep440()} — a sync was not merged. Run `inv semver.set-next` on it, then re-run this"
        )
    _require_impact_floor(c, bump, latest, tip)
    version = next_version(latest.pep440(), bump, rc=False)
    if Version.parse(version).key() < base.key():
        # Name the part that actually reaches the base: with the base raised to a major, `minor` does not.
        fitting = [
            part
            for part in ("minor", "major")
            if Version.parse(next_version(latest.pep440(), part, rc=False)).key() >= base.key()
        ]
        advice = f"--bump={fitting[0]} ships {next_version(latest.pep440(), fitting[0], rc=False)}" if fitting else ""
        raise Refusal(
            f"a {bump} release would ship {version}, below {develop_branch()}'s development base "
            f"{base.pep440()}.dev0 — that branch already holds work for {base.pep440()}. Release at least that "
            f"({advice}); a patch of v{latest.pep440()} is a hotfix"
        )
    return version, True


def _require_trunk_in_develop(c: Context, tip: str) -> None:
    """Refuse to cut a release from a develop that does not contain the trunk.

    Whatever shipped last (the previous release, a hotfix) reaches develop through its sync pull
    request. If that was never merged, or was **squashed**, the trunk's tip is not an ancestor of
    develop: a hotfix's fix is missing from the new release, and the release's own merge into the
    trunk finds a merge base that predates the last release and conflicts on the version line (measured
    in `tests/integration/test_gitflow_lab.py`). Both are cheap to see now and expensive at the pull
    request, so it is checked at the start. Skipped without an origin, like the stale-base check."""
    develop, trunk = develop_branch(), trunk_branch()
    if "origin" not in c.run("git remote", hide=True).stdout.split():
        return
    if not c.run(f"git fetch origin {trunk}", echo=True, warn=True).ok:
        return
    if c.run(f"git merge-base --is-ancestor origin/{trunk} {tip}", hide=True, warn=True).ok:
        return
    raise Refusal(
        f"{develop} does not contain {trunk}: something that shipped never reached it, or reached it squashed. "
        "If its release-finalize or hotfix-finalize never ran, run that from its branch. "
        f"Merge the open sync/<tag> pull request into {develop} with a MERGE COMMIT (not a squash) first; if it "
        f"was squashed, merge {trunk} into {develop} with `git merge --no-ff origin/{trunk}`, settle the version "
        "with `inv semver.set-next`, and push — then re-run this"
    )


def _where(c: Context, branch: str) -> tuple[bool, bool]:
    """Whether `branch` exists in this clone, and whether it does on origin."""
    local = c.run(f'git for-each-ref --format="%(refname:short)" refs/heads/{branch}', hide=True).stdout.strip()
    has_origin = "origin" in c.run("git remote", hide=True).stdout.split()
    pushed = (
        has_origin
        and c.run(f"git ls-remote --heads origin refs/heads/{branch}", hide=True, warn=True).stdout.strip() != ""
    )
    return local != "", pushed


def _require_number_free(c: Context, kind: str, version: str) -> None:
    """Refuse a hotfix with the number of an open release, or the other way round. It takes a `develop`
    that goes on by patches (`[branches] next`): both are then the patch after the last release, the
    first one finished takes the tag, and the second would find it published and ship under it."""
    other = "release" if kind == "hotfix" else "hotfix"
    if not any(_where(c, f"{other}/{version}")):
        return
    way_on = (
        f"commit the fix on release/{version} and ship that"
        if kind == "hotfix"
        else f"finish hotfix/{version} and merge its sync, which moves {develop_branch()} past it"
    )
    raise Refusal(
        f"{other}/{version} is open and will ship as v{version}, so this {kind} cannot have that number: {way_on}. "
        "If that branch was given up, delete it here and on origin, then re-run this"
    )


def _require_branch_unused(c: Context, kind: str, branch: str) -> None:
    """Refuse to start what was already started, and print both ways on: carry on with that branch, or
    give it up. `git checkout -b` refuses too, but its message knows neither. Nothing is deleted
    here: the branch may hold fixes nobody else has."""
    local, pushed = _where(c, branch)
    if not local and not pushed:
        return
    url = pullrequest.existing_pr(c, branch) if pushed else ""
    where = " and ".join([*(["in this clone"] if local else []), *(["on origin"] if pushed else [])])
    resume = f"`git checkout {branch}`" if local else f"`git fetch origin {branch}`, `git checkout {branch}`"
    give_up = [
        *([f"`gh pr close {url}`"] if url else []),
        *([f"`git push origin --delete {branch}`"] if pushed else []),
        *([f"`git branch -D {branch}`"] if local else []),
    ]
    raise Refusal(
        f"{branch} already exists ({where}{f', with its pull request open: {url}' if url else ''}), so this {kind} was "
        f"already started. To carry on with it: {resume}. To give it up, with every commit made on it: "
        f"{', '.join(give_up)}, then re-run this"
    )


def _first_candidate(c: Context, version: str) -> int:
    """The number of the first candidate: 1, or the one after the last candidate tagged by a release of
    this version that was given up. Its tags stay, since what they published cannot be taken back, and a
    new cycle under the same numbers would stop at the first of them."""
    pattern = f"v{version}rc*"
    names = c.run(f'git tag --list "{pattern}"', hide=True).stdout.split()
    if "origin" in c.run("git remote", hide=True).stdout.split():
        names += c.run(f'git ls-remote --tags origin "refs/tags/{pattern}"', hide=True, warn=True).stdout.split()
    numbers = [int(name.rsplit("rc", 1)[1]) for name in names if re.search(r"rc\d+$", name)]
    return max(numbers, default=0) + 1


def _start(c: Context, kind: str, base: str, bump: str, group: str | None, rc: bool) -> str:
    require_clean_tree(c, f"starting a {kind}")  # before any branch exists, so a refusal leaves nothing behind
    with _at_the_tip_of(c, base, f"{kind}-start") as tip:
        if kind == "release":
            _require_trunk_in_develop(c, tip)
        # The branch is named after the *final* version it will ship, whether or not the bump lands
        # on rc1 first — the rc cycle happens on the branch, the name is what main gets.
        if kind == "release":
            version, from_development = _release_version(c, bump, group, tip)
        else:
            version, from_development = next_version(current_version(c, group=group), bump, rc=False), False
        pullrequest.require_tag_absent(c, f"v{version}")
        branch = f"{kind}/{version}"
        _require_branch_unused(c, kind, branch)
        _require_number_free(c, kind, version)
        first = _first_candidate(c, version) if rc else 1
    c.run(f"git checkout -b {branch}", echo=True)
    if from_development or first > 1:
        # Part arithmetic on a `.devN` version is wrong, and it only ever lands on rc1, so the first candidate
        # is stated outright.
        set_version(c, f"{version}rc{first}" if rc else version, group=group)
    else:
        bump_version(c, bump, group=group, tag=False, rc=rc)
    return branch


@requires(NETWORK)
@task(
    help={
        "bump": "major, minor, or patch",
        "group": "Version group to release (default: the repo's own root project)",
    }
)
def release_start(c: Context, bump: str, group: str | None = None):
    """Branch release/<version> off develop, then bump the version on the release branch to its
    first release candidate (`X.Y.0rc1`, no tag yet). `release-candidate` tags candidates from
    there; `release-finish` drops the rc when the release ships."""
    branch = _start(c, "release", develop_branch(), bump, group, rc=True)
    next_steps(
        "To put it on origin, where a hotfix that ships meanwhile finds it: inv gitflow.release-push",
        f"To build a candidate for staging: inv gitflow.release-candidate (from the {branch} branch)",
        f"When ready to ship: inv gitflow.release-finish (from the {branch} branch)",
    )


@requires(NETWORK)
@task(
    help={
        "bump": "major, minor, or patch",
        "group": "Version group to patch (default: the repo's own root project)",
        "rc": "Bump to rc1 and run a candidate cycle instead of going straight to the final version",
    }
)
def hotfix_start(c: Context, bump: str, group: str | None = None, rc: bool = False):
    """Branch hotfix/<version> off the trunk, then bump the version on the hotfix branch (no tag
    yet). Straight to the final version by default — a hotfix ships as soon as it is reviewed;
    --rc opts into the same candidate cycle a release gets."""
    branch = _start(c, "hotfix", trunk_branch(), bump, group, rc=rc)
    steps = [f"When ready to ship: inv gitflow.hotfix-finish (from the {branch} branch)"]
    if rc:
        steps.insert(0, f"To build a candidate for staging: inv gitflow.release-candidate (from the {branch} branch)")
    next_steps(*steps)


def _require_branch(c: Context, prefix: str, hint: str) -> str:
    """The current branch, which must be under `prefix` — every task past the start of a flow acts
    on the branch you are standing on rather than one it is told about, so the guard is the same
    four times over and only the prefix and the advice differ.

    The advice is the argument that matters: "checkout the branch you want to finish" and "checkout
    the branch whose PR you just merged" send the reader to different places, and folding them into
    one generic sentence would be the wrong kind of deduplication."""
    branch = current_branch(c)
    if not branch.startswith(prefix):
        raise Refusal(f"not on a {prefix}* branch (currently on {branch!r}) — {hint}")
    return branch


def _release_branch(c: Context, why: str) -> str:
    """The current release/* or hotfix/* branch, or a raise naming what was expected and `why` — the
    candidate cycle runs on either, since a hotfix can opt into it.

    Not `_require_branch`: two acceptable prefixes rather than one, so the message names a pair.
    Collapsing them would mean a prefix argument that is sometimes a tuple and a message assembled
    from it, which is more machinery than the one call site it would serve."""
    branch = current_branch(c)
    if not branch.startswith(("release/", "hotfix/")):
        raise Refusal(f"not on a release/* or hotfix/* branch (currently on {branch!r}) — {why}")
    return branch


def _require_description(c: Context, body_file: str, again: str) -> None:
    """Seal and check a description pr-scribe wrote, and refuse before anything is pushed when its
    check fails. A description written any other way is the author's, and nothing here judges it."""
    if not pullrequest.is_scribed(body_file):
        return
    scribe = find(PR_SCRIBE)
    if scribe is None:
        say_skipped(PR_SCRIBE, f"{body_file} is used as it is, without a check that it still matches the branch")
    elif not pullrequest.seal(c, scribe, body_file):
        raise Refusal(
            f"{body_file} does not pass pr-scribe's check, so nothing was pushed. Fix what it names above in that "
            f"file, then run: {again}"
        )


def _refresh(c: Context, url: str, described: bool = False) -> list[str]:
    """Bring what an open pull request says up to the head just pushed: its description, unless the
    caller has just written it (`described`), and the release notes proposed on it. Returns what is
    left to do. Never a failure: the push it follows is already public."""
    number = str(pullrequest.number_in(url))
    steps: list[str] = []
    scribe, herald = find(PR_SCRIBE), find(RELEASE_HERALD)
    if described:
        pass
    elif scribe is None:
        say_skipped(PR_SCRIBE, "the pull request's description was not brought up to the new head")
    elif not run(c, scribe, "refresh", number).ok:
        again = command(scribe, "refresh", number)
        steps.append(f"The pull request's description needs you: fix what is named above, then run: {again}")
    if herald is None:
        say_skipped(RELEASE_HERALD, "proposed release notes were not brought up to the new head")
    elif not run(c, herald, "propose", "--pr", number, "--refresh").ok:
        again = command(herald, "propose", "--pr", number, "--refresh")
        steps.append(f"The proposed release notes need you: fix what is named above, then run: {again}")
    return steps


@requires(GH, NETWORK)
@task
def release_push(c: Context):
    """Push the current release/hotfix branch and bring its open pull request up to date.

    For a fix committed on the branch between candidates. With the pr-scribe and release-herald
    skills it refreshes the description and the proposed release notes; without them it only pushes."""
    branch = _release_branch(c, "check out the branch that will ship, then re-run this")
    c.run(f"git push -u origin {branch}", echo=True)
    url = pullrequest.existing_pr(c, branch)
    ship = f"When ready to ship: inv gitflow.{branch.split('/', 1)[0]}-finish"
    if not url:
        next_steps(f"{branch} pushed; it has no open pull request yet.", ship)
        return
    next_steps(f"{branch} pushed: {url}", *_refresh(c, url), ship)


def _open_draft(c: Context, branch: str, tag: str, title: str | None, body_file: str | None) -> tuple[str, bool]:
    """Open the candidate cycle's pull request as a draft. Returns its URL, and whether the description
    it opened with matches the branch. The tag is public by now, so a failure says how to open it
    by hand: running the task again would cut another candidate."""
    trunk = trunk_branch()
    kind, version = branch.split("/", 1)
    described = True
    if body_file and pullrequest.is_scribed(body_file):
        scribe = find(PR_SCRIBE)
        described = scribe is None or pullrequest.seal(c, scribe, body_file)  # the candidate moved the head
    title, body = pullrequest.pr_text(
        title, body_file, f"{kind.capitalize()} {version}", f"Merging {branch} into {trunk}."
    )
    try:
        return pullrequest.open_pr(c, branch, trunk, title, body, draft=True), described
    except UnexpectedExit as failed:
        text = f'--body-file "{body_file}"' if body_file else '--body ""'
        raise Refusal(
            f"{tag} is pushed, but its pull request could not be opened. Do not re-run this, which would cut another "
            f"candidate. Fix the cause above, then run: gh pr create --draft --base {trunk} --head {branch} "
            f'--title "{title}" {text}'
        ) from failed


@requires(GH, NETWORK)
@task(
    help={
        "group": "Version group to bump (default: the repo's own root project)",
        "open_pr": "Also open the branch's pull request, as a draft, so each candidate has one place to be reviewed",
        "title": "(--open-pr only) the pull request's title (default: a placeholder)",
        "body_file": "(--open-pr only) a file holding its description (default: a placeholder)",
    }
)
def release_candidate(
    c: Context,
    group: str | None = None,
    open_pr: bool = False,
    title: str | None = None,
    body_file: str | None = None,
):
    """Cut the next release candidate on the current release/hotfix branch.

    Bumps `rcN` to `rcN+1`, tags `vX.Y.ZrcN+1` on the branch, and pushes branch and tag — so the
    tag-triggered workflows build and publish staging artifacts. The first candidate is
    `release-start`'s own rc1; this is every one after it.

    When the branch has an open pull request, its description and proposed release notes follow the
    candidate (with the pr-scribe and release-herald skills). `--open-pr` opens that pull request, as
    a draft: `release-finish` is what makes it ready."""
    branch = _release_branch(c, "candidates are cut from the branch that will ship")
    if (title or body_file) and not open_pr:
        raise Refusal("--title and --body-file belong to the pull request — pass --open-pr with them")
    tag = f"v{next_version(current_version(c, group=group), 'rc')}"
    pullrequest.require_tag_absent(c, tag)
    if body_file:  # before the bump, so a refusal leaves no candidate behind
        _require_description(c, body_file, "inv gitflow.release-candidate again, with the same options")
    bump_version(c, "rc", group=group, tag=True)
    c.run(f"git push origin {branch} {tag}", echo=True)
    url = pullrequest.existing_pr(c, branch)
    steps: list[str] = []
    if url:
        if open_pr:
            print(f"[gitflow] the pull request is already open: {url}")
            pullrequest.update_pr(c, url, title, body_file)
        steps = [f"Pull request: {url}", *_refresh(c, url)]
    elif open_pr:
        url, described = _open_draft(c, branch, tag, title, body_file)
        steps = [f"Draft pull request opened: {url}"]
        if not described:
            steps += _refresh(c, url)
    next_steps(
        f"{tag} pushed — the tag-triggered workflows build it; deploy that to staging.",
        *steps,
        f"Another round: inv gitflow.release-candidate; ready to ship: inv gitflow.{branch.split('/', 1)[0]}-finish",
    )


def _drop_rc(c: Context, group: str | None) -> None:
    """Bump a release candidate to its final version before the branch merges into the trunk — the
    version main receives is the one the branch was named after. A branch that never had an rc
    (a hotfix by default) has nothing to drop."""
    if Version.parse(current_version(c, group=group)).rc is not None:
        bump_version(c, "final", group=group, tag=False)


def _local_finish(c: Context, kind: str, push: bool, group: str | None) -> None:
    prefix = f"{kind}/"
    branch = _require_branch(c, prefix, f"checkout the {prefix}* branch you want to finish first")
    tag = f"v{branch.removeprefix(prefix)}"
    _drop_rc(c, group)
    trunk = trunk_branch()

    c.run(f"git checkout {trunk}", echo=True)
    c.run(f"git merge --no-ff {branch}", echo=True)
    c.run(f"git tag {tag}", echo=True)

    merge_back = develop_branch()
    if kind == "hotfix":
        release_branch = _open_release_branch(c)
        if release_branch is not None:
            merge_back = release_branch

    c.run(f"git checkout {merge_back}", echo=True)
    before = current_version(c, group=group)
    c.run(f"git merge --no-ff {branch}", echo=True)
    # The merge brought the trunk's version with it: keep the later of the two and, on develop, move
    # on to the next development version, so no branch holding unreleased work carries a released number.
    settle_version(c, before, tag, merge_back == develop_branch(), group)
    c.run(f"git branch -d {branch}", echo=True)

    if push:
        c.run(f"git push origin {trunk} {merge_back}", echo=True)
        c.run(f"git push origin {tag}", echo=True)


def _pr_finish(c: Context, kind: str, group: str | None, title: str | None, body_file: str | None) -> None:
    prefix = f"{kind}/"
    branch = _require_branch(c, prefix, f"checkout the {prefix}* branch you want to finish first")
    version = branch.removeprefix(prefix)
    if body_file:
        _ = pullrequest.read_body(body_file)  # a missing file is refused before the version moves
    existing = pullrequest.existing_pr(c, branch)
    _drop_rc(c, group)
    if body_file:
        # After the last commit the branch gets, so the description is sealed for what will be reviewed.
        _require_description(c, body_file, f"inv gitflow.{kind}-finish with the same options")
    trunk = trunk_branch()
    merged = (
        f"Once it's approved and MERGED WITH A MERGE COMMIT on GitHub (a squash leaves develop with a conflict at "
        f"the next release), run: inv gitflow.{kind}-finalize (from the {branch} branch)"
    )
    if existing:
        c.run(f"git push -u origin {branch}", echo=True)
        pullrequest.update_pr(c, existing, title, body_file)
        steps = _refresh(c, existing, described=body_file is not None)
        pullrequest.mark_ready(c, existing)
        next_steps(f"PR updated and ready for review: {existing}", *steps, merged)
        return
    title, body = pullrequest.pr_text(
        title, body_file, f"{kind.capitalize()} {version}", f"Merging {branch} into {trunk}."
    )
    url = pullrequest.open_pr(c, branch, trunk, title, body)
    next_steps(f"PR opened: {url}", merged)


_FINISH_HELP = {
    "push": "(--local only) also push branches and tag to the remote",
    "local": "Direct merge instead of a PR — a single-person repo or fast local testing",
    "group": "Version group being released (default: the repo's own root project)",
    "title": "The pull request's title (default: the one a pr-scribe description holds, else a placeholder)",
    "body_file": "Its description, in a file; one pr-scribe wrote is sealed and checked (default: a placeholder)",
}


@requires(GH, NETWORK)
@task(help=_FINISH_HELP)
def release_finish(
    c: Context,
    push: bool = False,
    local: bool = False,
    group: str | None = None,
    title: str | None = None,
    body_file: str | None = None,
):
    """Finish the release: drop the release candidate (`X.Y.0rcN` → `X.Y.0`, one more commit on the
    branch), then open a PR merging the release branch into the trunk. A PR that is already open is
    updated and marked ready instead.

    PR mode (default) stops there; run release_finalize once it's merged. --local does the old
    direct merge+tag+develop-merge+delete in one step; push (--local only) additionally pushes
    branches + tag to the remote."""
    if local:
        _local_finish(c, "release", push, group)
        return
    _pr_finish(c, "release", group, title, body_file)


@requires(GH, NETWORK)
@task(help=_FINISH_HELP)
def hotfix_finish(
    c: Context,
    push: bool = False,
    local: bool = False,
    group: str | None = None,
    title: str | None = None,
    body_file: str | None = None,
):
    """Finish the hotfix: drop its release candidate if it ran one (`--rc`), then open a PR merging
    the hotfix branch into the trunk. A PR that is already open is updated and marked ready instead.

    PR mode (default) stops there; run hotfix_finalize once it's merged. --local does the old
    direct merge+tag+develop-or-release-merge+delete in one step; push (--local only) additionally
    pushes branches + tag to the remote."""
    if local:
        _local_finish(c, "hotfix", push, group)
        return
    _pr_finish(c, "hotfix", group, title, body_file)


_FINALIZE_HELP = {
    "group": "Version group being released (default: the repo's own root project)",
    "allow_squash": "Carry on although the PR was squashed, not merged with a merge commit (expect a sync conflict)",
}


def _require_merge_commit(c: Context, branch: str, trunk: str, allow_squash: bool) -> None:
    """Refuse to go on when the release or hotfix PR was squashed or rebased into the trunk.

    `pullrequest.require_merged` reads the PR's state, which is right for "is it merged" and blind to how. A
    squash leaves the branch's commits unrelated to the trunk's, so the next release finds a
    merge base that is the very first commit and conflicts on every line develop changed since the cut
    (measured, contributing/release-flow.md). The branch tip being an ancestor of the trunk's is what
    a merge commit leaves and nothing else does."""
    if c.run(f"git merge-base --is-ancestor HEAD origin/{trunk}", hide=True, warn=True).ok:
        return
    what_happened = (
        f"{branch} was squashed or rebased into {trunk}, not merged with a merge commit, so {trunk} does not contain "
        "its commits and the next release will conflict with everything develop changed since the cut"
    )
    if not allow_squash:
        kind = branch.split("/", 1)[0]
        raise Refusal(
            f"{what_happened}. Nothing was tagged. To put it right: allow merge commits on {trunk} (a per-branch "
            f"ruleset can leave develop squash-only), revert on {trunk} what the pull request put there, open a new "
            f"one with `inv gitflow.{kind}-finish` from {branch}, merge it with a MERGE COMMIT, and re-run this. "
            "To carry on anyway, re-run with --allow-squash"
        )
    print(f"[gitflow] --allow-squash: {what_happened}. Continuing; expect a conflict at the next sync")


def _publish_tag(c: Context, tag: str, trunk: str) -> None:
    """Tag the trunk and push the tag, or recognise that an earlier run already did.

    A finalize can fail after its tag is public (the sync pull request is the step most likely to). Run
    again, `git tag` would refuse and the release could never be finished. A tag already on origin is
    accepted when it is inside the trunk, which is what makes it this release's tag, and refused when
    it is not: that is a different commit under the same name, which nothing here may move."""
    if c.run(f"git ls-remote --tags origin refs/tags/{tag}", hide=True).stdout.strip():
        c.run(f"git fetch origin tag {tag}", echo=True, warn=True)
        if not c.run(f"git merge-base --is-ancestor {tag} origin/{trunk}", hide=True, warn=True).ok:
            raise Refusal(
                f"{tag} is already on origin but points outside {trunk}, so it is not this release — "
                "do not move a published tag; find who made it and why"
            )
        print(f"[gitflow] {tag} is already published and inside {trunk}; carrying on with the sync")
        return
    if not c.run(f"git rev-parse -q --verify refs/tags/{tag}", hide=True, warn=True).ok:
        # The commit by name: the checkout is not on the trunk when another worktree has it.
        c.run(f"git tag {tag} origin/{trunk}", echo=True)
    c.run(f"git push origin {tag}", echo=True)


@dataclass(frozen=True)
class _Sync:
    """The pull request that carries a release back: its URL, and the commands that write its
    description when pr-scribe is installed and could not (empty when there is nothing to repair)."""

    url: str
    repair: tuple[str, ...] = ()


def _open_sync(c: Context, tag: str, trunk: str, target: str, group: str | None, resume: str) -> _Sync:
    """Cut `sync/<tag>` from the target with the tag merged in, push it and open the pull request. Cut
    from the *target* and merge the tag into it: what the pull request proposes is "this branch, plus
    what shipped", with its version settled, instead of "replace the target with the trunk". Returns the
    existing pull request when an earlier run got that far.

    pr-scribe writes the description when it is installed: what the merge changed beyond its two
    parents is the one thing nobody has reviewed, and the one-line body cannot say it."""
    sync_branch = f"sync/{tag}"
    existing = pullrequest.existing_pr(c, sync_branch)
    if existing:
        print(f"[gitflow] the sync pull request is already open: {existing}")
        # Opened by hand, it may still hold the released version: settle it like any other.
        merge_into(c, tag, target, sync_branch, target == develop_branch(), group, resume)
        c.run(f"git push origin {sync_branch}", echo=True)
        return _Sync(existing)
    held = merge_into(c, tag, target, sync_branch, target == develop_branch(), group, resume)
    title = f"Merge {tag} into {target}"
    body = f"Merging {tag} ({trunk}) into {target}. {target} now holds {held}. Merge this with a merge commit."
    scribe = find(PR_SCRIBE)
    if scribe is None:
        say_skipped(PR_SCRIBE, "the sync pull request opens with a one-line description")
        return _Sync(pullrequest.open_pr(c, sync_branch, target, title, body))
    base = f"origin/{target}"
    described = pullrequest.describe_back_merge(c, scribe, base, sync_branch, title)
    url = pullrequest.open_pr(c, sync_branch, target, title, described or body)
    if described:
        return _Sync(url)
    return _Sync(url, pullrequest.back_merge_repair(scribe, base, sync_branch, title, pullrequest.number_in(url)))


def _after_sync(kind: str, tag: str, sync: _Sync, released: int | None, release_branch: str | None) -> list[str]:
    """What is left once the sync pull request is open, in the order it has to happen: its description
    if that failed, its merge, and the release's notes. `released` is the number of the pull request
    that shipped, where release-herald keeps the proposed notes; None without the skill. `release_branch`
    is the open release a hotfix went into, whose own pull request then describes less than it holds."""
    steps = [f"PR opened: {sync.url}"]
    if sync.repair:
        write, put = sync.repair
        steps.append(f"pr-scribe could not write its description, so it has one line. Write it: {write}")
        steps.append(f"Then fix what `check` names in that file, and put it on the pull request: {put}")
    scribe, number = find(PR_SCRIBE), pullrequest.number_in(sync.url)
    merge = (
        command(scribe, "merge", str(number), "--wait", "600")
        if scribe is not None and number is not None
        else f"gh pr merge {sync.url} --merge"
    )
    steps.append(f"Once it's approved, merge it with a merge commit, which finishes the {kind}: {merge}")
    if release_branch is not None:
        steps.append(
            f"Then bring {release_branch} up to date: git checkout {release_branch} && git pull --ff-only origin "
            f"{release_branch} && inv gitflow.release-push"
        )
    herald = find(RELEASE_HERALD)
    publish = (
        command(herald, "publish", "--tag", tag, "--notes-from-pr", str(released))
        if herald is not None and released is not None
        else f"inv release.create --tag {tag} --draft"
    )
    steps.append(f"Then draft the GitHub release, if one is wanted: {publish}")
    return steps


def _finalize(c: Context, kind: str, group: str | None = None, allow_squash: bool = False) -> None:
    prefix = f"{kind}/"
    branch = _require_branch(c, prefix, f"checkout the {prefix}* branch whose PR you just merged, then re-run this")
    tag = f"v{branch.removeprefix(prefix)}"
    trunk = trunk_branch()
    _ = next_part()  # a setting the sync could not read is refused now, before the tag is public

    pullrequest.require_merged(c, branch, trunk)
    c.run(f"git fetch origin {trunk}", echo=True)
    _require_merge_commit(c, branch, trunk, allow_squash)
    held = held_elsewhere(c, trunk)
    if held is None:
        c.run(f"git checkout {trunk}", echo=True)
        c.run(f"git merge --ff-only origin/{trunk}", echo=True)
    else:  # git refuses a second checkout of it, and nothing below needs one
        print(f'[gitflow] {trunk} is checked out in {held}: bring it up to date there with `git -C "{held}" pull`')
    _publish_tag(c, tag, trunk)

    target = develop_branch()
    if kind == "hotfix":
        release_branch = _open_release_branch(c, remote=True)
        if release_branch is not None:
            target = release_branch

    # The tag is public from here on, so a failure below is a half-finished release that this task is run
    # again to finish: the checkout goes back to the branch it needs to be on, and the sync resumes.
    try:
        sync = _open_sync(c, tag, trunk, target, group, f"`git checkout {branch}`, `inv gitflow.{kind}-finalize`")
    except Exception:
        # Only a failure that stranded the checkout on the sync branch, or detached on the way to it, needs moving:
        # a conflict has already put it back where it was, and says so, and a second move would contradict that.
        if current_branch(c) in (f"sync/{tag}", "HEAD"):
            c.run(f"git checkout {branch}", echo=True, warn=True)
        print(
            f"[gitflow] {tag} is published but its sync into {target} is not open. Fix the cause above and re-run this"
        )
        raise
    if find(RELEASE_HERALD) is None:
        say_skipped(RELEASE_HERALD, "the release notes are GitHub's own list of what merged")
        released = None
    else:
        released = pullrequest.number_of(c, branch)
    # Last, so a failure anywhere above leaves the branch where it was for whoever investigates.
    pullrequest.delete_finished_branch(c, branch)
    next_steps(*_after_sync(kind, tag, sync, released, target if target != develop_branch() else None))


@requires(GH, NETWORK)
@task(help=_FINALIZE_HELP)
def release_finalize(c: Context, group: str | None = None, allow_squash: bool = False):
    """Run once the PR from release_finish has been merged on GitHub: fetches and tags main, then
    opens a second PR carrying the release into develop. PR mode only — local mode's
    release_finish already does all of this in one step."""
    _finalize(c, "release", group, allow_squash)


@requires(GH, NETWORK)
@task(help=_FINALIZE_HELP)
def hotfix_finalize(c: Context, group: str | None = None, allow_squash: bool = False):
    """Run once the PR from hotfix_finish has been merged on GitHub: fetch and tag main.

    Then it opens a second PR carrying the hotfix into develop — or into an open release/* branch
    instead, per nvie, if one exists. PR mode only — local mode's hotfix_finish already does all of
    this in one step."""
    _finalize(c, "hotfix", group, allow_squash)


@task
def support_start(c: Context, version: str, base: str):
    """Branch support/<version> off <base> (a commit on main — a tag, SHA, or old release branch),
    for maintaining an old release line in parallel with ongoing development.

    Matches nvie's own git-flow tool's scope for this exactly (its README: "For support branches,
    the <base> arg must be a commit on master") — start only, no finish/merge-back task, because
    there isn't one: a support branch is a long-lived, permanently diverging line, not a
    short-lived branch that reconverges with develop/main. Branch creation itself is always local,
    same as release_start/hotfix_start — nothing to protect yet.

    The base must be on the trunk, which is what nvie's tool requires too and nothing here checked: a
    line cut from a branch that was never released would patch code no one shipped."""
    trunk = trunk_branch()
    if not c.run(f"git merge-base --is-ancestor {quote(base)} {trunk}", hide=True, warn=True).ok:
        raise Refusal(
            f"{base} is not on {trunk}, so it is not something that shipped — a support line is cut from a "
            f"release: pass a tag (`git tag --list 'v*'`) or a commit that {trunk} contains"
        )
    c.run(f"git checkout -b support/{version} {base}", echo=True)
    next_steps(
        f"Push support/{version} to origin first: a patch's pull request needs it there as its base.",
        f"support/{version} created — protect it exactly like main: it ships to prod just the same.",
        f"To patch it: inv gitflow.support-hotfix-start --support={version} --bump=patch "
        "(inv trunkflow.support-hotfix-start in a trunk repository)",
        "This branch never merges back into develop/main — that would pull old-line code forward into new development.",
    )


def _support_hotfix_start(c: Context, support: str, bump: str, group: str | None = None) -> str:
    target = f"support/{support}"
    with _at_the_tip_of(c, target, "support-hotfix-start"):
        version = next_version(current_version(c, group=group), bump, rc=False)
        pullrequest.require_tag_absent(c, f"v{version}")
    branch = f"support-hotfix/{support}/{version}"
    c.run(f"git checkout -b {branch}", echo=True)
    bump_version(c, bump, group=group, tag=False, rc=False)
    return branch


@requires(NETWORK)
@task
def support_hotfix_start(c: Context, support: str, bump: str, group: str | None = None):
    """Branch a patch off support/<support> to fix something on that maintenance line, then bump
    the version on the patch branch straight to its final value.

    There is no tag yet and no candidate cycle: a support patch is the narrowest change there is.
    support/* is protected exactly like main — it produces artifacts that ship to prod — so
    patching it goes through the same start/finish/finalize shape as a regular hotfix, just
    targeting the support branch instead of main. Never
    touches develop or the release-branch redirect rule: those exist to keep an active mainline
    release in sync, which has nothing to do with an already-diverged support line."""
    branch = _support_hotfix_start(c, support, bump, group=group)
    next_steps(f"When ready to ship: inv gitflow.support-hotfix-finish --support={support} (from the {branch} branch)")


def _support_hotfix_branch_and_tag(c: Context, support: str) -> tuple[str, str]:
    prefix = f"support-hotfix/{support}/"
    branch = _require_branch(c, prefix, f"checkout the {prefix}* branch for this support line first")
    return branch, f"v{branch.removeprefix(prefix)}"


@requires(GH, NETWORK)
@task
def support_hotfix_finish(
    c: Context,
    support: str,
    push: bool = False,
    local: bool = False,
    title: str | None = None,
    body_file: str | None = None,
):
    """PR mode (default): opens a PR merging the patch branch into support/<support> and stops —
    run support_hotfix_finalize once it's merged. --local does the old direct merge+tag+delete in
    one step; push (--local only) additionally pushes the support branch + tag."""
    branch, tag = _support_hotfix_branch_and_tag(c, support)
    target = f"support/{support}"

    if local:
        c.run(f"git checkout {target}", echo=True)
        c.run(f"git merge --no-ff {branch}", echo=True)
        c.run(f"git tag {tag}", echo=True)
        c.run(f"git branch -d {branch}", echo=True)
        if push:
            c.run(f"git push origin {target}", echo=True)
            c.run(f"git push origin {tag}", echo=True)
        return

    title, body = pullrequest.pr_text(title, body_file, f"Support patch {tag}", f"Merging {branch} into {target}.")
    url = pullrequest.open_pr(c, branch, target, title, body)
    next_steps(
        f"PR opened: {url}",
        f"Once it's approved and merged on GitHub, run: inv gitflow.support-hotfix-finalize --support={support} "
        f"(from the {branch} branch)",
    )


@requires(GH, NETWORK)
@task
def support_hotfix_finalize(c: Context, support: str):
    """Run once the PR from support_hotfix_finish has been merged on GitHub: fetches
    support/<support> and tags the new tip. No second PR — unlike release/hotfix finalize, a
    support patch never carries into develop. PR mode only — local mode's support_hotfix_finish
    already does all of this in one step."""
    branch, tag = _support_hotfix_branch_and_tag(c, support)
    target = f"support/{support}"

    pullrequest.require_merged(c, branch, target)
    # The patch pull request's own commit, not the line's tip: a second patch may have merged since, and
    # a tag on the tip would ship what was never reviewed for this one (the same rule as trunkflow.finalize).
    oid = pullrequest.merge_commit(c, branch)
    c.run(f"git fetch origin {target}", echo=True)
    c.run(f"git checkout {target}", echo=True)
    c.run(f"git merge --ff-only origin/{target}", echo=True)
    c.run(f"git tag {tag} {oid}", echo=True)
    c.run(f"git push origin {tag}", echo=True)
    pullrequest.delete_finished_branch(c, branch)
    next_steps(f"{tag} tagged on {target} — this support patch is fully finished, nothing else to run.")
