"""Tests for repo_tasks.trunkflow: asserts the exact git command sequence `cut` builds via invoke's
MockContext, following test_gitflow.py's style. The version arithmetic comes from
version.next_version's pure function over this repo's real pyproject.toml version, the same fixture
value test_version.py and test_gitflow.py rely on — bump-my-version is never actually run."""

import re
import shlex
import sys

import pytest
from invoke import Collection, MockContext, Result

from repo_tasks import gitflow, shell, trunkflow

BRANCH = "git rev-parse --abbrev-ref HEAD"
STATUS = "git status --porcelain"
FETCH = "git fetch --quiet origin"
# A *compiled* pattern, not a string: MockContext regex-matches a key only when it has a
# `.match` attribute, so a plain string key is only ever compared literally — and the bump's
# `--config-file` is a NamedTemporaryFile whose path differs every run.
BUMP_COMMAND = f"{shlex.quote(sys.executable)} -m bumpversion bump"
BUMP = re.compile(re.escape(BUMP_COMMAND) + " .*")


@pytest.fixture(autouse=True)
def posix_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    """The expected commands below are bash's. `test_shell.py` covers what each shell really reads."""
    monkeypatch.setattr(shell, "WINDOWS", False)


def _counts(behind="0", ahead="0", branch="main"):
    return {
        f"git rev-list --count {branch}..origin/{branch}": Result(stdout=f"{behind}\n", exited=0),
        f"git rev-list --count origin/{branch}..{branch}": Result(stdout=f"{ahead}\n", exited=0),
    }


def _ctx(*, branch="main", dirty=False, behind="0", ahead="0"):
    return MockContext(
        run={
            BRANCH: Result(stdout=f"{branch}\n", exited=0),
            STATUS: Result(stdout=" M src/x.py\n" if dirty else "", exited=0),
            FETCH: Result(exited=0),
            **_counts(behind=behind, ahead=ahead),
            BUMP: Result(exited=0),
            **{cmd: Result(exited=0) for cmd in ("git push origin main", "git push origin v0.2.0", "uv lock --check")},
        },
        repeat=True,
    )


def test_cut_bumps_and_tags_straight_to_a_final_version():
    c = _ctx()
    trunkflow.cut.body(c)
    calls = [call[0][0] for call in c.run.call_args_list]
    bump = next(cmd for cmd in calls if cmd.startswith(BUMP_COMMAND))
    assert bump.startswith(f"{BUMP_COMMAND} minor --config-file ")
    # The subject is the version this bump lands on, so assert the flag carrying it rather than
    # searching the whole command: that string also holds a NamedTemporaryFile path, and `rc` is two
    # adjacent letters out of tempfile's random alphabet — roughly one run in twenty produced a name
    # like `tmpe8ifurcm.toml` and failed a test the version arithmetic had passed.
    assert bump.endswith("--new-version 0.2.0")


def test_cut_pushes_nothing_by_default():
    """The tag push is the release gate, so it is never a side effect of asking for a bump."""
    c = _ctx()
    trunkflow.cut.body(c)
    calls = [call[0][0] for call in c.run.call_args_list]
    assert not [cmd for cmd in calls if cmd.startswith("git push")]


def test_cut_pushes_both_when_asked():
    c = _ctx()
    trunkflow.cut.body(c, push=True)
    calls = [call[0][0] for call in c.run.call_args_list]
    assert calls[-2:] == ["git push origin main", "git push origin v0.2.0"]


def test_cut_refuses_when_not_on_the_trunk():
    c = _ctx(branch="feature/x")
    with pytest.raises(ValueError, match="on feature/x, not main"):
        trunkflow.cut.body(c)


def test_cut_refuses_a_dirty_tree():
    """A bump commits every file the version appears in, so anything else modified would ride along."""
    c = _ctx(dirty=True)
    with pytest.raises(ValueError, match="working tree is not clean"):
        trunkflow.cut.body(c)


def test_cut_refuses_when_behind_the_remote():
    c = _ctx(behind="3")
    with pytest.raises(ValueError, match=r"3 commit\(s\) behind"):
        trunkflow.cut.body(c)


def test_cut_proceeds_when_ahead_of_the_remote():
    """Being ahead is the normal case — those commits are what the release contains."""
    c = _ctx(ahead="2")
    trunkflow.cut.body(c)
    calls = [call[0][0] for call in c.run.call_args_list]
    assert any(cmd.startswith(BUMP_COMMAND) for cmd in calls)


def test_cut_takes_a_named_branch():
    c = MockContext(
        run={
            BRANCH: Result(stdout="trunk\n", exited=0),
            STATUS: Result(stdout="", exited=0),
            FETCH: Result(exited=0),
            **_counts(branch="trunk"),
            BUMP: Result(exited=0),
            "git push origin trunk": Result(exited=0),
            "git push origin v0.2.0": Result(exited=0),
            "uv lock --check": Result(exited=0),
        },
        repeat=True,
    )
    trunkflow.cut.body(c, branch="trunk", push=True)
    assert "git push origin trunk" in [call[0][0] for call in c.run.call_args_list]


# ---------------------------------------------------------------------------
# a protected trunk: cut --pr, then finalize once the pull request is merged
# ---------------------------------------------------------------------------

PR_URL = "https://github.com/example/repo/pull/9"
CREATE_PR = "gh pr create --base main --head release/0.2.0 --title 'Release 0.2.0' --body 'Releasing 0.2.0 from main.'"
OID = "a" * 40


