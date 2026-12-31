"""The gitflow lab: the real tasks against real git, with no network and no GitHub.

`test_gitflow.py` pins the command strings each task builds, which says nothing about what git does
with them. This is the other half: a bare repository stands in for `origin`, a second clone plays
GitHub (it is the only thing that merges a pull request), and the developer's clone runs the real
`release_start`, `release_finish`, `release_finalize`, `hotfix_*` and `semver.*` tasks against them.
Only the two calls that need `gh` are replaced: whether the PR is merged is answered by the test, and
opening one is a push.

Every scenario answers a question the strategy table in `contributing/release-flow.md` ("What the
strategy lab measured") asked, so the table cannot rot: what does the next release do after the last
one was merged this way, with develop having moved that way. Needs `git` and `bump-my-version` only, so it never skips.
"""

import re
import shlex
import subprocess
import sys
import tomllib
from collections.abc import Callable
from pathlib import Path

import pytest
from invoke import Config, Context, Result, UnexpectedExit

from repo_tasks import gitflow, pullrequest, semver, syncback, trunkflow
from repo_tasks.projects import current_branch
from repo_tasks.refusal import Refusal
from repo_tasks.skillscripts import PR_SCRIBE, RELEASE_HERALD
from repo_tasks.version import set_version

README = "".join(f"line {n}\n" for n in range(1, 6))


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, check=check, capture_output=True, text=True)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


class Lab:
    """One developer clone, one bare origin, one clone that acts as GitHub."""

    def __init__(
        self, root: Path, monkeypatch: pytest.MonkeyPatch, main_shape: str = "bare", trunk_only: bool = False
    ) -> None:
        self.origin = root / "origin.git"
        self.dev = root / "dev"
        self.hub = root / "hub"
        _git(root, "init", "--bare", "-b", "main", str(self.origin))
        for path in (self.dev, self.hub):
            _git(root, "clone", "-q", str(self.origin), str(path))
            for key, value in (("user.name", "Lab"), ("user.email", "lab@example.invalid"), ("core.autocrlf", "false")):
                _git(path, "config", key, value)
        self.merge_oids: dict[str, str] = {}
        self.opened: dict[str, tuple[str, str]] = {}  # head branch -> (title, body)
        self.drafts: set[str] = set()
        # main's first commit: all of the project, or one consumer's shape, a README and nothing else
        _write(self.dev / "README.md", README)
        if trunk_only:
            _write(self.dev / "pyproject.toml", self._pyproject("0.1.0"))
            _write(self.dev / "src" / "app.py", "VALUE = 1\n")
        elif main_shape == "full":
            _write(self.dev / "pyproject.toml", self._pyproject("0.0.0"))
            _write(self.dev / "src" / "app.py", "VALUE = 0\n")
        _git(self.dev, "add", "-A")
        _git(self.dev, "commit", "-qm", "seed")
        _git(self.dev, "branch", "-M", "main")
        _git(self.dev, "push", "-q", "-u", "origin", "main")
        if trunk_only:
            _git(self.dev, "tag", "v0.1.0")
            _git(self.dev, "push", "-q", "origin", "v0.1.0")
        else:
            self._start_develop()
        monkeypatch.chdir(self.dev)
        self.c = Context(config=Config(overrides={"run": {"in_stream": False}}))
        # `gh` is the one thing absent: a PR counts as merged when the test has merged it, opening one is
        # pushing its branch, and the commit it left is the one the test recorded when it merged.
        monkeypatch.setattr(pullrequest, "require_merged", lambda c, branch, base: None)
        monkeypatch.setattr(pullrequest, "open_pr", self._open_pr)
        monkeypatch.setattr(
            pullrequest,
            "existing_pr",
            lambda c, branch: self.url(branch) if branch in self.opened and branch not in self.merge_oids else "",
        )
        monkeypatch.setattr(pullrequest, "update_pr", self._update_pr)
        monkeypatch.setattr(pullrequest, "mark_ready", lambda c, url: self.drafts.discard(self._branch(url)))
        monkeypatch.setattr(pullrequest, "merge_commit", lambda c, branch: self.merge_oids[branch])
        monkeypatch.setattr(pullrequest, "number_of", lambda c, branch: self.number(branch))

    def _start_develop(self) -> None:
        _git(self.dev, "checkout", "-qb", "develop")
        _write(self.dev / "pyproject.toml", self._pyproject("0.1.0.dev0"))
        _write(self.dev / "src" / "app.py", "VALUE = 1\n")
        _git(self.dev, "add", "-A")
        _git(self.dev, "commit", "-qm", "the project, on a development version")
        _git(self.dev, "push", "-q", "-u", "origin", "develop")

    @staticmethod
    def _pyproject(version: str) -> str:
        return f'[project]\nname = "lab"\nversion = "{version}"\n'

    def _open_pr(self, c: Context, branch: str, base: str, title: str, body: str, draft: bool = False) -> str:
        _git(self.dev, "push", "-q", "-u", "origin", branch)
        self.opened[branch] = (title, body)
        if draft:
            self.drafts.add(branch)
        return self.url(branch)

    def _update_pr(self, c: Context, url: str, title: str | None, body_file: str | None) -> None:
        branch = self._branch(url)
        old_title, old_body = self.opened[branch]
        self.opened[branch] = pullrequest.pr_text(title, body_file, old_title, old_body)

    def _branch(self, url: str) -> str:
        return next(branch for branch in self.opened if self.url(branch) == url)

    def number(self, branch: str) -> int:
        """Pull requests are numbered in the order they were opened, from 1."""
        return list(self.opened).index(branch) + 1

    def url(self, branch: str) -> str:
        return f"https://example.invalid/pull/{self.number(branch)}"

    # -- what GitHub does ---------------------------------------------------------------------

    def hub_merge(self, head: str, base: str, method: str) -> bool:
        """Merge origin's `head` into its `base` the way a pull request would, and push. False, with
        nothing pushed, when git says the merge conflicts: the PR would show CONFLICTING."""
        _git(self.hub, "fetch", "-q", "origin")
        _git(self.hub, "checkout", "-q", "-B", base, f"origin/{base}")
        if method == "merge":
            done = _git(self.hub, "merge", "--no-ff", "-qm", f"Merge {head}", f"origin/{head}", check=False)
        elif method == "rebase":
            # GitHub's "rebase and merge": the head's commits replayed onto the base, new hashes, no merge
            # commit. It rewrites them even when a fast-forward was possible, with GitHub as the committer, so
            # the replay is forced and carries that identity; a plain rebase would be a no-op here.
            _git(self.hub, "checkout", "-q", "-B", "rebased", f"origin/{head}")
            done = _git(
                self.hub,
                *("-c", "user.name=GitHub", "-c", "user.email=noreply@github.com"),
                *("rebase", "-q", "--force-rebase", f"origin/{base}"),
                check=False,
            )
            if done.returncode == 0:
                _git(self.hub, "checkout", "-q", base)
                done = _git(self.hub, "merge", "--ff-only", "-q", "rebased", check=False)
        else:
            done = _git(self.hub, "merge", "--squash", f"origin/{head}", check=False)
            if done.returncode == 0:
                _git(self.hub, "commit", "-qm", f"Squash {head}")
        if done.returncode != 0:
            _git(self.hub, "merge", "--abort", check=False)
            _git(self.hub, "reset", "-q", "--hard")
            return False
        _git(self.hub, "push", "-q", "origin", base)
        self.merge_oids[head] = _git(self.hub, "rev-parse", "HEAD").stdout.strip()
        return True

    def hub_commit(self, branch: str, path: str, text: str) -> None:
        """Another pull request merged into `branch` while someone was busy elsewhere."""
        _git(self.hub, "fetch", "-q", "origin")
        _git(self.hub, "checkout", "-q", "-B", branch, f"origin/{branch}")
        _write(self.hub / path, text)
        _git(self.hub, "add", "-A")
        _git(self.hub, "commit", "-qm", f"change {path}")
        _git(self.hub, "push", "-q", "origin", branch)

    # -- what a developer does ----------------------------------------------------------------

    def on(self, branch: str) -> None:
        _git(self.dev, "fetch", "-q", "origin", "--tags")
        _git(self.dev, "checkout", "-q", branch)
        if _git(self.dev, "rev-parse", "--verify", "-q", f"origin/{branch}", check=False).returncode == 0:
            _git(self.dev, "merge", "-q", "--ff-only", f"origin/{branch}")

    def commit(self, branch: str, path: str, text: str) -> None:
        """A merged feature: one commit on `branch`, pushed."""
        self.on(branch)
        _write(self.dev / path, text)
        _git(self.dev, "add", "-A")
        _git(self.dev, "commit", "-qm", f"change {path}")
        _git(self.dev, "push", "-q", "origin", branch)

    def read(self, ref: str, path: str = "pyproject.toml") -> str:
        """A file as of `ref`, after a fetch: what GitHub merged is not in the developer's clone until
        it fetches, and a lab that reads a stale `origin/*` proves nothing."""
        _git(self.dev, "fetch", "-q", "origin", "--tags")
        return _git(self.dev, "show", f"{ref}:{path}").stdout

    def version(self, ref: str) -> str:
        return tomllib.loads(self.read(ref))["project"]["version"]

    def tags(self) -> list[str]:
        return _git(self.dev, "tag", "--list").stdout.split()

    def verify(self, branch: str) -> None:
        """`semver.verify` as CI would run it for this branch; raises ValueError on a violation."""
        self.on(branch)
        semver.verify.body(self.c)

    def clean(self) -> bool:
        merging = _git(self.dev, "rev-parse", "-q", "--verify", "MERGE_HEAD", check=False).returncode == 0
        return not merging and not _git(self.dev, "status", "--porcelain").stdout.strip()

    # -- the flows, driven through the real tasks ---------------------------------------------

    def release(
        self,
        bump: str = "minor",
        release_merge: str = "merge",
        sync_merge: str = "merge",
        allow_squash: bool = False,
        fix: tuple[str, str] | None = None,
    ) -> str:
        """Start, finish, merge, finalize and merge the sync, as one person and GitHub would. `fix` is
        a file and its new content, committed on the release branch after the cut."""
        self.on("develop")
        gitflow.release_start.body(self.c, bump=bump)
        branch = current_branch(self.c)
        if fix:
            _write(self.dev / fix[0], fix[1])
            _git(self.dev, "add", "-A")
            _git(self.dev, "commit", "-qm", "a fix found on the release branch")
        return self.finish_release(branch, release_merge, sync_merge, allow_squash)

    def finish_release(self, branch: str, release_merge: str, sync_merge: str, allow_squash: bool = False) -> str:
        gitflow.release_finish.body(self.c)
        assert self.hub_merge(branch, "main", release_merge), f"{branch} into main conflicts"
        gitflow.release_finalize.body(self.c, allow_squash=allow_squash)
        tag = f"v{branch.removeprefix('release/')}"
        assert self.hub_merge(f"sync/{tag}", "develop", sync_merge), f"sync/{tag} into develop conflicts"
        return tag


