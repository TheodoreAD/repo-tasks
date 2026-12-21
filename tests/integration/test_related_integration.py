"""`test.related --verify` against real git and a real pytest, in a throwaway repo.

The unit tier asserts on the command strings the task builds and on canned pytest output, so it
cannot say whether the failing-file lines `--verify` reads are what pytest really prints, or whether
the two runs agree about which tests exist. This is where that is settled. Needs neither Docker nor
a network, like `test_version_integration.py`, and lives here only because it starts git and pytest
for real, which the unit tier promises never to do.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from invoke import Config, Context, Exit

from repo_tasks import testing

# A repo with a module that a test loads by string. No import connects them, which is the case an
# `ast` walk cannot see and `--verify` is for.
_TREE = {
    "pytest.ini": "[pytest]\npythonpath = src\ntestpaths = tests/unit\n",
    "src/pkg/__init__.py": "",
    "src/pkg/solo.py": "SOLO = 1\n",
    "src/pkg/dyn.py": "VALUE = 1\n",
    "tests/unit/test_solo.py": "from pkg.solo import SOLO\n\n\ndef test_solo():\n    assert SOLO\n",
    "tests/unit/test_loader.py": (
        'import importlib\n\n\ndef test_loader():\n    assert importlib.import_module("pkg.dyn").VALUE == 1\n'
    ),
}


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for relative, text in _TREE.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@example.invalid")
    _git(tmp_path, "config", "user.name", "Test")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-m", "initial")
    monkeypatch.chdir(tmp_path)
    # The pytest that runs this test is the one the task should start, wherever PATH points.
    monkeypatch.setenv("PATH", f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setattr(testing, "require_tool", lambda tool: None)
    return tmp_path


def _context() -> Context:
    """A real context that does not read stdin, which pytest's capture refuses to hand over."""
    return Context(Config(overrides={"run": {"in_stream": False}}))


def test_verify_finds_a_test_that_only_a_string_load_links_to_the_changed_module(repo, capsys):
    (repo / "src/pkg/solo.py").write_text("SOLO = 2\n", encoding="utf-8")
    (repo / "src/pkg/dyn.py").write_text("VALUE = 2\n", encoding="utf-8")  # breaks test_loader

    with pytest.raises(Exit) as exc_info:
        testing.related.body(_context(), verify=True)

    out = capsys.readouterr().out
    assert exc_info.value.code == 1
    assert "[test.related] 1 of 2 test files" in out  # the selection ran test_solo and it passed
    assert "verify: MISS — 1 test file(s) outside the selection fail:" in out
    assert "  tests/unit/test_loader.py\n    should have been selected by: src/pkg/dyn.py\n" in out
    assert "names pkg.dyn" in out


def test_verify_passes_when_nothing_outside_the_selection_breaks(repo, capsys):
    (repo / "src/pkg/solo.py").write_text("SOLO = 2\n", encoding="utf-8")

    testing.related.body(_context(), verify=True)

    out = capsys.readouterr().out
    assert "verify: ok — the 1 test files outside the selection pass" in out