def _pr_ctx(**kwargs):
    c = _ctx(**kwargs)
    for command, result in {
        "git tag --list v0.2.0": Result(stdout="", exited=0),
        "git checkout -b release/0.2.0": Result(exited=0),
        "git push -u origin release/0.2.0": Result(exited=0),
        CREATE_PR: Result(stdout=f"{PR_URL}\n", exited=0),
    }.items():
        c.set_result_for("run", command, result)
    return c


def test_cut_pr_branches_bumps_without_tagging_and_opens_the_pull_request(capsys):
    c = _pr_ctx()
    trunkflow.cut.body(c, pr=True)
    calls = [call[0][0] for call in c.run.call_args_list]
    bump = next(cmd for cmd in calls if cmd.startswith(BUMP_COMMAND))
    assert bump.endswith("--new-version 0.2.0")
    assert (
        calls.index("git checkout -b release/0.2.0")
        < calls.index(bump)
        < calls.index("git push -u origin release/0.2.0")
    )
    out = capsys.readouterr().out
    assert PR_URL in out
    assert "inv trunkflow.finalize" in out


def test_cut_pr_never_tags_on_the_trunk_or_pushes_it():
    """The trunk is protected: the bump rides a branch and the tag waits for the merge."""
    c = _pr_ctx()
    trunkflow.cut.body(c, pr=True)
    calls = [call[0][0] for call in c.run.call_args_list]
    assert not [cmd for cmd in calls if cmd.startswith("git push origin")]
    assert not [cmd for cmd in calls if cmd.startswith("git tag ") and "--list" not in cmd]


def test_cut_pr_takes_a_title_and_a_body_file(tmp_path):
    body = tmp_path / "body.md"
    body.write_text("Described.\n", encoding="utf-8")
    c = _pr_ctx()
    c.set_result_for(
        "run",
        "gh pr create --base main --head release/0.2.0 --title 'Ship 0.2' --body 'Described.\n'",
        Result(stdout="u\n"),
    )
    trunkflow.cut.body(c, pr=True, title="Ship 0.2", body_file=str(body))
    assert c.run.call_args_list[-1][0][0].startswith("gh pr create --base main --head release/0.2.0 --title 'Ship 0.2'")


def test_cut_pr_refuses_a_version_whose_tag_already_exists():
    c = _pr_ctx()
    c.set_result_for("run", "git tag --list v0.2.0", Result(stdout="v0.2.0\n", exited=0))
    with pytest.raises(ValueError, match=r"v0\.2\.0 already exists"):
        trunkflow.cut.body(c, pr=True)
    assert "git checkout -b release/0.2.0" not in [call[0][0] for call in c.run.call_args_list]


def _finalize_ctx(branch="release/0.2.0", state="MERGED", tag_exists=False):
    return MockContext(
        run={
            BRANCH: Result(stdout=f"{branch}\n", exited=0),
            f"gh pr view {branch} --json state --jq .state": Result(stdout=f"{state}\n", exited=0),
            f"gh pr view {branch} --json mergeCommit --jq .mergeCommit.oid": Result(stdout=f"{OID}\n", exited=0),
            "git tag --list v0.2.0": Result(stdout="v0.2.0\n" if tag_exists else "", exited=0),
            "git fetch origin main": Result(exited=0),
            "git checkout main": Result(exited=0),
            "git merge --ff-only origin/main": Result(exited=0),
            f"git tag v0.2.0 {OID}": Result(exited=0),
            "git push origin v0.2.0": Result(exited=0),
            f"git branch -D {branch}": Result(exited=0),
            f"git ls-remote --heads origin {branch}": Result(stdout="", exited=0),
        }
    )


def test_finalize_tags_the_commit_the_pull_request_left_not_the_trunks_tip(capsys):
    """Other pull requests may have merged since; the tag names the reviewed commit."""
    c = _finalize_ctx()
    trunkflow.finalize.body(c)
    assert [call[0][0] for call in c.run.call_args_list] == [
        BRANCH,
        "gh pr view release/0.2.0 --json state --jq .state",
        "gh pr view release/0.2.0 --json mergeCommit --jq .mergeCommit.oid",
        "git tag --list v0.2.0",
        "git fetch origin main",
        "git checkout main",
        "git merge --ff-only origin/main",
        f"git tag v0.2.0 {OID}",
        "git push origin v0.2.0",
        "git branch -D release/0.2.0",
        "git ls-remote --heads origin release/0.2.0",
    ]
    assert "inv release.create --tag v0.2.0" in capsys.readouterr().out


def test_finalize_refuses_off_a_release_branch():
    with pytest.raises(ValueError, match=r"not on a release/\* branch"):
        trunkflow.finalize.body(_finalize_ctx(branch="main"))


@pytest.mark.parametrize("state", ["OPEN", "CLOSED"])
def test_finalize_refuses_a_pull_request_that_is_not_merged(state):
    c = _finalize_ctx(state=state)
    with pytest.raises(ValueError, match="not merged yet"):
        trunkflow.finalize.body(c)
    assert not [call[0][0] for call in c.run.call_args_list if call[0][0].startswith(("git tag ", "git push"))]


def test_finalize_refuses_a_tag_that_already_exists():
    with pytest.raises(ValueError, match=r"v0\.2\.0 already exists"):
        trunkflow.finalize.body(_finalize_ctx(tag_exists=True))


def test_a_trunk_repository_can_patch_an_old_release_without_listing_gitflow():
    """The support tasks are gitflow's own public tasks under the same names, so a trunk repository
    finds them in its own namespace."""
    names = Collection.from_module(trunkflow).task_names
    assert {"support-start", "support-hotfix-start", "support-hotfix-finish", "support-hotfix-finalize"} <= set(names)
    assert trunkflow.support_start is gitflow.support_start
