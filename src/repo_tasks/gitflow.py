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

from pathlib import Path

from invoke import Context, task

from .nextsteps import next_steps
from .projects import current_branch, develop_branch, trunk_branch
from .requirements import GH, NETWORK, requires
from .shell import quote, text_option
from .version import Version, bump_version, current_version, next_version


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
        raise ValueError(
            f"multiple release/* branches exist ({names!r}) — finish or delete the extra one before retrying"
        )
    return names[0] if names else None


def _open_pr(c: Context, branch: str, base: str, title: str, body: str) -> str:
    """Open the PR, quoting the two arguments that carry prose.

    `shell.quote` rather than the `"{title}"` this used to interpolate into: every other argument
    this module builds is a branch name or a version it computed itself, but a title and a body are
    text, and a double-quoted shell string runs what backticks and `$(...)` enclose. A feature named
    after a ticket is enough to reach it — `--name 'fix $(hostname)'` substituted before git ever
    saw it. Nothing here is a privilege boundary (the caller could type the command themselves), so
    this is about a command that does what it says rather than about defence."""
    quoted = quote(branch)
    c.run(f"git push -u origin {quoted}", echo=True)
    with text_option("--body", "--body-file", body) as body_option:
        result = c.run(f"gh pr create --base {base} --head {quoted} --title {quote(title)} {body_option}", echo=True)
    return result.stdout.strip()


def _require_merged_pr(c: Context, branch: str, base: str) -> None:
    """Refuse to finalize until the PR from `branch` into `base` has actually merged. Without this
    the finalize sequence fails open: `git merge --ff-only origin/main` succeeds trivially when
    local and remote main are already equal, so the tag lands on the *old* tip and gets pushed —
    a wrong-commit tag, which is the one release state that can't be cleanly undone once anything
    (a consumer, a tag-triggered publish workflow) has seen it. The PR's state is the only signal
    that survives every merge strategy: a squash or rebase merge leaves no ancestry between the
    branch and main for `git merge-base` to find."""
    result = c.run(f"gh pr view {branch} --json state --jq .state", hide=True, warn=True)
    state = result.stdout.strip() if result.ok else "no PR found"
    if state != "MERGED":
        raise ValueError(
            f"the PR from {branch} into {base} is not merged yet (gh reports: {state}) — merge it on GitHub first, "
            "then re-run this; if it was never opened, run the matching *-finish task"
        )


def _require_tag_absent(c: Context, tag: str) -> None:
    """A release/hotfix about to be named after a version whose tag already exists means the base
    branch never received that version — almost always a `sync/<tag>` PR closed without merging,
    so develop still carries the pre-release version and the arithmetic lands on a number main
    already shipped. Catching it here, before any branch is cut, beats the alternative: nothing
    else notices until `git tag` fails inside *_finalize, after the PR has already been reviewed
    and merged."""
    existing = c.run(f"git tag --list {tag}", hide=True).stdout.strip()
    if existing:
        raise ValueError(
            f"tag {tag} already exists, so the version this branch would carry has already shipped — the base branch "
            f"is behind main. Merge (or recreate) the sync/{tag} PR into it first, then re-run this"
        )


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

    title, body = _pr_text(title, body_file, f"Feature: {name}", f"Merging {branch} into {develop}.")
    url = _open_pr(c, branch, develop, title, body)
    next_steps(
        f"PR opened: {url}",
        "Once it's approved and merged on GitHub, there's nothing else to run — this feature is done.",
    )


def _pr_text(title: str | None, body_file: str | None, default_title: str, default_body: str) -> tuple[str, str]:
    """The title and body a pull request opens with: the caller's, or the placeholder this module
    always wrote. The body is read from a file rather than taken as an argument because a description
    is long, and a shell is the wrong place to carry it."""
    body = Path(body_file).read_text(encoding="utf-8") if body_file else default_body
    return title or default_title, body


def _require_base_current(c: Context, base: str, task_name: str) -> None:
    """Refuse to cut a branch from a local base that is behind origin's.

    A start task branches off whatever the local base holds, so a clone that had not pulled cut its
    release from an old commit, with nothing saying so. Found writing the gitflow twin test, which
    has to pull before every start. Refusing and printing the pull, rather than fast-forwarding
    behind the caller's back, is this package's rule for state a task does not own.

    It fetches, so it needs the network, but it degrades rather than blocks: with no `origin` there
    is nothing to be behind, and a failed fetch is reported and skipped, so an offline start still
    works and says what it could not check."""
    if "origin" not in c.run("git remote", hide=True).stdout.split():
        return
    if not c.run(f"git fetch origin {base}", echo=True, warn=True).ok:
        print(f"[gitflow.{task_name}] could not fetch origin/{base}, so not checking whether {base} is behind it")
        return
    behind = int(c.run(f"git rev-list --count {base}..origin/{base}", hide=True).stdout.strip())
    if behind:
        raise ValueError(
            f"{base} is {behind} commit(s) behind origin/{base}, so the branch would be cut from an old commit — "
            f"run `git pull --ff-only origin {base}`, then re-run this"
        )