@pytest.fixture
def lab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_skill) -> Callable[..., Lab]:
    """`fake_skill`: the lab runs with neither skill, whatever this machine has, unless a test installs one."""

    def make(main_shape: str = "bare", trunk_only: bool = False) -> Lab:
        return Lab(tmp_path, monkeypatch, main_shape, trunk_only)

    return make


# ---------------------------------------------------------------------------
# The first release, and the version on each branch afterwards
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("main_shape", ["bare", "full"])
def test_the_first_release_ships_the_development_base_and_moves_develop_on(lab, main_shape):
    repo = lab(main_shape)
    tag = repo.release()
    assert tag == "v0.1.0"
    assert repo.tags() == ["v0.1.0"]
    assert repo.version("origin/main") == "0.1.0"
    assert repo.version("origin/develop") == "0.2.0.dev0"
    repo.verify("main")
    repo.verify("develop")


@pytest.mark.parametrize("main_shape", ["bare", "full"])
@pytest.mark.parametrize(
    "develop_does",
    [
        pytest.param(("src/other.py", "x = 1\n"), id="touches another file"),
        pytest.param(("src/app.py", "VALUE = 2\n"), id="re-edits a file the release carried"),
        pytest.param(("README.md", README.replace("line 3", "line three")), id="edits the README"),
        pytest.param(None, id="stays idle"),
    ],
)
def test_the_next_release_merges_cleanly_however_develop_moved_after_the_cut(lab, main_shape, develop_does):
    """The cell that decided the strategy: with merge commits for the release and for the sync, release
    two reaches main without a conflict whatever develop did in between."""
    repo = lab(main_shape)
    repo.release()
    if develop_does:
        repo.commit("develop", *develop_does)
    tag = repo.release(bump="minor")
    assert tag == "v0.2.0"
    assert repo.tags() == ["v0.1.0", "v0.2.0"]
    assert repo.version("origin/main") == "0.2.0"
    assert repo.version("origin/develop") == "0.3.0.dev0"
    repo.verify("develop")
    repo.verify("main")


def test_a_release_candidate_cycle_and_a_fix_on_the_release_branch_reach_both_branches(lab):
    repo = lab()
    repo.on("develop")
    gitflow.release_start.body(repo.c, bump="minor")
    assert repo.version("HEAD") == "0.1.0rc1"
    _write(repo.dev / "src" / "app.py", "VALUE = 11\n")
    _git(repo.dev, "commit", "-qam", "fix found in staging")
    repo.finish_release("release/0.1.0", "merge", "merge")
    assert repo.read("origin/main", "src/app.py") == "VALUE = 11\n"
    assert repo.read("origin/develop", "src/app.py") == "VALUE = 11\n"
    assert repo.version("origin/develop") == "0.2.0.dev0"


# ---------------------------------------------------------------------------
# A release or a sync that was squashed: what each does to the next release, and what catches it
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("main_shape", ["bare", "full"])
def test_a_squashed_release_is_refused_at_finalize_before_anything_is_tagged(lab, main_shape):
    repo = lab(main_shape)
    repo.on("develop")
    gitflow.release_start.body(repo.c, bump="minor")
    gitflow.release_finish.body(repo.c)
    assert repo.hub_merge("release/0.1.0", "main", "squash")
    with pytest.raises(ValueError, match="squashed or rebased"):
        gitflow.release_finalize.body(repo.c)
    assert repo.tags() == []


@pytest.mark.parametrize("kind", ["release", "hotfix"])
def test_a_rebase_merged_release_or_hotfix_is_refused_like_a_squash(lab, kind):
    """GitHub's third method rewrites the branch's commits onto the trunk with no merge commit, so the
    branch tip is not an ancestor of the trunk and `finalize` cannot tell it from a squash. It must say so
    before it tags anything, and the way out is the same flag."""
    repo = lab()
    if kind == "release":
        repo.on("develop")
        gitflow.release_start.body(repo.c, bump="minor")
        gitflow.release_finish.body(repo.c)
        branch, finalize = "release/0.1.0", gitflow.release_finalize
    else:
        repo.release()
        branch = _hotfix_branch_pushed(repo)
        finalize = gitflow.hotfix_finalize
    assert repo.hub_merge(branch, "main", "rebase")
    before = repo.tags()
    with pytest.raises(ValueError, match="squashed or rebased"):
        finalize.body(repo.c)
    assert repo.tags() == before


@pytest.mark.parametrize("main_shape", ["bare", "full"])
def test_a_squashed_sync_is_caught_when_the_next_release_starts(lab, main_shape):
    """The sync merged as a squash leaves main's tip outside develop, so release two would conflict on
    the version line at its own pull request. The start refuses and says how to repair it."""
    repo = lab(main_shape)
    repo.release(sync_merge="squash")
    repo.on("develop")
    with pytest.raises(ValueError, match=r"develop does not contain main.*MERGE COMMIT"):
        gitflow.release_start.body(repo.c, bump="minor")
    assert current_branch(repo.c) == "develop"


def test_the_repair_the_refusal_prints_makes_the_next_release_possible(lab):
    """Merge main into develop with a merge commit. After a squashed sync that conflicts on the version
    line and nothing else, which `resolve_version_conflicts` settles with the later version: the whole
    repair, then a release can start."""
    repo = lab()
    repo.release(sync_merge="squash")
    repo.on("develop")
    merge = _git(repo.dev, "merge", "--no-ff", "-m", "Merge main into develop", "origin/main", check=False)
    assert merge.returncode != 0
    assert _git(repo.dev, "diff", "--name-only", "--diff-filter=U").stdout.split() == ["pyproject.toml"]
    path = repo.dev / "pyproject.toml"
    settled = syncback.resolve_version_conflicts(path.read_text(encoding="utf-8"))
    assert settled is not None
    _write(path, settled)
    _git(repo.dev, "add", "pyproject.toml")
    _git(repo.dev, "commit", "-q", "--no-edit")
    assert repo.version("HEAD") == "0.2.0.dev0"
    semver.verify.body(repo.c)
    _git(repo.dev, "push", "-q", "origin", "develop")
    gitflow.release_start.body(repo.c, bump="minor")
    assert current_branch(repo.c) == "release/0.2.0"


@pytest.mark.parametrize("main_shape", ["bare", "full"])
def test_allow_squash_settles_the_sync_when_only_the_version_differs_and_the_next_release_is_clean(lab, main_shape):
    """The accepted-risk path, run for real. A squashed release leaves no ancestry, but the sync merges
    its commit into develop with a merge commit, which is what brings the trunk inside develop again:
    the version line conflicts, the later version wins, and the release after it merges cleanly."""
    repo = lab(main_shape)
    repo.on("develop")
    gitflow.release_start.body(repo.c, bump="minor")
    gitflow.release_finish.body(repo.c)
    assert repo.hub_merge("release/0.1.0", "main", "squash")
    gitflow.release_finalize.body(repo.c, allow_squash=True)
    assert repo.hub_merge("sync/v0.1.0", "develop", "merge")
    assert repo.version("origin/develop") == "0.2.0.dev0"
    repo.verify("develop")
    assert repo.release() == "v0.2.0"
    assert repo.version("origin/main") == "0.2.0"
    assert repo.version("origin/develop") == "0.3.0.dev0"


