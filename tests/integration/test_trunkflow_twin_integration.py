"""trunkflow's `--pr` mode against a real GitHub repository whose `main` refuses direct pushes.

The unit tier asserts command strings and the lab plays GitHub with a local clone, so neither can see
what the host itself does: refuse a merge method the ruleset does not allow, name the commit a squash
left, or reject a direct push for its owner. This module drives `cut --pr`, a merge on GitHub and
`finalize` against a repository named by `REPO_TASKS_TRUNK_TWIN` (`owner/repo`).

The repository must be set up as `contributing/git-operations.md` says for a protected trunk: a
ruleset on `main` with an empty bypass list requiring a pull request and allowing only the squash
method, repository settings with *Automatically delete head branches* on, and a `pyproject.toml`
whose version is below the next release. Merge commits may stay allowed in the repository's own
settings, since the ruleset is what has to refuse them.

Opt-in like the gitflow twin: it writes PRs and tags to a public repository that stay there, so it
skips unless the variable is set. It reads its starting state from the repository and uses unique
names, so it can run again, and each test starts from a fresh clone.
"""

import os
import subprocess
import time
import uuid
from pathlib import Path

import pytest

from repo_tasks import semver, trunkflow

_TWIN = os.environ.get("REPO_TASKS_TRUNK_TWIN", "")

pytestmark = [
    pytest.mark.skipif(
        not _TWIN,
        reason="set REPO_TASKS_TRUNK_TWIN=owner/repo, a repository with a protected trunk (needs `gh auth`)",
    ),
    pytest.mark.timeout(600),
]


def _run(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(list(args), cwd=root, check=check, capture_output=True, text=True)


def _git(root: Path, *args: str) -> str:
    return _run(root, "git", *args).stdout.strip()


@pytest.fixture
def twin(tmp_path, monkeypatch):
    root = tmp_path / "twin"
    _ = _run(tmp_path, "gh", "repo", "clone", _TWIN, str(root))
    for key, value in (("user.name", "repo-tasks twin test"), ("user.email", "twin-test@example.invalid")):
        _ = _git(root, "config", key, value)
    monkeypatch.chdir(root)
    return root


def _merge(root: Path, branch: str, method: str) -> subprocess.CompletedProcess[str]:
    """`gh pr merge`, retried while GitHub computes a new PR's mergeability. A refusal that names the
    merge method is final and returned at once, so a test can assert on it."""
    result = _run(root, "gh", "pr", "merge", branch, f"--{method}", check=False)
    for _ in range(7):
        if result.returncode == 0 or "not allowed" in result.stderr:
            break
        time.sleep(5)
        result = _run(root, "gh", "pr", "merge", branch, f"--{method}", check=False)
    return result


def _feature_pr(root: Path, name: str) -> str:
    """A pull request into `main` carrying one new file, so a tag can be checked for containing it."""
    branch = f"feature/{name}"
    _ = _git(root, "checkout", "main")
    _ = _git(root, "pull", "--ff-only", "origin", "main")
    _ = _git(root, "checkout", "-b", branch)
    _ = (root / f"{name}.txt").write_text(f"{name}\n", encoding="utf-8", newline="\n")
    _ = _git(root, "add", f"{name}.txt")
    _ = _git(root, "commit", "-m", f"twin test: {name}")
    _ = _git(root, "push", "-u", "origin", branch)
    _ = _run(root, "gh", "pr", "create", "--base", "main", "--head", branch, "--title", name, "--body", "twin test")
    return branch


def test_a_direct_push_to_the_protected_trunk_is_rejected(twin):
    """The premise: if this passes, a pull request is the only way in."""
    _ = _git(twin, "checkout", "main")
    _ = _git(twin, "commit", "--allow-empty", "-m", "twin test: a direct push the ruleset must reject")
    result = _run(twin, "git", "push", "origin", "main", check=False)
    assert result.returncode != 0
    assert "GH013" in result.stderr


def test_the_ruleset_allows_only_a_squash(twin, c):
    """The host, not the task, refuses a merge commit into the trunk, which is why a trunk that
    protects itself this way never needs `--allow-squash`: there is no other method to be refused."""
    _ = _git(twin, "checkout", "main")
    trunkflow.cut.body(c, bump="patch", pr=True)
    release = _git(twin, "branch", "--show-current")
    refused = _merge(twin, release, "merge")
    assert refused.returncode != 0
    assert "not allowed" in refused.stderr
    assert _run(twin, "gh", "pr", "view", release, "--json", "state", "--jq", ".state").stdout.strip() == "OPEN"
    # Finish the release rather than closing it: a closed PR would leave the next run's identically named
    # head branch with an older PR to be confused with.
    assert _merge(twin, release, "squash").returncode == 0
    trunkflow.finalize.body(c)
    assert _git(twin, "ls-remote", "--tags", "origin", f"v{release.removeprefix('release/')}") != ""


def test_finalize_tags_the_release_pull_requests_own_commit_not_the_trunk_tip(twin, c):
    """The release PR is merged first and another PR after it, so the trunk's tip holds work nobody
    reviewed for the release. The tag has to be on the squash commit GitHub made for the release PR."""
    _ = _git(twin, "checkout", "main")
    trunkflow.cut.body(c, bump="patch", pr=True)
    release = _git(twin, "branch", "--show-current")
    tag = f"v{release.removeprefix('release/')}"
    later = f"later-{uuid.uuid4().hex[:8]}"
    later_branch = _feature_pr(twin, later)

    assert _merge(twin, release, "squash").returncode == 0
    assert _merge(twin, later_branch, "squash").returncode == 0
    _ = _git(twin, "checkout", release)
    trunkflow.finalize.body(c)

    _ = _git(twin, "fetch", "origin", "--tags")
    tagged = _git(twin, "rev-parse", f"{tag}^{{commit}}")
    release_commit = _run(
        twin, "gh", "pr", "view", release, "--json", "mergeCommit", "--jq", ".mergeCommit.oid"
    ).stdout.strip()
    tip = _git(twin, "rev-parse", "origin/main")
    assert tagged == release_commit
    assert tagged != tip
    assert f"{later}.txt" not in _git(twin, "ls-tree", "-r", "--name-only", tag).split()
    assert f"{later}.txt" in _git(twin, "ls-tree", "-r", "--name-only", tip).split()
    assert _git(twin, "ls-remote", "--heads", "origin", release) == ""  # finalize removed the branch

    _ = _git(twin, "checkout", "main")
    _ = _git(twin, "merge", "--ff-only", "origin/main")
    semver.verify.body(c)  # a trunk has no development version, and its file is not below its tag