def _start(c: Context, kind: str, base: str, bump: str, group: str | None, rc: bool) -> str:
    c.run(f"git checkout {base}", echo=True)
    _require_base_current(c, base, f"{kind}-start")
    # The branch is named after the *final* version it will ship, whether or not the bump lands
    # on rc1 first — the rc cycle happens on the branch, the name is what main gets.
    version = next_version(current_version(c, group=group), bump, rc=False)
    _require_tag_absent(c, f"v{version}")
    branch = f"{kind}/{version}"
    c.run(f"git checkout -b {branch}", echo=True)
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
        raise ValueError(f"not on a {prefix}* branch (currently on {branch!r}) — {hint}")
    return branch


def _release_branch(c: Context) -> str:
    """The current release/* or hotfix/* branch, or a raise naming what was expected — the
    candidate cycle runs on either, since a hotfix can opt into it.

    Not `_require_branch`: two acceptable prefixes rather than one, so the message names a pair.
    Collapsing them would mean a prefix argument that is sometimes a tuple and a message assembled
    from it, which is more machinery than the one call site it would serve."""
    branch = current_branch(c)
    if not branch.startswith(("release/", "hotfix/")):
        raise ValueError(
            f"not on a release/* or hotfix/* branch (currently on {branch!r}) — candidates are cut from the branch "
            "that will ship"
        )
    return branch