@pytest.mark.parametrize("main_shape", ["bare", "full"])
def test_allow_squash_stops_clean_when_develop_re_edited_a_line_the_squash_carried(lab, main_shape):
    """The other half of what the squash costs: develop changed a line after the cut that the squashed
    commit also carries, with no shared ancestry to say which is newer. The sync stops, puts the
    checkout back and prints the recovery rather than guessing."""
    repo = lab(main_shape)
    repo.commit("develop", "README.md", README.replace("line 3", "line 3, first edit"))
    gitflow.release_start.body(repo.c, bump="minor")
    gitflow.release_finish.body(repo.c)
    assert repo.hub_merge("release/0.1.0", "main", "squash")
    repo.commit("develop", "README.md", README.replace("line 3", "line 3, second edit"))
    _git(repo.dev, "checkout", "-q", "release/0.1.0")
    with pytest.raises(ValueError, match=r"conflicts in more than a version line: README\.md"):
        gitflow.release_finalize.body(repo.c, allow_squash=True)
    assert repo.clean()
    assert repo.tags() == ["v0.1.0"]


# ---------------------------------------------------------------------------
# A conflict the sync cannot settle puts everything back
# ---------------------------------------------------------------------------


def test_a_sync_that_conflicts_beyond_the_version_stops_clean_and_says_how_to_finish_by_hand(lab):
    repo = lab()
    repo.on("develop")
    gitflow.release_start.body(repo.c, bump="minor")
    _write(repo.dev / "README.md", README.replace("line 3", "line 3, fixed on the release"))
    _git(repo.dev, "commit", "-qam", "a fix on the release branch")
    gitflow.release_finish.body(repo.c)
    assert repo.hub_merge("release/0.1.0", "main", "merge")
    repo.commit("develop", "README.md", README.replace("line 3", "line 3, changed on develop"))
    _git(repo.dev, "checkout", "-q", "release/0.1.0")
    with pytest.raises(ValueError, match=r"conflicts in more than a version line: README\.md.*only the way back"):
        gitflow.release_finalize.body(repo.c)
    assert repo.clean()
    assert current_branch(repo.c) == "main"  # where the sync step started, after the tag was pushed
    assert _git(repo.dev, "branch", "--list", "sync/v0.1.0").stdout.strip() == ""
    assert _git(repo.dev, "branch", "--list", "release/0.1.0").stdout.strip() != ""  # kept for the recovery
    assert repo.tags() == ["v0.1.0"]  # the release itself is done; only the way back to develop is open


def test_a_conflict_that_is_only_the_version_is_settled_by_the_later_version(lab):
    """develop was raised to 1.0.0.dev0 while the release for 0.1.0 was in flight: the sync conflicts on
    the version line alone, and the later version is kept."""
    repo = lab()
    repo.on("develop")
    gitflow.release_start.body(repo.c, bump="minor")
    gitflow.release_finish.body(repo.c)
    assert repo.hub_merge("release/0.1.0", "main", "merge")
    repo.on("develop")
    set_version(repo.c, "1.0.0.dev0")
    _git(repo.dev, "push", "-q", "origin", "develop")
    _git(repo.dev, "checkout", "-q", "release/0.1.0")
    gitflow.release_finalize.body(repo.c)
    assert repo.hub_merge("sync/v0.1.0", "develop", "merge")
    assert repo.version("origin/develop") == "1.0.0.dev0"
    assert repo.version("origin/main") == "0.1.0"
    repo.verify("develop")


# ---------------------------------------------------------------------------
# Hotfixes
# ---------------------------------------------------------------------------


def _hotfix_branch_pushed(repo: Lab, bump: str = "patch", value: int = 99) -> str:
    """A hotfix started, committed and finished (its PR opened, so the branch is on origin) but not merged."""
    repo.on("main")
    gitflow.hotfix_start.body(repo.c, bump=bump)
    branch = current_branch(repo.c)
    _write(repo.dev / "src" / "app.py", f"VALUE = {value}\n")
    _git(repo.dev, "commit", "-qam", "the hotfix")
    gitflow.hotfix_finish.body(repo.c)
    return branch


def _hotfix(repo: Lab, bump: str = "patch", value: int = 99) -> str:
    branch = _hotfix_branch_pushed(repo, bump, value)
    assert repo.hub_merge(branch, "main", "merge")
    gitflow.hotfix_finalize.body(repo.c)
    return f"v{branch.removeprefix('hotfix/')}"


def test_a_hotfix_reaches_develop_without_moving_its_development_version(lab):
    repo = lab()
    repo.release()
    tag = _hotfix(repo)
    assert tag == "v0.1.1"
    assert repo.hub_merge(f"sync/{tag}", "develop", "merge")
    assert repo.version("origin/main") == "0.1.1"
    assert repo.version("origin/develop") == "0.2.0.dev0"  # a patch does not take the development line back
    assert repo.read("origin/develop", "src/app.py") == "VALUE = 99\n"
    repo.verify("develop")
    repo.verify("main")


def test_the_release_after_a_hotfix_carries_it_and_merges_cleanly(lab):
    repo = lab()
    repo.release()
    tag = _hotfix(repo)
    repo.hub_merge(f"sync/{tag}", "develop", "merge")
    repo.commit("develop", "src/other.py", "x = 2\n")
    assert repo.release() == "v0.2.0"
    assert repo.read("origin/main", "src/app.py") == "VALUE = 99\n"
    assert repo.version("origin/develop") == "0.3.0.dev0"


def test_a_release_cannot_start_until_a_hotfix_has_reached_develop(lab):
    repo = lab()
    repo.release()
    _hotfix(repo)  # its sync pull request is open and not merged
    repo.on("develop")
    with pytest.raises(ValueError, match="develop does not contain main"):
        gitflow.release_start.body(repo.c, bump="minor")


def test_a_hotfix_during_an_open_release_goes_into_the_release_and_keeps_its_candidate_version(lab):
    repo = lab()
    repo.release()
    repo.commit("develop", "src/other.py", "x = 3\n")
    repo.on("develop")
    gitflow.release_start.body(repo.c, bump="minor")
    assert repo.version("HEAD") == "0.2.0rc1"
    _git(repo.dev, "push", "-q", "-u", "origin", "release/0.2.0")  # a release in flight is on origin
    tag = _hotfix(repo)
    assert repo.hub_merge(f"sync/{tag}", "release/0.2.0", "merge")
    assert repo.version("origin/release/0.2.0") == "0.2.0rc1"  # not 0.1.1
    repo.verify("release/0.2.0")
    assert repo.finish_release("release/0.2.0", "merge", "merge") == "v0.2.0"
    assert repo.read("origin/main", "src/app.py") == "VALUE = 99\n"
    assert repo.read("origin/develop", "src/app.py") == "VALUE = 99\n"
    assert repo.version("origin/develop") == "0.3.0.dev0"


def test_two_hotfixes_in_a_row_each_reach_develop_and_neither_moves_its_line(lab):
    repo = lab()
    repo.release()
    first = _hotfix(repo)
    assert repo.hub_merge(f"sync/{first}", "develop", "merge")
    second = _hotfix(repo, value=100)
    assert (first, second) == ("v0.1.1", "v0.1.2")  # the second counts from the first's tag, on main
    assert repo.hub_merge(f"sync/{second}", "develop", "merge")
    assert repo.version("origin/main") == "0.1.2"
    assert repo.version("origin/develop") == "0.2.0.dev0"
    assert repo.tags() == ["v0.1.0", "v0.1.1", "v0.1.2"]
    repo.verify("develop")
    repo.verify("main")


def test_a_hotfix_does_not_lower_a_development_base_that_was_raised_to_a_major(lab):
    """develop was raised to 1.0.0.dev0 on purpose; a 0.1.1 hotfix reaching it must leave that alone."""
    repo = lab()
    repo.release()
    repo.on("develop")
    set_version(repo.c, "1.0.0.dev0")
    _git(repo.dev, "push", "-q", "origin", "develop")
    tag = _hotfix(repo)
    assert repo.hub_merge(f"sync/{tag}", "develop", "merge")
    assert repo.version("origin/develop") == "1.0.0.dev0"
    repo.verify("develop")
    with pytest.raises(ValueError, match=r"--bump=major ships 1\.0\.0"):  # the refusal names the part that fits
        gitflow.release_start.body(repo.c, bump="minor")
    _git(repo.dev, "checkout", "-q", "develop")
    assert repo.release(bump="major") == "v1.0.0"  # the release is the base the owner chose


def test_a_major_release_moves_develop_to_the_next_minor_of_the_new_major(lab):
    repo = lab()
    repo.release()
    assert repo.release(bump="major") == "v1.0.0"
    assert repo.version("origin/main") == "1.0.0"
    assert repo.version("origin/develop") == "1.1.0.dev0"
    repo.verify("develop")


