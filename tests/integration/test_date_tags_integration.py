"""A repository that tagged by date before it took semantic versions, with `[tags] not-versions`
naming the old tags: the real tasks against a real git repository holding seven date tags and no
other, and again once 0.2.0 has shipped and an eighth date tag has been added after it.

In the integration tier because it shells out to git and bump-my-version for real; it needs neither
Docker nor a package index, so it never skips.
"""

import subprocess
from pathlib import Path

import pytest

from repo_tasks import gitflow, release, semver, tags, version

_DATE_TAGS = [f"v2026.{day}" for day in ("09.28", "10.05", "10.26", "11.09", "11.30", "12.07", "12.14")]
_PYPROJECT = '[project]\nname = "setup"\nversion = "0.1.0"\nrequires-python = ">=3.11"\ndependencies = []\n'
_SETTINGS = '[branches]\ntrunk = "master"\n\n[tags]\nnot-versions = ["v20[0-9][0-9].*"]\n'


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True)
    return result.stdout.strip()


def _commit(root: Path, message: str) -> None:
    _git(root, "add", "-A")
    _git(root, "commit", "--allow-empty", "-m", message)


def _hold(root: Path, held: str) -> None:
    path = root / "pyproject.toml"
    path.write_text(_PYPROJECT.replace('"0.1.0"', f'"{held}"'), encoding="utf-8", newline="\n")


@pytest.fixture
def repo(tmp_path, monkeypatch) -> Path:
    """`master` on 0.1.0 with the seven date tags in its history, `develop` on 0.2.0.dev0."""
    _git(tmp_path, "init", "-b", "master")
    _git(tmp_path, "config", "user.email", "test@example.invalid")
    _git(tmp_path, "config", "user.name", "Test")
    _git(tmp_path, "config", "core.autocrlf", "false")
    _hold(tmp_path, "0.1.0")
    (tmp_path / "repo-tasks.toml").write_text(_SETTINGS, encoding="utf-8")
    _commit(tmp_path, "initial")
    for tag in _DATE_TAGS:
        _commit(tmp_path, f"work of {tag}")
        _git(tmp_path, "tag", tag)
    _git(tmp_path, "checkout", "-b", "develop")
    _hold(tmp_path, "0.2.0.dev0")
    _commit(tmp_path, "start the development line")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _ship_0_2_0(repo: Path) -> None:
    """What a release leaves behind: 0.2.0 tagged on `master`, `develop` moved on past it."""
    _git(repo, "checkout", "master")
    _git(repo, "merge", "--no-ff", "-m", "release 0.2.0", "release/0.2.0")
    _git(repo, "tag", "v0.2.0")
    _git(repo, "checkout", "develop")
    _git(repo, "merge", "--no-ff", "-m", "sync 0.2.0", "master")
    _hold(repo, "0.3.0.dev0")
    _commit(repo, "move develop on")


def _verify(c, repo: Path, branch: str) -> None:
    _git(repo, "checkout", branch)
    semver.verify.body(c)


def test_date_tags_are_no_releases_before_the_first_one(c, repo):
    assert tags.latest_release(c) is None
    _verify(c, repo, "develop")
    _verify(c, repo, "master")
    with pytest.raises(Exception, match="no release has been tagged yet"):
        semver.set_next.body(c)

    _git(repo, "checkout", "develop")
    gitflow.release_start.body(c, bump="minor")

    assert _git(repo, "branch", "--show-current") == "release/0.2.0"
    assert version.current_version(c) == "0.2.0rc1"
    semver.verify.body(c)


def test_after_the_first_release_a_later_date_tag_still_counts_for_nothing(c, repo):
    _git(repo, "checkout", "develop")
    gitflow.release_start.body(c, bump="minor")
    _hold(repo, "0.2.0")
    _commit(repo, "0.2.0")
    _ship_0_2_0(repo)
    _git(repo, "checkout", "master")
    _commit(repo, "one last dated release")
    _git(repo, "tag", "v2026.12.28")

    assert str(tags.latest_release(c)) == str(version.Version.parse("0.2.0"))
    _verify(c, repo, "develop")
    _verify(c, repo, "master")
    _git(repo, "checkout", "master")
    assert release._latest_tag(c) == "v0.2.0"
    assert version._dev_version().base == "0.2.1"
    _git(repo, "checkout", "develop")
    semver.set_next.body(c)
    assert version.current_version(c) == "0.3.0.dev0"
    gitflow.release_start.body(c, bump="minor")
    assert _git(repo, "branch", "--show-current") == "release/0.3.0"
    semver.verify.body(c)


@pytest.mark.parametrize("held", ["0.1.0", "0.2.0.dev0"])
def test_without_the_setting_the_date_tags_count_as_before(c, repo, held):
    (repo / "repo-tasks.toml").write_text('[branches]\ntrunk = "master"\n', encoding="utf-8")
    _hold(repo, held)

    assert str(tags.latest_release(c)) == str(version.Version.parse("2026.12.14"))