@requires(NETWORK)
@task(help={"group": "Version group to bump (default: the repo's own root project)"})
def release_candidate(c: Context, group: str | None = None):
    """Cut the next release candidate on the current release/hotfix branch.

    Bumps `rcN` to `rcN+1`, tags `vX.Y.ZrcN+1` on the branch, and pushes branch and tag — so the
    tag-triggered workflows build and publish staging artifacts. The first candidate is
    `release-start`'s own rc1; this is every one after it."""
    branch = _release_branch(c)
    tag = f"v{next_version(current_version(c, group=group), 'rc')}"
    _require_tag_absent(c, tag)
    bump_version(c, "rc", group=group, tag=True)
    c.run(f"git push origin {branch} {tag}", echo=True)
    next_steps(
        f"{tag} pushed — the tag-triggered workflows build it; deploy that to staging.",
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
    c.run(f"git merge --no-ff {branch}", echo=True)
    c.run(f"git branch -d {branch}", echo=True)

    if push:
        c.run(f"git push origin {trunk} {merge_back}", echo=True)
        c.run(f"git push origin {tag}", echo=True)


def _pr_finish(c: Context, kind: str, group: str | None, title: str | None, body_file: str | None) -> None:
    prefix = f"{kind}/"
    branch = _require_branch(c, prefix, f"checkout the {prefix}* branch you want to finish first")
    version = branch.removeprefix(prefix)
    _drop_rc(c, group)
    trunk = trunk_branch()
    title, body = _pr_text(title, body_file, f"{kind.capitalize()} {version}", f"Merging {branch} into {trunk}.")
    url = _open_pr(c, branch, trunk, title, body)
    next_steps(
        f"PR opened: {url}",
        f"Once it's approved and merged on GitHub, run: inv gitflow.{kind}-finalize (from the {branch} branch)",
    )


_FINISH_HELP = {
    "push": "(--local only) also push branches and tag to the remote",
    "local": "Direct merge instead of a PR — a single-person repo or fast local testing",
    "group": "Version group being released (default: the repo's own root project)",
    "title": "The pull request's title (default: a placeholder)",
    "body_file": "A file holding the pull request's description (default: a placeholder)",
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
    branch), then open a PR merging the release branch into the trunk.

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
    the hotfix branch into the trunk.

    PR mode (default) stops there; run hotfix_finalize once it's merged. --local does the old
    direct merge+tag+develop-or-release-merge+delete in one step; push (--local only) additionally
    pushes branches + tag to the remote."""
    if local:
        _local_finish(c, "hotfix", push, group)
        return
    _pr_finish(c, "hotfix", group, title, body_file)


def _delete_finished_branch(c: Context, branch: str) -> None:
    """Remove a branch whose PR has merged, locally and on origin — what local mode's
    `git branch -d` always did and PR mode never did.

    `-D`, not `-d`: after a squash or rebase merge git sees no ancestry between the branch and the
    trunk and would refuse `-d` on a branch that did merge. `_require_merged_pr` has already
    established that from the PR state, which is the one signal that survives every strategy. The
    remote half is checked first, because GitHub may already have deleted the head branch itself,
    and a delete of a missing ref fails. The merged PR keeps its commits either way."""
    c.run(f"git branch -D {branch}", echo=True)
    if c.run(f"git ls-remote --heads origin {branch}", hide=True).stdout.strip():
        c.run(f"git push origin --delete {branch}", echo=True)


def _finalize(c: Context, kind: str) -> None:
    prefix = f"{kind}/"
    branch = _require_branch(c, prefix, f"checkout the {prefix}* branch whose PR you just merged, then re-run this")
    tag = f"v{branch.removeprefix(prefix)}"
    trunk = trunk_branch()

    _require_merged_pr(c, branch, trunk)
    c.run(f"git fetch origin {trunk}", echo=True)
    c.run(f"git checkout {trunk}", echo=True)
    c.run(f"git merge --ff-only origin/{trunk}", echo=True)
    c.run(f"git tag {tag}", echo=True)
    c.run(f"git push origin {tag}", echo=True)

    target = develop_branch()
    if kind == "hotfix":
        release_branch = _open_release_branch(c, remote=True)
        if release_branch is not None:
            target = release_branch

    sync_branch = f"sync/{tag}"
    c.run(f"git checkout -b {sync_branch}", echo=True)
    url = _open_pr(c, sync_branch, target, f"Sync {tag} into {target}", f"Merging {tag} ({trunk}) into {target}.")
    # Last, so a failure anywhere above leaves the branch where it was for whoever investigates.
    _delete_finished_branch(c, branch)
    next_steps(
        f"PR opened: {url}",
        f"Once it's approved and merged on GitHub, the {kind} is fully finished — nothing else to run.",
    )


@requires(GH, NETWORK)
@task
def release_finalize(c: Context):
    """Run once the PR from release_finish has been merged on GitHub: fetches and tags main, then
    opens a second PR carrying the release into develop. PR mode only — local mode's
    release_finish already does all of this in one step."""
    _finalize(c, "release")


@requires(GH, NETWORK)
@task
def hotfix_finalize(c: Context):
    """Run once the PR from hotfix_finish has been merged on GitHub: fetch and tag main.

    Then it opens a second PR carrying the hotfix into develop — or into an open release/* branch
    instead, per nvie, if one exists. PR mode only — local mode's hotfix_finish already does all of
    this in one step."""
    _finalize(c, "hotfix")


@task
def support_start(c: Context, version: str, base: str):
    """Branch support/<version> off <base> (a commit on main — a tag, SHA, or old release branch),
    for maintaining an old release line in parallel with ongoing development.

    Matches nvie's own git-flow tool's scope for this exactly (its README: "For support branches,
    the <base> arg must be a commit on master") — start only, no finish/merge-back task, because
    there isn't one: a support branch is a long-lived, permanently diverging line, not a
    short-lived branch that reconverges with develop/main. Branch creation itself is always local,
    same as release_start/hotfix_start — nothing to protect yet."""
    c.run(f"git checkout -b support/{version} {base}", echo=True)
    next_steps(
        f"support/{version} created — protect it exactly like main: it ships to prod just the same.",
        f"To patch it: inv gitflow.support-hotfix-start --support={version} --bump=patch",
        "This branch never merges back into develop/main — that would pull old-line code forward into new development.",
    )


def _support_hotfix_start(c: Context, support: str, bump: str, group: str | None = None) -> str:
    target = f"support/{support}"
    c.run(f"git checkout {target}", echo=True)
    _require_base_current(c, target, "support-hotfix-start")
    version = next_version(current_version(c, group=group), bump, rc=False)
    _require_tag_absent(c, f"v{version}")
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

    title, body = _pr_text(title, body_file, f"Support patch {tag}", f"Merging {branch} into {target}.")
    url = _open_pr(c, branch, target, title, body)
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

    _require_merged_pr(c, branch, target)
    c.run(f"git fetch origin {target}", echo=True)
    c.run(f"git checkout {target}", echo=True)
    c.run(f"git merge --ff-only origin/{target}", echo=True)
    c.run(f"git tag {tag}", echo=True)
    c.run(f"git push origin {tag}", echo=True)
    _delete_finished_branch(c, branch)
    next_steps(f"{tag} tagged on {target} — this support patch is fully finished, nothing else to run.")