def test_release_candidates_are_tagged_on_the_branch_and_the_final_follows_them(lab):
    repo = lab()
    repo.on("develop")
    gitflow.release_start.body(repo.c, bump="minor")
    assert repo.version("HEAD") == "0.1.0rc1"
    gitflow.release_candidate.body(repo.c)
    gitflow.release_candidate.body(repo.c)
    assert repo.version("HEAD") == "0.1.0rc3"
    assert repo.tags() == ["v0.1.0rc2", "v0.1.0rc3"]  # rc1 is the start's own and is tagged by hand
    assert "v0.1.0rc3" in _git(repo.dev, "ls-remote", "--tags", "origin").stdout
    repo.verify("release/0.1.0")
    repo.finish_release("release/0.1.0", "merge", "merge")
    assert repo.version("origin/main") == "0.1.0"
    assert repo.tags() == ["v0.1.0", "v0.1.0rc2", "v0.1.0rc3"]
    repo.verify("develop")  # the rc tags are not final releases and do not count as one


# ---------------------------------------------------------------------------
# The sync pull request's description, and what finalize prints last
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["release", "hotfix"])
def test_the_sync_carries_pr_scribes_description_and_the_last_steps_name_both_skills(lab, fake_skill, capsys, kind):
    repo = lab()
    if kind == "hotfix":
        repo.release()
    scribe = fake_skill(PR_SCRIBE)
    fake_skill(RELEASE_HERALD)
    tag = "v0.1.0" if kind == "release" else "v0.1.1"
    if kind == "release":
        branch = _finished_release(repo)
        gitflow.release_finalize.body(repo.c)
    else:
        branch = f"hotfix/{_hotfix(repo).removeprefix('v')}"
    describe, check = scribe.calls
    assert describe[:-1] == [
        *("describe", "--kind", "back-merge", "--base", "origin/develop", "--head", f"sync/{tag}"),
        *("--title", f"Merge {tag} into develop", "--out"),
    ]
    assert check == ["check", describe[-1]]
    title, body = repo.opened[f"sync/{tag}"]
    assert title == f"Merge {tag} into develop"
    assert body.startswith("<!-- prs:v1 -->")
    assert "\u2192 described" in body  # the file is read as UTF-8 on every OS
    *_, merge, publish = capsys.readouterr().out.splitlines()
    assert merge.endswith(f"pr_scribe.py merge {repo.number(f'sync/{tag}')} --wait 600")
    # The notes are the ones proposed on the pull request that shipped, not on the sync.
    assert publish.endswith(f"herald.py publish --tag {tag} --notes-from-pr {repo.number(branch)}")


@pytest.mark.parametrize("fails", ["describe", "check"])
def test_a_description_that_cannot_be_written_does_not_stop_the_sync_and_the_repair_is_printed(
    lab, fake_skill, capsys, fails
):
    """The tag is public by then, so the pull request opens with the one-line body, and the printed
    commands are ones that work: the first writes the file, the second puts it on the pull request."""
    repo = lab()
    scribe = fake_skill(PR_SCRIBE)
    scribe.exits(**{fails: 1})
    _finished_release(repo)
    gitflow.release_finalize.body(repo.c)
    title, body = repo.opened["sync/v0.1.0"]
    assert (title, body.split(". ")[0]) == ("Merge v0.1.0 into develop", "Merging v0.1.0 (main) into develop")
    out = capsys.readouterr().out
    write = next(line for line in out.splitlines() if "Write it: " in line).split("Write it: ")[1]
    put = next(line for line in out.splitlines() if "put it on the pull request: " in line).split("request: ")[1]
    assert shlex.split(put)[2:4] == ["update", str(repo.number("sync/v0.1.0"))]
    scribe.exits()
    before = len(scribe.calls)
    for line in (write, put):
        subprocess.run([sys.executable, *shlex.split(line)[1:]], cwd=repo.dev, check=True, capture_output=True)
    described, updated = scribe.calls[before:]
    written = Path(described[-1])
    assert updated[-1] == described[-1]
    assert written.read_text(encoding="utf-8").startswith("<!-- prs:v1 -->")
    written.unlink()
    assert repo.hub_merge("sync/v0.1.0", "develop", "merge")
    repo.verify("develop")


# ---------------------------------------------------------------------------
# Unhappy paths: a step fails halfway, a command runs twice, the tree is dirty, the branch is wrong
# ---------------------------------------------------------------------------


def _finished_release(repo: Lab) -> str:
    repo.on("develop")
    gitflow.release_start.body(repo.c, bump="minor")
    branch = current_branch(repo.c)
    gitflow.release_finish.body(repo.c)
    assert repo.hub_merge(branch, "main", "merge")
    return branch


def test_a_finalize_that_fails_after_the_tag_is_pushed_can_be_run_again(lab, monkeypatch):
    """The sync pull request is the step most likely to fail (network, `gh` auth), and it comes after the
    tag is public. Re-running must finish the job rather than refuse because the tag now exists."""
    repo = lab()
    branch = _finished_release(repo)
    real_open_pr = pullrequest.open_pr

    def fails(c, head, base, title, body):
        raise RuntimeError("gh: network is down")

    monkeypatch.setattr(pullrequest, "open_pr", fails)
    with pytest.raises(RuntimeError, match="network is down"):
        gitflow.release_finalize.body(repo.c)
    assert repo.tags() == ["v0.1.0"]  # public, and the sync is what is missing
    monkeypatch.setattr(pullrequest, "open_pr", real_open_pr)

    gitflow.release_finalize.body(repo.c)  # the retry
    assert repo.tags() == ["v0.1.0"]
    assert repo.hub_merge("sync/v0.1.0", "develop", "merge")
    repo.verify("develop")
    assert branch not in _git(repo.dev, "branch", "--list").stdout


def test_a_finalize_whose_sync_branch_reached_origin_but_not_its_pull_request_resumes(lab, monkeypatch):
    """The push succeeded and `gh pr create` did not: the branch exists on origin with the merge in it, so the
    retry must use it as it is and open the pull request, not cut a second copy that cannot be pushed."""
    repo = lab()
    _finished_release(repo)
    real_open_pr = pullrequest.open_pr

    def pushes_then_fails(c, head, base, title, body):
        _git(repo.dev, "push", "-q", "-u", "origin", head)
        raise RuntimeError("gh: rate limited")

    monkeypatch.setattr(pullrequest, "open_pr", pushes_then_fails)
    with pytest.raises(RuntimeError, match="rate limited"):
        gitflow.release_finalize.body(repo.c)
    assert _git(repo.dev, "ls-remote", "--heads", "origin", "sync/v0.1.0").stdout.strip()
    pushed = _git(repo.dev, "rev-parse", "origin/sync/v0.1.0").stdout.strip()
    monkeypatch.setattr(pullrequest, "open_pr", real_open_pr)

    gitflow.release_finalize.body(repo.c)
    assert (
        _git(repo.dev, "rev-parse", "origin/sync/v0.1.0").stdout.strip() == pushed
    )  # the same branch, not a rebuilt one
    assert repo.hub_merge("sync/v0.1.0", "develop", "merge")
    repo.verify("develop")


def test_a_finalize_run_a_second_time_after_it_finished_says_what_is_left(lab):
    repo = lab()
    repo.release()
    with pytest.raises(ValueError, match="not on a release/"):
        gitflow.release_finalize.body(repo.c)
    assert repo.tags() == ["v0.1.0"]


def test_a_dirty_tree_stops_a_release_start_before_anything_is_branched(lab):
    repo = lab()
    repo.on("develop")
    _write(repo.dev / "src" / "app.py", "VALUE = 'uncommitted'\n")
    with pytest.raises(ValueError, match="working tree is not clean"):
        gitflow.release_start.body(repo.c, bump="minor")
    assert current_branch(repo.c) == "develop"
    assert "release/0.1.0" not in _git(repo.dev, "branch", "--list").stdout


@pytest.mark.parametrize("task", ["release_candidate", "release_finish", "release_finalize"])
def test_a_release_command_on_the_wrong_branch_changes_nothing(lab, task):
    repo = lab()
    repo.on("develop")
    before = _git(repo.dev, "rev-parse", "HEAD").stdout
    with pytest.raises(ValueError, match="not on a"):
        getattr(gitflow, task).body(repo.c)
    assert _git(repo.dev, "rev-parse", "HEAD").stdout == before
    assert repo.tags() == []


def test_a_release_whose_pull_request_was_closed_unmerged_is_not_finalized(lab, monkeypatch):
    repo = lab()
    repo.on("develop")
    gitflow.release_start.body(repo.c, bump="minor")
    gitflow.release_finish.body(repo.c)

    def closed(c, branch, base):
        raise ValueError(f"the pull request for {branch} is not merged yet (CLOSED)")

    monkeypatch.setattr(pullrequest, "require_merged", closed)
    with pytest.raises(ValueError, match="not merged yet"):
        gitflow.release_finalize.body(repo.c)
    assert repo.tags() == []


