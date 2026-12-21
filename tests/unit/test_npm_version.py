"""Tests for repo_tasks.npm_version: the command it builds and what it does when npm is absent or
fails. The real npm is exercised in tests/integration/test_javascript_integration.py."""

import subprocess

import pytest

from repo_tasks import npm_version


class _Ran:
    """Stands in for `subprocess.run`, recording each argument list and answering from a script."""

    def __init__(self, *codes: int) -> None:
        self.calls: list[list[str]] = []
        self._codes = list(codes)

    def __call__(self, args: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        self.calls.append(args)
        return subprocess.CompletedProcess(args, self._codes.pop(0) if self._codes else 0, stdout="out", stderr="err")


def test_the_command_writes_both_files_and_leaves_the_commit_and_tag_to_bump_my_version():
    command = npm_version.npm_version_command("/bin/npm", "web", "0.2.0-rc.1")

    assert command == [
        "/bin/npm", "--prefix", "web", "version", "0.2.0-rc.1",
        "--no-git-tag-version", "--allow-same-version", "--ignore-scripts",
    ]  # fmt: skip


def test_set_version_runs_the_npm_it_found_and_stages_only_when_asked(monkeypatch):
    monkeypatch.setattr(npm_version.shutil, "which", lambda tool: f"/found/{tool}")
    ran = _Ran()
    monkeypatch.setattr(npm_version.subprocess, "run", ran)

    npm_version.set_version("web", "1.2.3")
    assert [call[0] for call in ran.calls] == ["/found/npm"]

    ran.calls.clear()
    npm_version.set_version("web", "1.2.3", stage=True)
    assert ran.calls[1] == ["git", "add", "--", "web/package.json", "web/package-lock.json"]


def test_a_missing_npm_and_a_failing_npm_stop_with_a_message(monkeypatch):
    monkeypatch.setattr(npm_version.shutil, "which", lambda tool: None)
    with pytest.raises(SystemExit, match="npm is not on PATH"):
        npm_version.set_version("web", "1.2.3")

    monkeypatch.setattr(npm_version.shutil, "which", lambda tool: "/found/npm")
    monkeypatch.setattr(npm_version.subprocess, "run", _Ran(1))
    with pytest.raises(SystemExit, match=r"npm version 1\.2\.3 failed in web"):
        npm_version.set_version("web", "1.2.3")


def test_a_failing_git_add_stops_the_bump_before_the_commit(monkeypatch):
    monkeypatch.setattr(npm_version.shutil, "which", lambda tool: "/found/npm")
    monkeypatch.setattr(npm_version.subprocess, "run", _Ran(0, 128))

    with pytest.raises(SystemExit, match="git add"):
        npm_version.set_version("web", "1.2.3", stage=True)


def test_main_takes_a_root_and_a_version_and_rejects_anything_else(monkeypatch, capsys):
    seen: list[tuple[str, str, bool]] = []

    def record(root: str, semver: str, *, stage: bool = False) -> None:
        seen.append((root, semver, stage))

    monkeypatch.setattr(npm_version, "set_version", record)

    assert npm_version.main(["web", "1.2.3"]) == 0
    assert seen == [("web", "1.2.3", True)]
    assert npm_version.main(["web"]) == 2
    assert "usage:" in capsys.readouterr().err
