"""A version bump that reaches a JavaScript root, run for real: bump-my-version, `npm version` and git
in a throwaway repository.

The unit tier pins the hook strings `version` writes. What only a real run shows: that npm writes both
places of a lockfile and nothing else (a dependency locked at the same number as the repo stays where
it was, which a text search for `"version": "0.1.0"` would have rewritten), that the files npm wrote
are staged into the bump commit rather than left beside it, and that the hook runs at all on
Windows, where bump-my-version starts it without a shell and `npm` is `npm.cmd`. Skipped where node or
npm is absent.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from repo_tasks import javascript, version

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None or shutil.which("npm") is None, reason="needs node and npm"
)


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _bumpable_repo(root: Path) -> None:
    """A git repo with a Python version, and a JavaScript root whose lock holds a dependency at the
    very number the repo is at: the case a text search for `"version": "0.1.0"` would corrupt."""
    _write(root / "pyproject.toml", '[project]\nname = "sample"\nversion = "0.1.0"\n')
    _write(root / "repo-tasks.toml", '[javascript]\nroots = ["web"]\nversioned = ["web"]\n')
    _write(root / "web/package.json", json.dumps({"name": "web", "version": "0.1.0", "private": True}, indent=2) + "\n")
    _write(
        root / "web/package-lock.json",
        json.dumps(
            {
                "name": "web",
                "version": "0.1.0",
                "lockfileVersion": 3,
                "requires": True,
                "packages": {
                    "": {"name": "web", "version": "0.1.0"},
                    "node_modules/other": {"version": "0.1.0", "resolved": "https://registry.example.invalid/other"},
                },
            },
            indent=2,
        )
        + "\n",
    )
    for args in (
        ["init", "-b", "main"],
        ["config", "user.email", "test@example.invalid"],
        ["config", "user.name", "Test"],
        ["add", "-A"],
        ["commit", "-m", "initial"],
    ):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True).stdout.strip()


def _versions(root: Path) -> tuple[str, str, str, str]:
    manifest = json.loads((root / "web/package.json").read_text(encoding="utf-8"))
    lock = json.loads((root / "web/package-lock.json").read_text(encoding="utf-8"))
    return (
        manifest["version"],
        lock["version"],
        lock["packages"][""]["version"],
        lock["packages"]["node_modules/other"]["version"],
    )


def test_a_bump_moves_the_versioned_roots_manifest_and_both_lock_places_in_one_commit(c, tmp_path, monkeypatch):
    _bumpable_repo(tmp_path)
    monkeypatch.chdir(tmp_path)

    version.bump.body(c, part="minor")

    # The dependency locked at 0.1.0 is not the repo's version and stays where it was.
    assert _versions(tmp_path) == ("0.2.0-rc.1", "0.2.0-rc.1", "0.2.0-rc.1", "0.1.0")
    assert 'version = "0.2.0rc1"' in (tmp_path / "pyproject.toml").read_text(encoding="utf-8")
    assert _git(tmp_path, "tag", "--list") == "v0.2.0rc1"
    assert _git(tmp_path, "rev-list", "--count", "HEAD") == "2"
    # Staged into the bump commit, not left modified beside it.
    assert _git(tmp_path, "status", "--porcelain") == ""
    assert javascript.lock_problems(tmp_path / "web", version="0.2.0-rc.1") == []


def test_a_final_bump_and_a_dev_build_keep_the_roots_in_step(c, tmp_path, monkeypatch):
    _bumpable_repo(tmp_path)
    monkeypatch.chdir(tmp_path)
    version.bump.body(c, part="minor", rc=False)
    assert _versions(tmp_path)[:3] == ("0.2.0", "0.2.0", "0.2.0")

    _write(tmp_path / "later.txt", "a change after the release\n")
    _git(tmp_path, "add", "later.txt")
    _git(tmp_path, "commit", "-m", "later")
    version.set_dev.body(c)

    dev = _versions(tmp_path)
    assert dev[0].startswith("0.2.1-dev.1.g")
    assert dev[0] == dev[1] == dev[2]
    assert "web/package.json" in _git(tmp_path, "status", "--porcelain")