def test_a_release_finish_run_twice_does_not_open_a_second_branch_of_confusion(lab):
    """finish pushes the branch and opens the PR; a second run (a retry after a slow network) must not
    fail in a way that loses the first."""
    repo = lab()
    repo.on("develop")
    gitflow.release_start.body(repo.c, bump="minor")
    gitflow.release_finish.body(repo.c)
    gitflow.release_finish.body(repo.c)  # idempotent in the lab: the push is a no-op
    assert repo.hub_merge("release/0.1.0", "main", "merge")
    gitflow.release_finalize.body(repo.c)
    assert repo.tags() == ["v0.1.0"]


# ---------------------------------------------------------------------------
# Someone is careless
# ---------------------------------------------------------------------------


def test_a_careless_merge_of_main_is_caught_by_verify_and_repaired_by_set_next(lab):
    """The case the development version exists for: main merged into develop by hand takes the
    released number onto it, and the next release would collide with the tag."""
    repo = lab()
    repo.on("develop")
    gitflow.release_start.body(repo.c, bump="minor")
    gitflow.release_finish.body(repo.c)
    assert repo.hub_merge("release/0.1.0", "main", "merge")
    gitflow.release_finalize.body(repo.c)  # tags v0.1.0; its sync pull request is never merged
    repo.on("develop")
    _git(repo.dev, "merge", "--no-ff", "-q", "-m", "Merge main into develop", "origin/main")
    assert repo.version("HEAD") == "0.1.0"
    with pytest.raises(ValueError, match=r"not a development version.*\n.*not above the latest release v0\.1\.0"):
        semver.verify.body(repo.c)
    semver.set_next.body(repo.c)
    assert repo.version("HEAD") == "0.2.0.dev0"
    semver.verify.body(repo.c)
    _git(repo.dev, "push", "-q", "origin", "develop")
    gitflow.release_start.body(repo.c, bump="minor")
    assert current_branch(repo.c) == "release/0.2.0"


# ---------------------------------------------------------------------------
# From a second worktree, while the first checkout has develop, or main
# ---------------------------------------------------------------------------


def _in_a_worktree(repo: Lab, monkeypatch: pytest.MonkeyPatch, held: str) -> Path:
    """The first checkout on `held`, up to date, and the test standing in a second worktree of it."""
    repo.on(held)
    tree = repo.dev.parent / "second tree"
    _git(repo.dev, "worktree", "add", "-q", "-b", "topic", str(tree), "develop")
    monkeypatch.chdir(tree)
    return tree


@pytest.mark.parametrize("held", ["develop", "main"])
def test_a_release_starts_and_finishes_in_a_worktree_and_leaves_the_first_checkout_alone(lab, monkeypatch, held):
    repo = lab()
    tree = _in_a_worktree(repo, monkeypatch, held)
    before = _git(repo.dev, "rev-parse", "HEAD").stdout
    gitflow.release_start.body(repo.c, bump="minor")
    assert current_branch(repo.c) == "release/0.1.0"
    assert repo.finish_release("release/0.1.0", "merge", "merge") == "v0.1.0"
    assert repo.version("v0.1.0") == "0.1.0"
    assert repo.version("origin/develop") == "0.2.0.dev0"
    tagged = _git(repo.dev, "rev-parse", "v0.1.0").stdout
    assert tagged == _git(repo.dev, "rev-parse", "origin/main").stdout  # where the trunk is, not where the tree was
    assert _git(repo.dev, "branch", "--show-current").stdout.strip() == held
    assert _git(repo.dev, "rev-parse", "HEAD").stdout == before
    assert repo.clean()
    assert not _git(tree, "status", "--porcelain").stdout


def test_a_hotfix_ships_from_a_worktree_while_the_first_checkout_has_main(lab, monkeypatch):
    repo = lab()
    repo.release()
    tree = _in_a_worktree(repo, monkeypatch, "main")
    gitflow.hotfix_start.body(repo.c, bump="patch")
    _write(tree / "src" / "app.py", "VALUE = 99\n")
    _git(tree, "commit", "-qam", "the hotfix")
    gitflow.hotfix_finish.body(repo.c)
    assert repo.hub_merge("hotfix/0.1.1", "main", "merge")
    gitflow.hotfix_finalize.body(repo.c)
    assert repo.hub_merge("sync/v0.1.1", "develop", "merge")
    assert repo.read("v0.1.1", "src/app.py") == "VALUE = 99\n"
    assert repo.version("origin/develop") == "0.2.0.dev0"


def _state(tree: Path) -> tuple[str, str]:
    return _git(tree, "branch", "--show-current").stdout, _git(tree, "rev-parse", "HEAD").stdout


@pytest.mark.parametrize("kind", ["release", "hotfix"])
def test_a_start_in_a_worktree_cuts_from_origin_when_the_first_checkouts_base_is_stale(lab, monkeypatch, kind):
    """Pull requests merged on the host leave the first checkout behind, and it is not this session's to pull."""
    repo = lab()
    repo.release()
    start, base = {"release": (gitflow.release_start, "develop"), "hotfix": (gitflow.hotfix_start, "main")}[kind]
    tree = _in_a_worktree(repo, monkeypatch, base)
    before = _state(repo.dev)
    repo.hub_commit(base, "src/other.py", "x = 1\n")
    start.body(repo.c, bump="minor" if kind == "release" else "patch")
    assert current_branch(repo.c).startswith(f"{kind}/")
    assert (tree / "src" / "other.py").read_text(encoding="utf-8") == "x = 1\n"
    assert _state(repo.dev) == before


def test_the_impact_floor_is_read_from_origin_when_the_first_checkouts_develop_is_stale(lab, monkeypatch):
    repo = lab()
    repo.release()
    _in_a_worktree(repo, monkeypatch, "develop")
    _git(repo.hub, "fetch", "-q", "origin")
    _git(repo.hub, "checkout", "-q", "-B", "develop", "origin/develop")
    _git(repo.hub, "commit", "-q", "--allow-empty", "-m", "change the surface\n\nImpact: major")
    _git(repo.hub, "push", "-q", "origin", "develop")
    assert "Impact: major" in _refused(gitflow.release_start, repo.c, bump="patch")


@pytest.mark.parametrize("detached", [False, True])
def test_a_refused_start_puts_a_worktree_back(lab, monkeypatch, detached):
    repo = lab()
    tree = _in_a_worktree(repo, monkeypatch, "develop")
    if detached:
        _git(tree, "checkout", "-q", "--detach")
    before = _state(tree)
    repo.hub_commit("main", "src/other.py", "x = 1\n")  # shipped, and never carried back into develop
    assert "does not contain main" in _refused(gitflow.release_start, repo.c, bump="minor")
    assert _state(tree) == before


def test_a_start_is_refused_when_the_held_base_and_origin_have_diverged(lab, monkeypatch):
    repo = lab()
    tree = _in_a_worktree(repo, monkeypatch, "develop")
    before = _state(tree)
    repo.hub_commit("develop", "src/other.py", "x = 1\n")
    _write(repo.dev / "src" / "local.py", "y = 1\n")
    _git(repo.dev, "add", "-A")
    _git(repo.dev, "commit", "-qm", "never pushed")
    refusal = _refused(gitflow.release_start, repo.c, bump="minor")
    assert _state(tree) == before
    (pull,) = _printed(refusal)
    _follow(repo, [pull])
    _git(repo.dev, "push", "-q", "origin", "develop")
    gitflow.release_start.body(repo.c, bump="minor")
    assert (tree / "src" / "other.py").read_text(encoding="utf-8") == "x = 1\n"
    assert (tree / "src" / "local.py").read_text(encoding="utf-8") == "y = 1\n"


# ---------------------------------------------------------------------------
# A repository that goes on by patches: `[branches] next = "patch"`
# ---------------------------------------------------------------------------


@pytest.fixture
def patch_line(lab) -> Lab:
    """develop on 0.0.2.dev0, nothing released yet, and the setting that keeps it on 0.0.x."""
    repo = lab()
    repo.commit("develop", "repo-tasks.toml", '[branches]\nnext = "patch"\n')
    _write(repo.dev / "pyproject.toml", repo._pyproject("0.0.2.dev0"))
    _git(repo.dev, "commit", "-qam", "develop on 0.0.2.dev0")
    _git(repo.dev, "push", "-q", "origin", "develop")
    return repo


def test_patch_releases_follow_each_other_and_a_minor_still_ships_when_asked(patch_line):
    repo = patch_line
    for tag, then in (("v0.0.2", "0.0.3.dev0"), ("v0.0.3", "0.0.4.dev0")):
        repo.commit("develop", "src/app.py", f"VALUE = '{tag}'\n")
        assert repo.release(bump="patch") == tag
        assert repo.version("origin/develop") == then
        repo.verify("develop")
        repo.verify("main")
    assert repo.release(bump="minor") == "v0.1.0"
    assert repo.version("origin/develop") == "0.1.1.dev0"


