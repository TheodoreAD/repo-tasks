"""Tests for repo_tasks.gitflow: asserts the exact git/gh command sequence each task builds via
invoke's MockContext, following test_quality.py's existing style. PR mode (the default) is
exercised via exact command-string dict stubs since gh pr create's command is fully deterministic
given branch/version; local mode and release_start/hotfix_start still use MockContext's blanket
run=True stub, since their branch name comes from version.next_version's pure arithmetic on this
repo's real pyproject.toml version (same fixture value test_version.py relies on), not from
actually running bump-my-version."""

import re
import shlex
import sys

import pytest
from invoke import MockContext, Result

from repo_tasks import gitflow, shell
from repo_tasks.version import Version

BUMP_COMMAND = f"{shlex.quote(sys.executable)} -m bumpversion bump"


@pytest.fixture(autouse=True)
def posix_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    """The expected commands below are bash's. `test_shell.py` covers what each shell really reads."""
    monkeypatch.setattr(shell, "WINDOWS", False)


@pytest.fixture(autouse=True)
def no_skills(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests pin what a repository without the skills gets, whatever this clone has installed. What
    each skill adds is driven through a real script in tests/integration/test_gitflow_lab.py."""
    monkeypatch.setattr(gitflow, "find", lambda script: None)


@pytest.fixture(autouse=True)
def syncback_calls(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[tuple[object, ...]]]:
    """What the two real-git steps of a finish were asked to do, recorded instead of run. They shell
    out for real, so their behaviour is tested against local repositories in
    tests/integration/test_gitflow_lab.py; here only the sequence around them is pinned."""
    calls: dict[str, list[tuple[object, ...]]] = {"settle": [], "merge": []}
    monkeypatch.setattr(gitflow, "settle_version", lambda c, *args: calls["settle"].append(args) or "0.3.0.dev0")
    monkeypatch.setattr(gitflow, "merge_into", lambda c, *args: calls["merge"].append(args) or "0.3.0.dev0")
    return calls


STATUS = "git status --porcelain"
FOR_EACH_REF = 'git for-each-ref --format="%(refname:short)" refs/heads/release/*'
ALL_RELEASES = 'git tag --list "v[0-9]*"'
LS_REMOTE_RELEASES = 'git ls-remote --heads origin "refs/heads/release/*"'
WORKTREES = "git worktree list --porcelain"
PR_URL = "https://github.com/example/repo/pull/42"
SHA = "0" * 40


def _heads(*branches):
    """`git ls-remote --heads` output naming each branch."""
    return "".join(f"{SHA}\trefs/heads/{branch}\n" for branch in branches)


def _rev_parse(branch):
    return {"git rev-parse --abbrev-ref HEAD": Result(stdout=f"{branch}\n", exited=0)}


def _gh_pr_command(base, head, title, body):
    """The exact command `_open_pr` builds.

    Single quotes, spelled out here rather than produced by calling `shell.quote` — a helper that
    quoted the same way the code does would pass whatever the code did, including going back to the
    double quotes that let a title's backticks run.
    """
    return f"gh pr create --base {base} --head {head} --title '{title}' --body '{body}'"


def _gh_pr(base, head, title, body):
    return {_gh_pr_command(base, head, title, body): Result(stdout=f"{PR_URL}\n", exited=0)}


def _ok(*commands):
    return {c: Result(exited=0) for c in commands}


def _held_nowhere(branch="feature/x"):
    """What `held_elsewhere` asks: which branch this is, and that no other worktree has the one wanted."""
    return {**_rev_parse(branch), WORKTREES: Result(stdout=f"worktree /repo\nbranch refs/heads/{branch}\n", exited=0)}


def _pr_state_command(branch):
    return f"gh pr view {branch} --json state --jq .state"


def _pr_state(branch: str, state: str | None = "MERGED"):
    """`gh` answers the head branch's PR state; `exited=1` (no `state`) is gh's own "no pull
    requests found" — the shape `_require_merged_pr` sees when *_finish never ran."""
    if state is None:
        return {_pr_state_command(branch): Result(exited=1)}
    return {_pr_state_command(branch): Result(stdout=f"{state}\n", exited=0)}


def _open_pr_query(branch, url=""):
    """Whether `branch` has an open pull request; "" is none."""
    return {f"gh pr list --head {branch} --state open --json url --jq .[0].url": Result(stdout=f"{url}\n", exited=0)}


def _not_started(branch):
    """What a start asks before it cuts `branch`: whether it exists here or on origin, and which candidates
    of its version were ever tagged. Nothing and none."""
    kind, version = branch.split("/", 1)
    other = f"{'hotfix' if kind == 'release' else 'release'}/{version}"  # the kind that could hold the same number
    commands = (
        f'git for-each-ref --format="%(refname:short)" refs/heads/{other}',
        f"git ls-remote --heads origin refs/heads/{other}",
        f'git for-each-ref --format="%(refname:short)" refs/heads/{branch}',
        f"git ls-remote --heads origin refs/heads/{branch}",
        f'git tag --list "v{version}rc*"',
        f'git ls-remote --tags origin "refs/tags/v{version}rc*"',
    )
    return {command: Result(stdout="", exited=0) for command in commands}


def _tag_list(tag, exists=False):
    return {f"git tag --list {tag}": Result(stdout=f"{tag}\n" if exists else "", exited=0)}


# ---------------------------------------------------------------------------
# feature
# ---------------------------------------------------------------------------


def test_feature_start(c):
    gitflow.feature_start.body(c, name="foo")
    assert c.run.call_args_list[0] == (("git checkout -b feature/foo develop",), {"echo": True})


def test_feature_start_quotes_a_name_that_is_not_one_shell_word(c):
    """`--name` is the one free-text argument here. Unquoted, a space made git read the rest of the
    name as the start point — `git checkout -b feature/add login develop` creates `feature/add`
    from `login`, and fails about a ref rather than about the name."""
    gitflow.feature_start.body(c, name="add login")
    assert c.run.call_args_list[0] == (("git checkout -b 'feature/add login' develop",), {"echo": True})


def test_feature_finish_pr_mode_opens_a_pr_against_develop(capsys):
    c = MockContext(
        run={
            **_ok("git push -u origin feature/foo"),
            **_gh_pr("develop", "feature/foo", "Feature: foo", "Merging feature/foo into develop."),
        }
    )
    gitflow.feature_finish.body(c, name="foo")
    assert c.run.call_args_list == [
        (("git push -u origin feature/foo",), {"echo": True}),
        (
            (_gh_pr_command("develop", "feature/foo", "Feature: foo", "Merging feature/foo into develop."),),
            {"echo": True},
        ),
    ]
    out = capsys.readouterr().out
    assert PR_URL in out
    assert "Next steps" in out


def test_feature_finish_local_merges_directly(c):
    gitflow.feature_finish.body(c, name="foo", local=True)
    assert c.run.call_args_list == [
        (("git checkout develop",), {"echo": True}),
        (("git merge --no-ff feature/foo",), {"echo": True}),
        (("git branch -d feature/foo",), {"echo": True}),
    ]


# ---------------------------------------------------------------------------
# release_start / hotfix_start
# ---------------------------------------------------------------------------


# The blanket `c` fixture answers `git remote` with nothing, so these start tests run as a clone with
# no origin: the stale-base check has nothing to compare and the sequence goes straight on. The
# check itself is covered with an origin further down.


def test_release_start_branches_off_develop_before_bumping_to_rc1(c):
    gitflow.release_start.body(c, bump="minor")
    call_strings = [call[0][0] for call in c.run.call_args_list]
    assert call_strings[0] == STATUS  # a dirty tree is refused before any branch is made
    assert call_strings[2] == WORKTREES  # another worktree that has develop would refuse the checkout
    assert call_strings[3] == "git checkout develop"
    assert call_strings[4] == "git remote"  # the stale-base check, then the same question for the trunk check
    assert call_strings[5] == "git remote"
    assert call_strings[6] == ALL_RELEASES  # what has shipped, which the release's version is counted from
    assert call_strings[7] == "git tag --list v0.2.0"  # the final version's tag, which is the branch's name
    cut = call_strings.index("git checkout -b release/0.2.0")
    assert set(_not_started("release/0.2.0")) & set(call_strings[8:cut])  # refused if it was started before
    # A final develop version: rc1 is bump-my-version's own arithmetic for `minor`, no --new-version.
    assert call_strings[cut + 1].startswith(f"{BUMP_COMMAND} minor --config-file ")
    assert "--new-version" not in call_strings[cut + 1]


@pytest.mark.parametrize("task", ["release_start", "hotfix_start"])
def test_a_start_refuses_a_dirty_tree_before_it_makes_a_branch(task):
    """Found by the lab: the refusal used to come from bump-my-version, after the branch existed, which
    left the user on a half-started release/X with their edits still uncommitted."""
    c = MockContext(run={STATUS: Result(stdout=" M src/app.py\n", exited=0)})
    with pytest.raises(ValueError, match="working tree is not clean"):
        getattr(gitflow, task).body(c, bump="minor")
    assert [call[0][0] for call in c.run.call_args_list] == [STATUS]


def test_hotfix_start_branches_off_main_and_bumps_straight_to_final(c):
    gitflow.hotfix_start.body(c, bump="patch")
    call_strings = [call[0][0] for call in c.run.call_args_list]
    assert call_strings[3] == "git checkout main"
    assert call_strings[5] == "git tag --list v0.1.1"
    cut = call_strings.index("git checkout -b hotfix/0.1.1")
    assert call_strings[cut + 1].startswith(f"{BUMP_COMMAND} patch --config-file ")
    assert call_strings[cut + 1].endswith(" --new-version 0.1.1")


def test_hotfix_start_rc_opts_into_the_candidate_cycle(c, capsys):
    gitflow.hotfix_start.body(c, bump="patch", rc=True)
    call_strings = [call[0][0] for call in c.run.call_args_list]
    cut = call_strings.index("git checkout -b hotfix/0.1.1")  # still named after the final
    assert "--new-version" not in call_strings[cut + 1]
    assert "release-candidate" in capsys.readouterr().out


def _start_context(behind: str, fetch_ok: bool = True) -> MockContext:
    """A clone with an origin, `behind` commits behind it on develop, everything after the check
    answered so a start that passes it can run to the end."""
    return MockContext(
        run={
            **_held_nowhere(),
            **_ok("git checkout develop", "git checkout -b release/0.2.0"),
            **_not_started("release/0.2.0"),
            STATUS: Result(stdout="", exited=0),
            "git remote": Result(stdout="origin\n", exited=0),
            "git fetch origin develop": Result(exited=0 if fetch_ok else 128, stderr="" if fetch_ok else "fatal"),
            "git rev-list --count develop..origin/develop": Result(stdout=f"{behind}\n", exited=0),
            "git fetch origin main": Result(exited=0),
            "git merge-base --is-ancestor origin/main develop": Result(exited=0),
            ALL_RELEASES: Result(stdout="", exited=0),
            **_tag_list("v0.2.0"),
            re.compile(re.escape(BUMP_COMMAND) + " minor .*"): Result(exited=0),
        }
    )


def test_start_refuses_a_base_that_is_behind_origin():
    """Found by the gitflow twin test: a start branches off the local base, so a clone that had not
    pulled cut its release from an old commit, silently. Refused before any branch exists."""
    c = _start_context(behind="3")
    with pytest.raises(ValueError, match=re.escape("develop is 3 commit(s) behind origin/develop")):
        gitflow.release_start.body(c, bump="minor")
    call_strings = [call[0][0] for call in c.run.call_args_list]
    assert "git fetch origin develop" in call_strings
    assert not any(s.startswith("git checkout -b") for s in call_strings)


def test_start_goes_on_from_a_base_that_is_current():
    c = _start_context(behind="0")
    gitflow.release_start.body(c, bump="minor")
    call_strings = [call[0][0] for call in c.run.call_args_list]
    assert call_strings.index("git rev-list --count develop..origin/develop") < call_strings.index(
        "git checkout -b release/0.2.0"
    )


def test_a_release_is_refused_from_a_develop_that_lacks_the_trunk():
    """A sync pull request that was never merged, or was squashed, leaves the trunk's tip outside
    develop: a hotfix's fix would be missing and the release would conflict at its own pull request."""
    c = _start_context(behind="0")
    c.set_result_for("run", "git merge-base --is-ancestor origin/main develop", Result(exited=1))
    with pytest.raises(ValueError, match=r"develop does not contain main.*MERGE COMMIT"):
        gitflow.release_start.body(c, bump="minor")
    assert not any(call[0][0].startswith("git checkout -b") for call in c.run.call_args_list)


def test_a_hotfix_does_not_need_the_trunk_in_develop():
    """develop lacking main is the normal state while a hotfix is cut, so only a release asks."""
    c = MockContext(
        run={
            **_held_nowhere(),
            **_ok("git checkout main", "git checkout -b hotfix/0.1.1", "git fetch origin main"),
            **_not_started("hotfix/0.1.1"),
            STATUS: Result(stdout="", exited=0),
            "git remote": Result(stdout="origin\n", exited=0),
            "git rev-list --count main..origin/main": Result(stdout="0\n", exited=0),
            "git merge-base --is-ancestor origin/main develop": Result(exited=1),
            **_tag_list("v0.1.1"),
            re.compile(re.escape(BUMP_COMMAND) + " patch .*"): Result(exited=0),
        }
    )
    gitflow.hotfix_start.body(c, bump="patch")
    assert "git merge-base --is-ancestor origin/main develop" not in [call[0][0] for call in c.run.call_args_list]


def test_start_says_what_it_could_not_check_when_the_fetch_fails(capsys):
    """Offline is not a reason to refuse a start, only a reason to say the check was skipped."""
    c = _start_context(behind="0", fetch_ok=False)
    gitflow.release_start.body(c, bump="minor")
    assert "could not fetch origin/develop" in capsys.readouterr().out
    call_strings = [call[0][0] for call in c.run.call_args_list]
    assert "git rev-list --count develop..origin/develop" not in call_strings
    assert "git checkout -b release/0.2.0" in call_strings


# ---------------------------------------------------------------------------
# release_candidate — rcN -> rcN+1, tagged and pushed on the branch itself
# ---------------------------------------------------------------------------


def _candidate_context(branch, current, next_tag):
    return MockContext(
        run={
            **_rev_parse(branch),
            **_tag_list(next_tag),
            **_ok(f"git push origin {branch} {next_tag}"),
            **_open_pr_query(branch),
        }
    )


def test_release_candidate_bumps_rc_tags_and_pushes(monkeypatch, capsys):
    c = _candidate_context("release/0.2.0", "0.2.0rc1", "v0.2.0rc2")
    monkeypatch.setattr(gitflow, "current_version", lambda c, group=None: "0.2.0rc1")
    bumps = []
    monkeypatch.setattr(
        gitflow, "bump_version", lambda c, part, group=None, tag=True, rc=True: bumps.append((part, tag))
    )
    gitflow.release_candidate.body(c)
    assert bumps == [("rc", True)]
    call_strings = [call[0][0] for call in c.run.call_args_list]
    assert call_strings == [
        "git rev-parse --abbrev-ref HEAD",
        "git tag --list v0.2.0rc2",
        "git push origin release/0.2.0 v0.2.0rc2",
        *_open_pr_query("release/0.2.0"),
    ]
    out = capsys.readouterr().out
    assert "v0.2.0rc2 pushed" in out
    assert "inv gitflow.release-finish" in out


def test_release_candidate_works_on_a_hotfix_branch_that_opted_in(monkeypatch, capsys):
    c = _candidate_context("hotfix/0.1.1", "0.1.1rc1", "v0.1.1rc2")
    monkeypatch.setattr(gitflow, "current_version", lambda c, group=None: "0.1.1rc1")
    monkeypatch.setattr(gitflow, "bump_version", lambda c, part, group=None, tag=True, rc=True: None)
    gitflow.release_candidate.body(c)
    assert "inv gitflow.hotfix-finish" in capsys.readouterr().out


def test_release_candidate_refuses_off_a_release_or_hotfix_branch():
    c = MockContext(run=_rev_parse("develop"))
    with pytest.raises(ValueError, match="release/\\* or hotfix/\\*"):
        gitflow.release_candidate.body(c)


def test_release_candidate_refuses_when_the_next_rc_tag_exists(monkeypatch):
    c = MockContext(run={**_rev_parse("release/0.2.0"), **_tag_list("v0.2.0rc2", exists=True)})
    monkeypatch.setattr(gitflow, "current_version", lambda c, group=None: "0.2.0rc1")
    with pytest.raises(ValueError, match=re.escape("v0.2.0rc2 already exists")):
        gitflow.release_candidate.body(c)


def test_release_candidate_refuses_a_final_version(monkeypatch):
    # A hotfix that went straight to final has no candidate to advance.
    c = MockContext(run=_rev_parse("hotfix/0.1.1"))
    monkeypatch.setattr(gitflow, "current_version", lambda c, group=None: "0.1.1")
    with pytest.raises(ValueError, match="final version"):
        gitflow.release_candidate.body(c)


def test_start_raises_before_branching_when_the_versions_tag_already_exists():
    """develop still carrying the pre-release version — a sync/<tag> PR closed unmerged — makes
    the arithmetic land on a version main already shipped. Refused before any branch is cut."""
    c = MockContext(
        run={
            **_held_nowhere(),
            **_ok("git checkout develop"),
            STATUS: Result(stdout="", exited=0),
            "git remote": Result(stdout="", exited=0),
            ALL_RELEASES: Result(stdout="", exited=0),
            **_tag_list("v0.2.0", exists=True),
        }
    )
    with pytest.raises(ValueError, match=re.escape("v0.2.0 already exists")):
        gitflow.release_start.body(c, bump="minor")
    call_strings = [call[0][0] for call in c.run.call_args_list]
    assert not any(s.startswith("git checkout -b") for s in call_strings)


# ---------------------------------------------------------------------------
# release_finish / hotfix_finish — PR mode (default)
# ---------------------------------------------------------------------------


def test_release_finish_pr_mode_opens_a_pr_against_main(capsys):
    c = MockContext(
        run={
            **_rev_parse("release/0.2.0"),
            **_open_pr_query("release/0.2.0"),
            **_ok("git push -u origin release/0.2.0"),
            **_gh_pr("main", "release/0.2.0", "Release 0.2.0", "Merging release/0.2.0 into main."),
        }
    )
    gitflow.release_finish.body(c)
    assert c.run.call_args_list[2:] == [
        (("git push -u origin release/0.2.0",), {"echo": True}),
        (
            (_gh_pr_command("main", "release/0.2.0", "Release 0.2.0", "Merging release/0.2.0 into main."),),
            {"echo": True},
        ),
    ]
    out = capsys.readouterr().out
    assert "inv gitflow.release-finalize" in out


def test_hotfix_finish_pr_mode_opens_a_pr_against_main():
    c = MockContext(
        run={
            **_rev_parse("hotfix/0.1.1"),
            **_open_pr_query("hotfix/0.1.1"),
            **_ok("git push -u origin hotfix/0.1.1"),
            **_gh_pr("main", "hotfix/0.1.1", "Hotfix 0.1.1", "Merging hotfix/0.1.1 into main."),
        }
    )
    gitflow.hotfix_finish.body(c)
    assert c.run.call_args_list[2:] == [
        (("git push -u origin hotfix/0.1.1",), {"echo": True}),
        (
            (_gh_pr_command("main", "hotfix/0.1.1", "Hotfix 0.1.1", "Merging hotfix/0.1.1 into main."),),
            {"echo": True},
        ),
    ]


def test_finish_pr_mode_raises_when_not_on_expected_branch_kind():
    c = MockContext(run=_rev_parse("main"))
    with pytest.raises(ValueError, match="release/"):
        gitflow.release_finish.body(c)


def test_release_finish_drops_the_rc_before_opening_the_pr(monkeypatch):
    """The version main receives is the final one the branch was named after — one more bump
    commit on the branch, before the push that makes the PR."""
    c = MockContext(
        run={
            **_rev_parse("release/0.2.0"),
            **_open_pr_query("release/0.2.0"),
            **_ok("git push -u origin release/0.2.0"),
            **_gh_pr("main", "release/0.2.0", "Release 0.2.0", "Merging release/0.2.0 into main."),
        }
    )
    monkeypatch.setattr(gitflow, "current_version", lambda c, group=None: "0.2.0rc3")
    events = []
    monkeypatch.setattr(
        gitflow, "bump_version", lambda c, part, group=None, tag=True, rc=True: events.append(("bump", part, tag))
    )
    gitflow.release_finish.body(c)
    assert events == [("bump", "final", False)]


def test_release_finish_local_drops_the_rc_before_merging(monkeypatch):
    c = _local_finish_context("release/0.2.0")
    monkeypatch.setattr(gitflow, "current_version", lambda c, group=None: "0.2.0rc1")
    bumps = []
    monkeypatch.setattr(gitflow, "bump_version", lambda c, part, group=None, tag=True, rc=True: bumps.append(part))
    gitflow.release_finish.body(c, local=True)
    assert bumps == ["final"]
    assert c.run.call_args_list[1][0][0] == "git checkout main"


def test_hotfix_finish_has_nothing_to_drop_without_an_rc(monkeypatch):
    c = _local_finish_context("hotfix/0.1.1")
    monkeypatch.setattr(gitflow, "current_version", lambda c, group=None: "0.1.1")
    bumps = []
    monkeypatch.setattr(gitflow, "bump_version", lambda c, part, group=None, tag=True, rc=True: bumps.append(part))
    gitflow.hotfix_finish.body(c, local=True)
    assert bumps == []


# ---------------------------------------------------------------------------
# release_finish / hotfix_finish — local mode
# ---------------------------------------------------------------------------


def _local_finish_context(current_branch, open_release_branch=None):
    version_part = current_branch.split("/", 1)[1]
    merge_back = open_release_branch or "develop"
    return MockContext(
        run={
            **_rev_parse(current_branch),
            "git checkout main": Result(exited=0),
            f"git checkout {merge_back}": Result(exited=0),
            f"git merge --no-ff {current_branch}": Result(exited=0),
            f"git branch -d {current_branch}": Result(exited=0),
            f"git tag v{version_part}": Result(exited=0),
            FOR_EACH_REF: Result(stdout=f"{open_release_branch}\n" if open_release_branch else "", exited=0),
            f"git push origin main {merge_back}": Result(exited=0),
            f"git push origin v{version_part}": Result(exited=0),
        }
    )


def test_a_local_release_settles_the_version_after_merging_back_into_develop(syncback_calls):
    """The merge brings the trunk's released number onto develop, so the version is settled right
    after it: (version before, tag, develop?, group)."""
    gitflow.release_finish.body(_local_finish_context("release/0.2.0"), local=True)
    assert syncback_calls["settle"] == [("0.1.0", "v0.2.0", True, None)]


def test_a_local_hotfix_into_an_open_release_does_not_move_it_to_a_development_version(syncback_calls):
    gitflow.hotfix_finish.body(_local_finish_context("hotfix/0.1.1", open_release_branch="release/0.2.0"), local=True)
    assert syncback_calls["settle"] == [("0.1.0", "v0.1.1", False, None)]


def test_release_finish_local_merges_tags_and_deletes():
    c = _local_finish_context("release/0.2.0")
    gitflow.release_finish.body(c, local=True)
    assert c.run.call_args_list[1:] == [
        (("git checkout main",), {"echo": True}),
        (("git merge --no-ff release/0.2.0",), {"echo": True}),
        (("git tag v0.2.0",), {"echo": True}),
        (("git checkout develop",), {"echo": True}),
        (("git merge --no-ff release/0.2.0",), {"echo": True}),
        (("git branch -d release/0.2.0",), {"echo": True}),
    ]
    call_strings = [call[0][0] for call in c.run.call_args_list]
    assert FOR_EACH_REF not in call_strings  # release never checks for another open release branch


def test_release_finish_local_pushes_when_requested():
    c = _local_finish_context("release/0.2.0")
    gitflow.release_finish.body(c, local=True, push=True)
    assert c.run.call_args_list[-2:] == [
        (("git push origin main develop",), {"echo": True}),
        (("git push origin v0.2.0",), {"echo": True}),
    ]


def test_hotfix_finish_local_merges_into_develop_when_no_release_is_open():
    c = _local_finish_context("hotfix/0.1.1")
    gitflow.hotfix_finish.body(c, local=True)
    assert c.run.call_args_list[1:] == [
        (("git checkout main",), {"echo": True}),
        (("git merge --no-ff hotfix/0.1.1",), {"echo": True}),
        (("git tag v0.1.1",), {"echo": True}),
        ((FOR_EACH_REF,), {"hide": True}),
        (("git checkout develop",), {"echo": True}),
        (("git merge --no-ff hotfix/0.1.1",), {"echo": True}),
        (("git branch -d hotfix/0.1.1",), {"echo": True}),
    ]


def test_hotfix_finish_local_redirects_into_an_open_release_branch():
    """nvie's documented exception: 'when a release branch currently exists, the hotfix changes
    need to be merged into that release branch, instead of develop'."""
    c = _local_finish_context("hotfix/0.1.1", open_release_branch="release/0.2.0")
    gitflow.hotfix_finish.body(c, local=True)
    assert c.run.call_args_list[1:] == [
        (("git checkout main",), {"echo": True}),
        (("git merge --no-ff hotfix/0.1.1",), {"echo": True}),
        (("git tag v0.1.1",), {"echo": True}),
        ((FOR_EACH_REF,), {"hide": True}),
        (("git checkout release/0.2.0",), {"echo": True}),
        (("git merge --no-ff hotfix/0.1.1",), {"echo": True}),
        (("git branch -d hotfix/0.1.1",), {"echo": True}),
    ]


def test_finish_local_raises_when_multiple_release_branches_are_open():
    c = MockContext(
        run={
            **_rev_parse("hotfix/0.1.1"),
            "git checkout main": Result(exited=0),
            "git merge --no-ff hotfix/0.1.1": Result(exited=0),
            "git tag v0.1.1": Result(exited=0),
            FOR_EACH_REF: Result(stdout="release/0.2.0\nrelease/0.3.0\n", exited=0),
        }
    )
    with pytest.raises(ValueError, match="multiple release"):
        gitflow.hotfix_finish.body(c, local=True)


def test_finish_local_raises_when_not_on_expected_branch_kind():
    c = MockContext(run=_rev_parse("main"))
    with pytest.raises(ValueError, match="release/"):
        gitflow.release_finish.body(c, local=True)


# ---------------------------------------------------------------------------
# release_finalize / hotfix_finalize
# ---------------------------------------------------------------------------


def _finalize_context(
    current_branch,
    tag,
    open_release_branch=None,
    still_on_origin=True,
    merged_with_a_commit=True,
    published_tag=False,
    open_sync_pr="",
):
    sync_branch = f"sync/{tag}"
    target = open_release_branch or "develop"
    body = f"Merging {tag} (main) into {target}. {target} now holds 0.3.0.dev0. Merge this with a merge commit."
    return MockContext(
        run={
            **_held_nowhere(current_branch),
            **_pr_state(current_branch),
            "git fetch origin main": Result(exited=0),
            "git merge-base --is-ancestor HEAD origin/main": Result(exited=0 if merged_with_a_commit else 1),
            "git checkout main": Result(exited=0),
            "git merge --ff-only origin/main": Result(exited=0),
            # The tag is looked for on origin first: one already there means an earlier run got this far.
            f"git ls-remote --tags origin refs/tags/{tag}": Result(
                stdout=f"{SHA}\trefs/tags/{tag}\n" if published_tag else ""
            ),
            f"git fetch origin tag {tag}": Result(exited=0),
            f"git merge-base --is-ancestor {tag} origin/main": Result(exited=0),
            f"git rev-parse -q --verify refs/tags/{tag}": Result(exited=1),
            f"git tag {tag} origin/main": Result(exited=0),
            f"git push origin {tag}": Result(exited=0),
            **_open_pr_query(sync_branch, open_sync_pr),
            f"git checkout {current_branch}": Result(exited=0),
            LS_REMOTE_RELEASES: Result(stdout=_heads(open_release_branch) if open_release_branch else "", exited=0),
            **_ok(f"git push -u origin {sync_branch}"),
            **_gh_pr(target, sync_branch, f"Merge {tag} into {target}", body),
            **_ok(f"git branch -D {current_branch}", f"git push origin --delete {current_branch}"),
            f"git ls-remote --heads origin {current_branch}": Result(
                stdout=_heads(current_branch) if still_on_origin else "", exited=0
            ),
        }
    )


def test_release_finalize_fetches_tags_opens_a_develop_pr_and_deletes_the_branch(capsys):
    c = _finalize_context("release/0.2.0", "v0.2.0")
    gitflow.release_finalize.body(c)
    call_strings = [call[0][0] for call in c.run.call_args_list]
    assert call_strings == [
        "git rev-parse --abbrev-ref HEAD",
        _pr_state_command("release/0.2.0"),
        "git fetch origin main",
        "git merge-base --is-ancestor HEAD origin/main",  # a merge commit leaves the branch inside main
        "git rev-parse --abbrev-ref HEAD",
        WORKTREES,  # another worktree that has main would refuse the checkout
        "git checkout main",
        "git merge --ff-only origin/main",
        "git ls-remote --tags origin refs/tags/v0.2.0",  # not published yet, so this run tags it
        "git rev-parse -q --verify refs/tags/v0.2.0",
        "git tag v0.2.0 origin/main",
        "git push origin v0.2.0",
        "gh pr list --head sync/v0.2.0 --state open --json url --jq .[0].url",  # no sync pull request yet
        # merge_into (recorded, tested against real git) cuts sync/v0.2.0 from develop and merges the tag
        "git push -u origin sync/v0.2.0",
        _gh_pr_command(
            "develop",
            "sync/v0.2.0",
            "Merge v0.2.0 into develop",
            "Merging v0.2.0 (main) into develop. develop now holds 0.3.0.dev0. Merge this with a merge commit.",
        ),
        # -D: after a squash merge git sees no ancestry, and the PR state already proved it merged.
        "git branch -D release/0.2.0",
        "git ls-remote --heads origin release/0.2.0",
        "git push origin --delete release/0.2.0",
    ]
    # release_finalize never checks for another open release branch — the redirect rule is
    # hotfix-only, same as local mode.
    assert LS_REMOTE_RELEASES not in call_strings
    out = capsys.readouterr().out
    assert PR_URL in out
    assert "pr-scribe skill is not installed" in out  # what was left out, in one line per skill
    assert "release-herald skill is not installed" in out
    # The last two steps, in order, without either skill: the sync's merge, then the release's notes.
    assert out.splitlines()[-2].endswith(f"gh pr merge {PR_URL} --merge")
    assert out.splitlines()[-1].endswith("inv release.create --tag v0.2.0 --draft")


def test_finalize_skips_the_remote_delete_when_github_already_removed_the_branch():
    c = _finalize_context("release/0.2.0", "v0.2.0", still_on_origin=False)
    gitflow.release_finalize.body(c)
    call_strings = [call[0][0] for call in c.run.call_args_list]
    assert call_strings[-2:] == ["git branch -D release/0.2.0", "git ls-remote --heads origin release/0.2.0"]


def test_hotfix_finalize_targets_develop_when_no_release_is_open():
    c = _finalize_context("hotfix/0.1.1", "v0.1.1")
    gitflow.hotfix_finalize.body(c)
    call_strings = [call[0][0] for call in c.run.call_args_list]
    assert LS_REMOTE_RELEASES in call_strings
    assert any(s.startswith("gh pr create --base develop") for s in call_strings)


def test_hotfix_finalize_redirects_into_an_open_release_branch():
    c = _finalize_context("hotfix/0.1.1", "v0.1.1", open_release_branch="release/0.2.0")
    gitflow.hotfix_finalize.body(c)
    call_strings = [call[0][0] for call in c.run.call_args_list]
    assert any(s.startswith("gh pr create --base release/0.2.0") for s in call_strings)


def test_hotfix_finalize_ignores_release_branches_left_in_the_clone():
    """The bug this pins: PR mode's finalize used to leave the finished release branch in the clone,
    and hotfix_finalize read local refs, so the next hotfix's sync PR went into a release that had
    already shipped and never reached develop. Origin is asked instead, and local refs are never
    read in PR mode — `_finalize_context` does not even answer the local query."""
    c = _finalize_context("hotfix/0.1.1", "v0.1.1")
    gitflow.hotfix_finalize.body(c)
    call_strings = [call[0][0] for call in c.run.call_args_list]
    assert FOR_EACH_REF not in call_strings


def test_hotfix_finalize_raises_when_origin_holds_several_release_branches():
    c = _finalize_context("hotfix/0.1.1", "v0.1.1")
    c.set_result_for("run", LS_REMOTE_RELEASES, Result(stdout=_heads("release/0.2.0", "release/0.3.0"), exited=0))
    with pytest.raises(ValueError, match="multiple release"):
        gitflow.hotfix_finalize.body(c)


def test_finalize_resumes_when_its_tag_is_already_published_inside_the_trunk(capsys):
    """A finalize that failed after pushing its tag is run again to finish: the tag is accepted, not
    recreated, and the sync pull request is opened."""
    c = _finalize_context("release/0.2.0", "v0.2.0", published_tag=True)
    gitflow.release_finalize.body(c)
    call_strings = [call[0][0] for call in c.run.call_args_list]
    assert "git tag v0.2.0 origin/main" not in call_strings
    assert "git push origin v0.2.0" not in call_strings
    assert any(s.startswith("gh pr create --base develop") for s in call_strings)
    assert "already published" in capsys.readouterr().out


def test_finalize_refuses_a_published_tag_that_points_outside_the_trunk():
    """The same name on another commit is not this release, and no task here moves a published tag."""
    c = _finalize_context("release/0.2.0", "v0.2.0", published_tag=True)
    c.set_result_for("run", "git merge-base --is-ancestor v0.2.0 origin/main", Result(exited=1))
    with pytest.raises(ValueError, match="do not move a published tag"):
        gitflow.release_finalize.body(c)
    assert not any(call[0][0].startswith("gh pr create") for call in c.run.call_args_list)


def test_finalize_does_not_open_a_second_sync_pull_request(capsys):
    c = _finalize_context("release/0.2.0", "v0.2.0", published_tag=True, open_sync_pr=PR_URL)
    c.set_result_for("run", "git push origin sync/v0.2.0", Result(exited=0))  # its version, if it had to be settled
    gitflow.release_finalize.body(c)
    call_strings = [call[0][0] for call in c.run.call_args_list]
    assert not any(s.startswith("gh pr create") for s in call_strings)
    assert "already open" in capsys.readouterr().out


def test_a_finalize_that_fails_after_the_tag_returns_to_its_branch_and_says_to_re_run(capsys, monkeypatch):
    c = _finalize_context("release/0.2.0", "v0.2.0")

    def fails(c, *args):
        raise RuntimeError("gh: network is down")

    monkeypatch.setattr(gitflow, "merge_into", fails)
    # the branch the task starts on, then the sync branch the failure left the checkout on
    asked = iter(["release/0.2.0", "sync/v0.2.0"])
    monkeypatch.setattr(gitflow, "current_branch", lambda _c: next(asked))
    with pytest.raises(RuntimeError, match="network is down"):
        gitflow.release_finalize.body(c)
    call_strings = [call[0][0] for call in c.run.call_args_list]
    assert call_strings[-1] == "git checkout release/0.2.0"  # where the re-run has to start
    assert "git branch -D release/0.2.0" not in call_strings  # the finished branch is kept for the retry
    assert "re-run this" in capsys.readouterr().out


def test_a_failure_that_left_the_checkout_elsewhere_does_not_move_it_again(monkeypatch):
    """A conflict puts the checkout back and says so; moving it to the release branch would contradict that."""
    c = _finalize_context("release/0.2.0", "v0.2.0")

    def conflicts(c, *args):
        raise ValueError("merging v0.2.0 into develop conflicts in more than a version line")

    monkeypatch.setattr(gitflow, "merge_into", conflicts)
    with pytest.raises(ValueError, match="conflicts"):
        gitflow.release_finalize.body(c)
    assert "git checkout release/0.2.0" not in [call[0][0] for call in c.run.call_args_list]


def test_finalize_raises_when_not_on_expected_branch_kind():
    c = MockContext(run=_rev_parse("main"))
    with pytest.raises(ValueError, match="release/"):
        gitflow.release_finalize.body(c)


@pytest.mark.parametrize("state", ["OPEN", "CLOSED", None])
def test_finalize_refuses_an_unmerged_pr_before_touching_main(state):
    """`git merge --ff-only origin/main` succeeds trivially when nothing merged, so without this
    guard the tag would land on the old tip and be pushed — the wrong-commit tag state."""
    c = MockContext(run={**_rev_parse("release/0.2.0"), **_pr_state("release/0.2.0", state)})
    with pytest.raises(ValueError, match="not merged yet"):
        gitflow.release_finalize.body(c)
    call_strings = [call[0][0] for call in c.run.call_args_list]
    assert not any(s.startswith("git ") and s != "git rev-parse --abbrev-ref HEAD" for s in call_strings)


# ---------------------------------------------------------------------------
# support_start — start only, no finish/merge-back; matches nvie's own git-flow tool's scope
# ---------------------------------------------------------------------------


def test_support_start_refuses_a_base_the_trunk_does_not_contain():
    """A line cut from something that never shipped would patch code no one released."""
    c = MockContext(run={"git merge-base --is-ancestor feature-tip main": Result(exited=1)})
    with pytest.raises(ValueError, match="feature-tip is not on main"):
        gitflow.support_start.body(c, version="1.4.x", base="feature-tip")
    assert not any(call[0][0].startswith("git checkout") for call in c.run.call_args_list)


def test_support_start_branches_off_the_given_base(c, capsys):
    gitflow.support_start.body(c, version="1.4.x", base="v1.4.0")
    assert [call[0][0] for call in c.run.call_args_list] == [
        "git merge-base --is-ancestor v1.4.0 main",  # the base is something the trunk contains
        "git checkout -b support/1.4.x v1.4.0",
    ]
    out = capsys.readouterr().out
    assert "support/1.4.x" in out
    assert "never merges back" in out
    assert "support-hotfix-start" in out  # points at the actual patch flow, not "commit directly"
    assert "Push support/1.4.x to origin" in out  # a patch's PR needs the branch on origin


# ---------------------------------------------------------------------------
# support_hotfix — a hotfix-shaped flow targeting a support/* branch instead of main. support/* is
# protected exactly like main (it ships to prod too), so patching it needs the same PR discipline —
# but never touches develop or the release-branch redirect rule, since a support line is already
# permanently diverged from the mainline.
# ---------------------------------------------------------------------------


def test_support_hotfix_start_branches_off_the_support_branch_before_bumping(c):
    gitflow.support_hotfix_start.body(c, support="1.4.x", bump="patch")
    call_strings = [call[0][0] for call in c.run.call_args_list]
    assert call_strings[1] == WORKTREES
    assert call_strings[2] == "git checkout support/1.4.x"
    assert call_strings[3] == "git remote"  # the stale-base check, which a support line gets too
    assert call_strings[4] == "git tag --list v0.1.1"
    assert call_strings[5] == "git checkout -b support-hotfix/1.4.x/0.1.1"
    assert "--config-file" in call_strings[6]


def test_support_hotfix_finish_pr_mode_opens_a_pr_against_the_support_branch(capsys):
    c = MockContext(
        run={
            **_rev_parse("support-hotfix/1.4.x/0.1.1"),
            **_ok("git push -u origin support-hotfix/1.4.x/0.1.1"),
            **_gh_pr(
                "support/1.4.x",
                "support-hotfix/1.4.x/0.1.1",
                "Support patch v0.1.1",
                "Merging support-hotfix/1.4.x/0.1.1 into support/1.4.x.",
            ),
        }
    )
    gitflow.support_hotfix_finish.body(c, support="1.4.x")
    out = capsys.readouterr().out
    assert "inv gitflow.support-hotfix-finalize --support=1.4.x" in out


def test_support_hotfix_finish_local_merges_tags_and_deletes():
    branch = "support-hotfix/1.4.x/0.1.1"
    c = MockContext(
        run={
            **_rev_parse(branch),
            "git checkout support/1.4.x": Result(exited=0),
            f"git merge --no-ff {branch}": Result(exited=0),
            "git tag v0.1.1": Result(exited=0),
            f"git branch -d {branch}": Result(exited=0),
        }
    )
    gitflow.support_hotfix_finish.body(c, support="1.4.x", local=True)
    assert c.run.call_args_list[1:] == [
        (("git checkout support/1.4.x",), {"echo": True}),
        ((f"git merge --no-ff {branch}",), {"echo": True}),
        (("git tag v0.1.1",), {"echo": True}),
        ((f"git branch -d {branch}",), {"echo": True}),
    ]


def test_support_hotfix_finish_local_pushes_when_requested():
    branch = "support-hotfix/1.4.x/0.1.1"
    c = MockContext(
        run={
            **_rev_parse(branch),
            "git checkout support/1.4.x": Result(exited=0),
            f"git merge --no-ff {branch}": Result(exited=0),
            "git tag v0.1.1": Result(exited=0),
            f"git branch -d {branch}": Result(exited=0),
            **_ok("git push origin support/1.4.x", "git push origin v0.1.1"),
        }
    )
    gitflow.support_hotfix_finish.body(c, support="1.4.x", local=True, push=True)
    assert c.run.call_args_list[-2:] == [
        (("git push origin support/1.4.x",), {"echo": True}),
        (("git push origin v0.1.1",), {"echo": True}),
    ]


def test_support_hotfix_finalize_tags_the_patch_pull_requests_own_commit_with_no_second_pr(monkeypatch):
    branch = "support-hotfix/1.4.x/0.1.1"
    monkeypatch.setattr(gitflow.pullrequest, "merge_commit", lambda c, name: "abc1234" if name == branch else "")
    c = MockContext(
        run={
            **_rev_parse(branch),
            **_pr_state(branch),
            "git fetch origin support/1.4.x": Result(exited=0),
            "git checkout support/1.4.x": Result(exited=0),
            "git merge --ff-only origin/support/1.4.x": Result(exited=0),
            "git tag v0.1.1 abc1234": Result(exited=0),
            **_ok("git push origin v0.1.1", f"git branch -D {branch}", f"git push origin --delete {branch}"),
            f"git ls-remote --heads origin {branch}": Result(stdout=_heads(branch), exited=0),
        }
    )
    gitflow.support_hotfix_finalize.body(c, support="1.4.x")
    call_strings = [call[0][0] for call in c.run.call_args_list]
    assert call_strings == [
        "git rev-parse --abbrev-ref HEAD",
        _pr_state_command(branch),
        "git fetch origin support/1.4.x",
        "git checkout support/1.4.x",
        "git merge --ff-only origin/support/1.4.x",
        "git tag v0.1.1 abc1234",  # the patch PR's commit, not whatever the line's tip is by now
        "git push origin v0.1.1",
        f"git branch -D {branch}",
        f"git ls-remote --heads origin {branch}",
        f"git push origin --delete {branch}",
    ]
    assert not any(s.startswith("gh pr create") for s in call_strings)  # never carries into develop


def test_support_hotfix_raises_when_not_on_the_matching_support_hotfix_branch():
    c = MockContext(run=_rev_parse("main"))
    with pytest.raises(ValueError, match=re.escape("support-hotfix/1.4.x/")):
        gitflow.support_hotfix_finish.body(c, support="1.4.x")


def test_support_hotfix_raises_for_a_different_support_lines_branch():
    """On support-hotfix/1.5.x/0.1.1 but finishing for support 1.4.x — must not accept it."""
    c = MockContext(run=_rev_parse("support-hotfix/1.5.x/0.1.1"))
    with pytest.raises(ValueError, match=re.escape("support-hotfix/1.4.x/")):
        gitflow.support_hotfix_finish.body(c, support="1.4.x")


def test_hotfix_start_branches_off_the_configured_trunk(c, monkeypatch):
    """The finding the setting exists for. On a repo whose trunk is `master` this task used to run
    `git checkout main` — a ref that does not exist there — with no flag to override, which made the
    whole gitflow module unusable rather than merely awkward.

    The resolver is stubbed rather than driven from a real `repo-tasks.toml`: reading one needs a
    `tmp_cwd`, and these version-dependent tasks resolve their branch name from *this* repo's real
    pyproject.toml (see the module docstring), so moving cwd takes the version away with it.
    `test_projects.py` owns whether the file parses; this owns whether gitflow asks."""
    monkeypatch.setattr(gitflow, "trunk_branch", lambda: "master")
    gitflow.hotfix_start.body(c, bump="patch")
    assert c.run.call_args_list[3] == (("git checkout master",), {"echo": True})  # after the tree and the worktrees


def test_feature_start_branches_off_the_configured_development_branch(c, monkeypatch):
    monkeypatch.setattr(gitflow, "develop_branch", lambda: "integration")
    gitflow.feature_start.body(c, name="foo")
    assert c.run.call_args_list[0] == (("git checkout -b feature/foo integration",), {"echo": True})


# ---------------------------------------------------------------------------
# What the semver rules add: a development develop, the guards at release start, squash detection
# ---------------------------------------------------------------------------


@pytest.fixture
def develop_at(monkeypatch: pytest.MonkeyPatch):
    """Put develop on a version and a release history, without touching a repository.

    Returns the list `set_version` is asked to write, so a test can see the first candidate being
    stated outright instead of bumped."""
    written: list[str] = []

    def arrange(version: str, latest: str | None, impact: str = "none") -> list[str]:
        monkeypatch.setattr(gitflow, "current_version", lambda c, group=None: version)
        monkeypatch.setattr(gitflow, "latest_release", lambda c, ref=None: Version.parse(latest) if latest else None)
        monkeypatch.setattr(gitflow, "impact_since", lambda c, ref, tag=None: impact)
        monkeypatch.setattr(gitflow, "set_version", lambda c, new, group=None, tag=False: written.append(new) or new)
        return written

    return arrange


def _start_clone() -> MockContext:
    """A clone with no origin that answers every command, so a start runs to the end."""
    return MockContext(run=True)


def test_a_release_from_a_development_develop_states_its_first_candidate_outright(develop_at):
    written = develop_at("1.4.0.dev0", latest="1.3.0")
    c = _start_clone()
    gitflow.release_start.body(c, bump="minor")
    call_strings = [call[0][0] for call in c.run.call_args_list]
    assert "git checkout -b release/1.4.0" in call_strings
    assert written == ["1.4.0rc1"]
    assert not any(s.startswith(BUMP_COMMAND) for s in call_strings)  # no part arithmetic on a .dev


def test_a_release_may_be_higher_than_the_development_base(develop_at):
    written = develop_at("1.4.0.dev0", latest="1.3.0")
    gitflow.release_start.body(_start_clone(), bump="major")
    assert written == ["2.0.0rc1"]


def test_a_patch_release_cannot_be_cut_from_a_develop_that_promises_a_minor(develop_at):
    """develop holds work for 1.4.0, so a 1.3.1 cut from it would ship that work under a patch
    number. A patch is a hotfix from the trunk."""
    develop_at("1.4.0.dev0", latest="1.3.0")
    c = _start_clone()
    with pytest.raises(
        ValueError, match=r"below develop's development base 1\.4\.0\.dev0.*--bump=minor ships 1\.4\.0.*hotfix"
    ):
        gitflow.release_start.body(c, bump="patch")
    assert not any(call[0][0].startswith("git checkout -b") for call in c.run.call_args_list)


def test_a_release_is_refused_when_develop_never_received_the_last_sync(develop_at):
    develop_at("1.3.0.dev0", latest="1.3.0")
    with pytest.raises(ValueError, match=r"not above the latest release v1\.3\.0.*semver\.set-next"):
        gitflow.release_start.body(_start_clone(), bump="minor")


def test_the_first_release_is_the_development_base_or_the_next_major(develop_at):
    written = develop_at("0.1.0.dev0", latest=None)
    gitflow.release_start.body(_start_clone(), bump="minor")
    gitflow.release_start.body(_start_clone(), bump="patch")
    gitflow.release_start.body(_start_clone(), bump="major")
    assert written == ["0.1.0rc1", "0.1.0rc1", "1.0.0rc1"]


@pytest.mark.parametrize(
    ("latest", "impact", "bump", "allowed"),
    [
        ("1.3.0", "major", "minor", False),  # from 1.0 a recorded break is a major
        ("1.3.0", "major", "major", True),
        ("1.3.0", "minor", "patch", False),
        ("1.3.0", "minor", "minor", True),
        ("0.14.0", "major", "minor", True),  # under 0.x the surface moving is a minor
        ("1.3.0", "none", "minor", True),  # nothing recorded puts no floor
    ],
)
def test_a_release_is_refused_below_the_impact_recorded_since_the_last_tag(develop_at, latest, impact, bump, allowed):
    develop_at("0.1.0", latest=latest, impact=impact)  # a final develop: the legacy shape still gets the floor
    if allowed:
        gitflow.release_start.body(_start_clone(), bump=bump)
    else:
        with pytest.raises(ValueError, match=f"Impact: {impact}"):
            gitflow.release_start.body(_start_clone(), bump=bump)


@pytest.mark.parametrize(
    ("latest", "goes_on_by", "allowed"),
    [
        ("0.0.2", "patch", True),  # 0.0.x by choice: a patch is the only part it has
        ("0.0.2", "minor", False),
        ("0.3.1", "patch", False),  # past 0.0.x a recorded minor is a minor again
    ],
)
def test_only_a_repository_that_stays_on_0_0_x_has_no_impact_floor(
    develop_at, monkeypatch, latest, goes_on_by, allowed
):
    develop_at("0.0.1", latest=latest, impact="minor")
    monkeypatch.setattr(gitflow, "next_part", lambda: goes_on_by)
    if allowed:
        gitflow.release_start.body(_start_clone(), bump="patch")
    else:
        with pytest.raises(ValueError, match="Impact: minor"):
            gitflow.release_start.body(_start_clone(), bump="patch")


def test_a_repository_that_never_released_has_no_impact_floor(develop_at):
    develop_at("0.1.0", latest=None, impact="major")
    gitflow.release_start.body(_start_clone(), bump="minor")


def test_a_release_pr_squashed_into_the_trunk_is_refused_before_anything_is_tagged():
    c = _finalize_context("release/0.2.0", "v0.2.0", merged_with_a_commit=False)
    with pytest.raises(ValueError, match=r"squashed or rebased.*--allow-squash"):
        gitflow.release_finalize.body(c)
    call_strings = [call[0][0] for call in c.run.call_args_list]
    assert "git tag v0.2.0 origin/main" not in call_strings
    assert "git checkout main" not in call_strings


def test_allow_squash_goes_on_and_says_what_to_expect(capsys, syncback_calls):
    c = _finalize_context("release/0.2.0", "v0.2.0", merged_with_a_commit=False)
    gitflow.release_finalize.body(c, allow_squash=True)
    assert "git tag v0.2.0 origin/main" in [call[0][0] for call in c.run.call_args_list]
    assert "expect a conflict at the next sync" in capsys.readouterr().out
    assert [call[:5] for call in syncback_calls["merge"]] == [("v0.2.0", "develop", "sync/v0.2.0", True, None)]


def test_a_hotfix_sync_into_an_open_release_is_not_a_development_branch(syncback_calls):
    gitflow.hotfix_finalize.body(_finalize_context("hotfix/0.1.1", "v0.1.1", open_release_branch="release/0.2.0"))
    assert [call[:5] for call in syncback_calls["merge"]] == [("v0.1.1", "release/0.2.0", "sync/v0.1.1", False, None)]


# ---------------------------------------------------------------------------
# --title and --body-file: a description written elsewhere is what the pull request carries
# ---------------------------------------------------------------------------


def test_feature_finish_carries_the_title_and_body_it_is_given(tmp_path):
    body = tmp_path / "pr.md"
    body.write_text("## Summary\n\nWhat changed.\n", encoding="utf-8")
    c = MockContext(
        run={
            **_ok("git push -u origin feature/foo"),
            **_gh_pr("develop", "feature/foo", "feat: foo", "## Summary\n\nWhat changed.\n"),
        }
    )
    gitflow.feature_finish.body(c, name="foo", title="feat: foo", body_file=str(body))
    # Only the exact command for this title and body is stubbed, so reaching here means it was built.
    assert c.run.call_args_list[-1][0][0] == _gh_pr_command(
        "develop", "feature/foo", "feat: foo", "## Summary\n\nWhat changed.\n"
    )


@pytest.mark.parametrize("task", ["release", "hotfix"])
def test_release_and_hotfix_finish_take_the_same_title_and_body(task, tmp_path):
    body = tmp_path / "pr.md"
    body.write_text("Described.\n", encoding="utf-8")
    branch = f"{task}/0.2.0"
    c = MockContext(
        run={
            **_rev_parse(branch),
            **_open_pr_query(branch),
            **_ok(f"git push -u origin {branch}"),
            **_gh_pr("main", branch, "Ship it", "Described.\n"),
        }
    )
    finish = gitflow.release_finish if task == "release" else gitflow.hotfix_finish
    finish.body(c, title="Ship it", body_file=str(body))
    assert c.run.call_args_list[-1][0][0] == _gh_pr_command("main", branch, "Ship it", "Described.\n")