def test_a_hotfix_takes_the_next_patch_and_moves_develop_past_it(patch_line):
    repo = patch_line
    repo.release(bump="patch")
    tag = _hotfix(repo)
    assert tag == "v0.0.3"
    assert repo.hub_merge(f"sync/{tag}", "develop", "merge")
    assert repo.version("origin/develop") == "0.0.4.dev0"
    assert repo.release(bump="patch") == "v0.0.4"


@pytest.mark.parametrize("first", ["release", "hotfix"])
def test_a_release_and_a_hotfix_cannot_be_open_with_one_number(patch_line, first):
    """Both would be v0.0.3. The second to finish would find the tag published and take it for its own."""
    repo = patch_line
    repo.release(bump="patch")
    starts = {"release": (gitflow.release_start, "develop"), "hotfix": (gitflow.hotfix_start, "main")}
    task, base = starts.pop(first)
    repo.on(base)
    task.body(repo.c, bump="patch")
    ((task, base),) = starts.values()
    repo.on(base)
    assert f"{first}/0.0.3 is open" in _refused(task, repo.c, bump="patch")


def test_a_part_it_does_not_know_stops_a_finalize_before_the_tag(lab):
    repo = lab()
    repo.commit("develop", "repo-tasks.toml", '[branches]\nnext = "pach"\n')
    _finished_release(repo)
    assert "next must be" in _refused(gitflow.release_finalize, repo.c)
    assert repo.tags() == []


# ---------------------------------------------------------------------------
# The guards at release start, against a real tag history
# ---------------------------------------------------------------------------


def test_a_patch_release_is_refused_when_develop_already_promises_a_minor(lab):
    repo = lab()
    repo.release()
    repo.on("develop")
    with pytest.raises(ValueError, match=r"below develop's development base 0\.2\.0\.dev0"):
        gitflow.release_start.body(repo.c, bump="patch")
    assert current_branch(repo.c) == "develop"


def test_a_release_is_refused_below_the_impact_the_merged_commits_recorded(lab):
    repo = lab()
    repo.release()
    repo.on("develop")
    _write(repo.dev / "src" / "app.py", "VALUE = 5\n")
    _git(repo.dev, "commit", "-qam", "change the surface\n\nImpact: major")
    _git(repo.dev, "push", "-q", "origin", "develop")
    with pytest.raises(ValueError, match=r"Impact: major.*at least a minor"):  # 0.x: major means minor
        gitflow.release_start.body(repo.c, bump="patch")
    gitflow.release_start.body(repo.c, bump="minor")
    assert current_branch(repo.c) == "release/0.2.0"


# ---------------------------------------------------------------------------
# Trunk-based, with a protected trunk: cut --pr, then finalize
# ---------------------------------------------------------------------------


def _remote_tags(repo: Lab) -> list[str]:
    return [line.split("refs/tags/")[1] for line in _git(repo.dev, "ls-remote", "--tags", "origin").stdout.splitlines()]


def test_a_protected_trunk_is_released_by_a_pull_request_and_tagged_where_it_landed(lab):
    repo = lab(trunk_only=True)
    repo.on("main")
    trunkflow.cut.body(repo.c, pr=True)
    assert current_branch(repo.c) == "release/0.2.0"
    assert repo.version("HEAD") == "0.2.0"
    assert repo.tags() == ["v0.1.0"]  # the bump rides a branch and nothing is tagged yet
    assert repo.hub_merge("release/0.2.0", "main", "squash")  # a trunk has nothing to reconverge with
    trunkflow.finalize.body(repo.c)
    assert repo.tags() == ["v0.1.0", "v0.2.0"]
    assert sorted(_remote_tags(repo)) == ["v0.1.0", "v0.2.0"]
    assert _git(repo.dev, "rev-parse", "v0.2.0^{commit}").stdout == _git(repo.dev, "rev-parse", "origin/main").stdout
    assert _git(repo.dev, "branch", "--list", "release/0.2.0").stdout.strip() == ""
    assert repo.version("v0.2.0") == "0.2.0"
    repo.verify("main")


def test_a_release_is_tagged_at_its_own_commit_when_the_trunk_moved_on_before_finalize(lab):
    """Another pull request merges between the release's and the finalize: the tag must still name the
    commit that was reviewed, and not the later one that holds work nobody released."""
    repo = lab(trunk_only=True)
    repo.on("main")
    trunkflow.cut.body(repo.c, pr=True)
    assert repo.hub_merge("release/0.2.0", "main", "squash")
    repo.hub_commit("main", "src/other.py", "unreleased = True\n")
    trunkflow.finalize.body(repo.c)
    tagged = _git(repo.dev, "rev-parse", "v0.2.0^{commit}").stdout.strip()
    assert tagged == repo.merge_oids["release/0.2.0"]
    assert tagged != _git(repo.dev, "rev-parse", "origin/main").stdout.strip()
    assert _git(repo.dev, "show", f"{tagged}:src/other.py", check=False).returncode != 0


def test_a_trunk_repository_has_no_development_version_and_its_topic_branches_verify(lab):
    repo = lab(trunk_only=True)
    repo.on("main")
    _git(repo.dev, "checkout", "-qb", "feature/x")
    semver.verify.body(repo.c)  # holds the released 0.1.0, as every topic branch of a trunk does


def test_the_next_trunk_release_follows_the_first(lab):
    repo = lab(trunk_only=True)
    for expected in ("v0.2.0", "v0.3.0"):
        repo.on("main")
        trunkflow.cut.body(repo.c, pr=True)
        assert repo.hub_merge(current_branch(repo.c), "main", "squash")
        trunkflow.finalize.body(repo.c)
        assert repo.tags()[-1] == expected


# ---------------------------------------------------------------------------
# Support lines: patching an old release while the mainline moves on
# ---------------------------------------------------------------------------


def _support_patch(repo: Lab, support: str, tasks) -> str:
    """Cut support/<support> from v0.1.0, patch it once and tag it; `tasks` is the module that owns the
    support tasks in this kind of repository (gitflow, or trunkflow for a trunk)."""
    repo.on("main")
    tasks.support_start.body(repo.c, version=support, base="v0.1.0")
    _git(repo.dev, "push", "-q", "-u", "origin", f"support/{support}")  # a support line is protected like main
    tasks.support_hotfix_start.body(repo.c, support=support, bump="patch")
    branch = current_branch(repo.c)
    _write(repo.dev / "src" / "app.py", "VALUE = 101\n")
    _git(repo.dev, "commit", "-qam", "the patch for the old line")
    tasks.support_hotfix_finish.body(repo.c, support=support)
    assert repo.hub_merge(branch, f"support/{support}", "merge")
    tasks.support_hotfix_finalize.body(repo.c, support=support)
    return f"v{branch.rsplit('/', maxsplit=1)[1]}"


def test_a_support_patch_is_tagged_on_its_line_and_touches_neither_main_nor_develop(lab):
    repo = lab()
    repo.release()  # v0.1.0, develop now on 0.2.0.dev0
    tag = _support_patch(repo, "0.1.x", gitflow)
    assert tag == "v0.1.1"
    assert repo.tags() == ["v0.1.0", "v0.1.1"]
    assert repo.version("origin/support/0.1.x") == "0.1.1"
    assert repo.version("origin/main") == "0.1.0"
    assert repo.version("origin/develop") == "0.2.0.dev0"
    assert repo.read("origin/main", "src/app.py") == "VALUE = 1\n"  # the patch never reconverges
    repo.verify("support/0.1.x")
    repo.verify("develop")


def test_a_release_after_a_support_patch_still_counts_from_the_mainline(lab):
    """The support tag is the highest on the machine for a while; the next release must not take it as
    the mainline's last one and refuse or mislabel itself."""
    repo = lab()
    repo.release()
    _support_patch(repo, "0.1.x", gitflow)
    assert repo.release() == "v0.2.0"
    assert repo.version("origin/develop") == "0.3.0.dev0"
    repo.verify("main")


def test_a_trunk_repository_patches_an_old_release_through_its_own_namespace(lab):
    repo = lab(trunk_only=True)
    repo.on("main")
    trunkflow.cut.body(repo.c, pr=True)
    assert repo.hub_merge("release/0.2.0", "main", "squash")
    trunkflow.finalize.body(repo.c)
    assert _support_patch(repo, "0.1.x", trunkflow) == "v0.1.1"
    assert repo.version("origin/main") == "0.2.0"
    repo.verify("support/0.1.x")
    repo.verify("main")


def test_a_support_line_cannot_start_from_something_the_trunk_does_not_contain(lab):
    repo = lab()
    repo.on("develop")
    _git(repo.dev, "checkout", "-qb", "feature/unreleased")
    _write(repo.dev / "src" / "new.py", "x = 1\n")
    _git(repo.dev, "add", "-A")
    _git(repo.dev, "commit", "-qm", "never released")
    with pytest.raises(ValueError, match="not on main"):
        gitflow.support_start.body(repo.c, version="0.0.x", base="feature/unreleased")


# ---------------------------------------------------------------------------
# The release pull request: described by pr-scribe, open during the candidate cycle, kept current
# ---------------------------------------------------------------------------


@pytest.fixture
def started(lab) -> Lab:
    """On release/0.1.0, at rc1, with nothing pushed."""
    repo = lab()
    repo.on("develop")
    gitflow.release_start.body(repo.c, bump="minor")
    return repo


@pytest.fixture
def scribed(tmp_path: Path) -> Path:
    """A description as pr-scribe leaves it, outside the clone."""
    path = tmp_path / "release.md"
    _write(path, "<!-- prs:v1 -->\n<!-- prs:title Release 0.1.0: the first one -->\n\nWhat ships.\n")
    return path


def _on_origin(repo: Lab, ref: str) -> bool:
    return bool(_git(repo.dev, "ls-remote", "origin", ref).stdout.strip())


def test_finish_seals_a_pr_scribe_description_after_the_last_commit_and_opens_with_it(started, scribed, fake_skill):
    scribe = fake_skill(PR_SCRIBE)
    gitflow.release_finish.body(started.c, body_file=str(scribed))
    assert scribe.calls == [["seal", scribed.as_posix()], ["check", scribed.as_posix()]]
    title, body = started.opened["release/0.1.0"]
    assert title == "Release 0.1.0: the first one"
    assert body.endswith("What ships.\nsealed\n")
    assert not started.drafts


def test_a_description_that_fails_its_check_stops_finish_before_the_push_and_the_re_run_goes_on(
    started, scribed, fake_skill
):
    scribe = fake_skill(PR_SCRIBE)
    scribe.exits(check=1)
    with pytest.raises(ValueError, match=r"nothing was pushed.*inv gitflow\.release-finish"):
        gitflow.release_finish.body(started.c, body_file=str(scribed))
    assert not _on_origin(started, "refs/heads/release/0.1.0")
    # Sealed for the final version, not for the candidate before it.
    assert started.version("HEAD") == "0.1.0"
    scribe.exits()
    gitflow.release_finish.body(started.c, body_file=str(scribed))
    assert _on_origin(started, "refs/heads/release/0.1.0")


def test_a_description_written_another_way_is_not_judged(started, tmp_path, fake_skill):
    scribe = fake_skill(PR_SCRIBE)
    _write(tmp_path / "mine.md", "What ships.\n")
    gitflow.release_finish.body(started.c, body_file=str(tmp_path / "mine.md"))
    assert scribe.calls == []
    assert started.opened["release/0.1.0"] == ("Release 0.1.0", "What ships.\n")


def test_a_missing_description_is_refused_before_the_version_moves(started, tmp_path):
    with pytest.raises(ValueError, match="is not a file"):
        gitflow.release_finish.body(started.c, body_file=str(tmp_path / "none.md"))
    assert started.version("HEAD") == "0.1.0rc1"


def test_a_candidate_cycle_keeps_one_draft_current_until_finish_makes_it_ready(started, scribed, fake_skill):
    scribe, herald = fake_skill(PR_SCRIBE), fake_skill(RELEASE_HERALD)
    gitflow.release_candidate.body(started.c, open_pr=True, body_file=str(scribed))
    assert started.drafts == {"release/0.1.0"}
    # Checked before the candidate exists, sealed again once it moved the head.
    assert scribe.commands == ["seal", "check", "seal", "check"]
    assert herald.calls == []

    gitflow.release_candidate.body(started.c)
    assert scribe.calls[4:] == [["refresh", "1"]]
    assert herald.calls == [["propose", "--pr", "1", "--refresh"]]

    gitflow.release_finish.body(started.c)
    assert scribe.calls[5:] == [["refresh", "1"]]
    assert len(herald.calls) == 2
    assert not started.drafts
    assert list(started.opened) == ["release/0.1.0"]
    assert started.version("origin/release/0.1.0") == "0.1.0"
    assert started.tags() == ["v0.1.0rc2", "v0.1.0rc3"]


def test_finish_puts_a_new_description_on_the_open_pull_request(started, scribed, fake_skill):
    scribe, herald = fake_skill(PR_SCRIBE), fake_skill(RELEASE_HERALD)
    gitflow.release_candidate.body(started.c, open_pr=True)
    before = len(scribe.calls)
    gitflow.release_finish.body(started.c, body_file=str(scribed))
    assert scribe.commands[before:] == ["seal", "check"]  # just written, so there is nothing to refresh
    assert herald.commands == ["propose"]
    assert started.opened["release/0.1.0"][0] == "Release 0.1.0: the first one"


@pytest.mark.parametrize("code", [1, 2])
def test_a_refresh_that_needs_a_person_is_a_next_step_and_never_a_failure(started, fake_skill, capsys, code):
    scribe, herald = fake_skill(PR_SCRIBE), fake_skill(RELEASE_HERALD)
    gitflow.release_candidate.body(started.c, open_pr=True)
    scribe.exits(refresh=code)
    herald.exits(propose=code)
    capsys.readouterr()
    gitflow.release_candidate.body(started.c)
    steps = capsys.readouterr().out.split("Next steps:")[1]
    assert f"{scribe.path.as_posix()} refresh 1" in steps
    assert f"{herald.path.as_posix()} propose --pr 1 --refresh" in steps
    assert _on_origin(started, "refs/tags/v0.1.0rc3")


def test_a_candidate_whose_description_fails_its_check_is_not_cut(started, scribed, fake_skill):
    fake_skill(PR_SCRIBE).exits(check=1)
    with pytest.raises(ValueError, match="nothing was pushed"):
        gitflow.release_candidate.body(started.c, open_pr=True, body_file=str(scribed))
    assert started.tags() == []
    assert started.version("HEAD") == "0.1.0rc1"


def test_a_draft_that_cannot_be_opened_says_not_to_cut_another_candidate(started, monkeypatch):
    def fails(*args, **kwargs):
        raise UnexpectedExit(Result(exited=1))

    monkeypatch.setattr(pullrequest, "open_pr", fails)
    with pytest.raises(ValueError, match=r"Do not re-run this.*gh pr create --draft --base main"):
        gitflow.release_candidate.body(started.c, open_pr=True)
    assert _on_origin(started, "refs/tags/v0.1.0rc2")


def test_a_title_without_open_pr_is_refused_before_a_candidate_is_cut(started):
    with pytest.raises(ValueError, match="--open-pr"):
        gitflow.release_candidate.body(started.c, title="Ship it")
    assert started.tags() == []


def test_release_push_publishes_a_fix_and_refreshes_the_open_pull_request(started, fake_skill, capsys):
    scribe, herald = fake_skill(PR_SCRIBE), fake_skill(RELEASE_HERALD)
    gitflow.release_push.body(started.c)
    assert "no open pull request yet" in capsys.readouterr().out
    assert scribe.calls == herald.calls == []

    gitflow.release_candidate.body(started.c, open_pr=True)
    _write(started.dev / "src" / "app.py", "VALUE = 11\n")
    _git(started.dev, "commit", "-qam", "a fix found in staging")
    gitflow.release_push.body(started.c)
    assert started.read("origin/release/0.1.0", "src/app.py") == "VALUE = 11\n"
    assert scribe.calls[-1] == ["refresh", "1"]
    assert herald.calls[-1] == ["propose", "--pr", "1", "--refresh"]


def test_without_the_skills_the_cycle_works_and_says_what_it_left_out(started, scribed, capsys):
    gitflow.release_candidate.body(started.c, open_pr=True, body_file=str(scribed))
    capsys.readouterr()
    gitflow.release_push.body(started.c)
    out = capsys.readouterr().out
    assert out.count("[pr-scribe]") == out.count("[release-herald]") == 1
    gitflow.release_finish.body(started.c)
    assert not started.drafts
    assert started.opened["release/0.1.0"][1].endswith("What ships.\n")


def test_release_push_refuses_any_other_branch(lab):
    repo = lab()
    repo.on("develop")
    with pytest.raises(ValueError, match="check out the branch that will ship"):
        gitflow.release_push.body(repo.c)


# ---------------------------------------------------------------------------
# Every refusal's way out, followed exactly as it is printed
# ---------------------------------------------------------------------------


def _printed(text: str) -> list[str]:
    """The commands a message gives, in order: what stands between backticks."""
    return re.findall(r"`([^`]+)`", text)


def _follow(repo: Lab, commands: list[str]) -> None:
    """Run printed git commands as a person would paste them."""
    for command in commands:
        program, *args = shlex.split(command)
        assert program == "git", command
        _git(repo.dev, *args)


def _refused(task, *args, **kwargs) -> str:
    with pytest.raises(Refusal) as refused:
        task.body(*args, **kwargs)
    return str(refused.value)


def test_a_release_started_twice_is_refused_and_can_be_carried_on_or_given_up(started):
    repo = started
    repo.on("develop")
    message = _refused(gitflow.release_start, repo.c, bump="minor")
    assert _printed(message) == ["git checkout release/0.1.0", "git branch -D release/0.1.0"]
    assert _git(repo.dev, "branch", "--list", "release/0.1.0").stdout.strip()  # it deleted nothing itself

    carry_on, give_up = _printed(message)
    _follow(repo, [carry_on])
    assert repo.version("HEAD") == "0.1.0rc1"
    repo.on("develop")
    _follow(repo, [give_up])
    gitflow.release_start.body(repo.c, bump="minor")
    assert current_branch(repo.c) == "release/0.1.0"


def test_an_abandoned_release_with_its_pull_request_open_is_given_up_as_printed(started):
    """Already finished, so it is on origin with a pull request, and a candidate was tagged. The tag stays,
    and the next cycle counts on from it instead of stopping at it."""
    repo = started
    gitflow.release_candidate.body(repo.c)  # v0.1.0rc2
    gitflow.release_finish.body(repo.c)
    message = _refused(gitflow.release_start, repo.c, bump="minor")
    assert "in this clone and on origin" in message
    _resume, close, *delete = _printed(message)
    assert close == "gh pr close https://example.invalid/pull/1"
    del repo.opened["release/0.1.0"]
    _follow(repo, delete)
    assert not _on_origin(repo, "refs/heads/release/0.1.0")

    gitflow.release_start.body(repo.c, bump="minor")
    assert repo.version("HEAD") == "0.1.0rc3"
    gitflow.release_candidate.body(repo.c)
    assert repo.tags() == ["v0.1.0rc2", "v0.1.0rc4"]
    assert repo.finish_release("release/0.1.0", "merge", "merge") == "v0.1.0"


def test_a_release_somebody_else_started_is_refused_and_can_be_fetched(started):
    repo = started
    gitflow.release_push.body(repo.c)
    repo.on("develop")
    _git(repo.dev, "branch", "-D", "release/0.1.0")
    message = _refused(gitflow.release_start, repo.c, bump="minor")
    assert "(on origin)" in message
    _follow(repo, _printed(message)[:2])
    assert repo.version("HEAD") == "0.1.0rc1"


def test_a_hotfix_started_twice_is_refused_the_same_way(lab):
    repo = lab()
    repo.release()
    branch = _hotfix_branch_pushed(repo)
    message = _refused(gitflow.hotfix_start, repo.c, bump="patch")
    assert f"git branch -D {branch}" in _printed(message)
    assert f"git push origin --delete {branch}" in _printed(message)


def _conflicting_release(repo: Lab) -> str:
    """A release merged into main whose sync conflicts with develop on a README line; the refusal's text."""
    gitflow_branch = current_branch(repo.c)
    _write(repo.dev / "README.md", README.replace("line 3", "line 3, fixed on the release"))
    _git(repo.dev, "commit", "-qam", "a fix on the release branch")
    gitflow.release_finish.body(repo.c)
    assert repo.hub_merge(gitflow_branch, "main", "merge")
    repo.commit("develop", "README.md", README.replace("line 3", "line 3, changed on develop"))
    _git(repo.dev, "checkout", "-q", gitflow_branch)
    return _refused(gitflow.release_finalize, repo.c)


@pytest.mark.parametrize("pushed", [False, True], ids=["left local", "pushed by hand"])
def test_a_conflict_resolved_as_printed_ends_in_a_described_sync_with_the_version_settled(started, fake_skill, pushed):
    """The version line is resolved to the released number, the wrong side, which is what a person may well
    pick: the re-run puts develop's own back."""
    repo = started
    scribe = fake_skill(PR_SCRIBE)
    branch, merge, add, commit, back, again = _printed(_conflicting_release(repo))
    _follow(repo, [branch])
    assert _git(repo.dev, *shlex.split(merge)[1:], check=False).returncode != 0
    _write(repo.dev / "README.md", README.replace("line 3", "line 3, both"))
    _git(repo.dev, "checkout", "v0.1.0", "--", "pyproject.toml")
    _follow(repo, [f"{add} -A", commit])
    if pushed:
        _git(repo.dev, "push", "-q", "-u", "origin", "sync/v0.1.0")
    _follow(repo, [back])
    assert again == "inv gitflow.release-finalize"
    gitflow.release_finalize.body(repo.c)

    assert scribe.commands == ["describe", "check"]
    assert "described" in repo.opened["sync/v0.1.0"][1]
    assert _git(repo.dev, "branch", "--list", "release/0.1.0").stdout.strip() == ""
    assert repo.hub_merge("sync/v0.1.0", "develop", "merge")
    assert repo.read("origin/develop", "README.md") == README.replace("line 3", "line 3, both")
    assert repo.version("origin/develop") == "0.2.0.dev0"
    repo.verify("develop")


def test_a_sync_pull_request_opened_by_hand_is_settled_by_the_re_run(started):
    repo = started
    branch, _merge, _add, _commit, back, _again = _printed(_conflicting_release(repo))
    _follow(repo, [branch])
    _git(repo.dev, "merge", "v0.1.0", check=False)
    _git(repo.dev, "checkout", "v0.1.0", "--", "README.md", "pyproject.toml")
    _git(repo.dev, "commit", "-q", "--no-edit")
    with pytest.raises(Refusal, match=r"must stay above 0\.1\.0"):
        semver.verify.body(repo.c)
    pullrequest.open_pr(repo.c, "sync/v0.1.0", "develop", "by hand", "")
    _follow(repo, [back])
    gitflow.release_finalize.body(repo.c)
    assert repo.opened["sync/v0.1.0"] == ("by hand", "")
    repo.verify("sync/v0.1.0")
    assert repo.version("origin/sync/v0.1.0") == "0.2.0.dev0"


def test_a_sync_made_by_hand_after_the_release_branch_is_gone_is_settled_by_set_next(started):
    """Its pull request was closed and its branch deleted, so there is no finalize left to run again."""
    repo = started
    gitflow.release_finish.body(repo.c)
    assert repo.hub_merge("release/0.1.0", "main", "merge")
    gitflow.release_finalize.body(repo.c)
    _git(repo.dev, "push", "-q", "origin", "--delete", "sync/v0.1.0")
    _git(repo.dev, "checkout", "-q", "-B", "sync/v0.1.0", "origin/develop")
    _git(repo.dev, "merge", "-q", "--no-ff", "--no-commit", "v0.1.0", check=False)
    _git(repo.dev, "checkout", "v0.1.0", "--", "pyproject.toml")
    _git(repo.dev, "commit", "-q", "--no-edit")
    with pytest.raises(Refusal, match=r"inv semver\.set-next"):
        semver.verify.body(repo.c)
    semver.set_next.body(repo.c)
    semver.verify.body(repo.c)
    assert repo.version("HEAD") == "0.2.0.dev0"


def test_a_branch_named_like_the_sync_without_the_release_in_it_is_refused(started):
    repo = started
    gitflow.release_finish.body(repo.c)
    assert repo.hub_merge("release/0.1.0", "main", "merge")
    _git(repo.dev, "push", "-q", "origin", "origin/develop:refs/heads/sync/v0.1.0")
    message = _refused(gitflow.release_finalize, repo.c)
    assert "does not contain v0.1.0" in message
    assert current_branch(repo.c) == "release/0.1.0"
    _follow(repo, _printed(message))
    gitflow.release_finalize.body(repo.c)
    assert "sync/v0.1.0" in repo.opened


def test_a_squashed_release_is_put_right_as_printed(started):
    repo = started
    gitflow.release_finish.body(repo.c)
    assert repo.hub_merge("release/0.1.0", "main", "squash")
    message = _refused(gitflow.release_finalize, repo.c)
    assert "Nothing was tagged" in message
    assert "inv gitflow.release-finish" in _printed(message)
    _git(repo.hub, "revert", "--no-edit", "HEAD")
    _git(repo.hub, "push", "-q", "origin", "main")
    del repo.opened["release/0.1.0"], repo.merge_oids["release/0.1.0"]
    assert repo.finish_release("release/0.1.0", "merge", "merge") == "v0.1.0"
    assert repo.version("origin/main") == "0.1.0"
    assert repo.version("origin/develop") == "0.2.0.dev0"


def test_a_hotfix_into_an_open_release_says_to_bring_that_release_up_to_date(lab, fake_skill, capsys):
    repo = lab()
    repo.release()
    repo.commit("develop", "src/other.py", "x = 3\n")
    gitflow.release_start.body(repo.c, bump="minor")
    fake_skill(PR_SCRIBE)
    gitflow.release_candidate.body(repo.c, open_pr=True)
    tag = _hotfix(repo)
    out = capsys.readouterr().out.rsplit("Next steps:", 1)[1]
    line = next(line for line in out.splitlines() if "Then bring release/0.2.0 up to date" in line)
    commands = line.split("up to date: ")[1].split(" && ")
    assert repo.hub_merge(f"sync/{tag}", "release/0.2.0", "merge")
    _follow(repo, commands[:-1])
    assert commands[-1] == "inv gitflow.release-push"
    assert repo.read("HEAD", "src/app.py") == "VALUE = 99\n"
    assert repo.version("HEAD") == "0.2.0rc2"
