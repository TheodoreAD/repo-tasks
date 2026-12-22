"""Where a skill's script is looked for, and the two spellings of a call to it: the one a task runs and
the one it prints. The scripts really running is the lab's (tests/integration/test_gitflow_lab.py)."""

import sys
from pathlib import Path

import pytest
from invoke import MockContext, Result

from repo_tasks import shell, skillscripts
from repo_tasks.skillscripts import PR_SCRIBE, RELEASE_HERALD


def _install(base: Path, folder: str = ".agents", script: skillscripts.SkillScript = PR_SCRIBE) -> Path:
    path = base / folder / "skills" / script.skill / "scripts" / script.file
    path.parent.mkdir(parents=True)
    path.write_text("", encoding="utf-8")
    return path


def test_no_skill_installed_is_none(tmp_cwd):
    assert skillscripts.find(PR_SCRIBE) is None


@pytest.mark.parametrize("folder", [".agents", ".claude"])
@pytest.mark.parametrize("where", ["repository", "home"])
def test_each_install_folder_is_looked_in(tmp_cwd, isolated_home, folder, where):
    installed = _install(tmp_cwd if where == "repository" else isolated_home, folder)
    assert skillscripts.find(PR_SCRIBE) == installed


def test_the_repositorys_own_copy_wins_over_the_home_one(tmp_cwd, isolated_home):
    _install(isolated_home)
    own = _install(tmp_cwd, ".claude")
    assert skillscripts.find(PR_SCRIBE) == own


def test_the_variable_wins_over_every_installed_copy(tmp_cwd, tmp_path, monkeypatch):
    _install(tmp_cwd)
    named = tmp_path / "checkout" / "pr_scribe.py"
    named.parent.mkdir()
    named.write_text("", encoding="utf-8")
    monkeypatch.setenv(PR_SCRIBE.variable, str(named))
    assert skillscripts.find(PR_SCRIBE) == named
    assert skillscripts.find(RELEASE_HERALD) is None  # each skill has its own variable


def test_a_variable_naming_a_missing_file_switches_the_skill_off_and_says_so(tmp_cwd, monkeypatch, capsys):
    _install(tmp_cwd)
    monkeypatch.setenv(PR_SCRIBE.variable, "nowhere.py")
    assert skillscripts.find(PR_SCRIBE) is None
    skillscripts.say_skipped(PR_SCRIBE, "a one-line description")
    assert "REPO_TASKS_PR_SCRIBE names no file (nowhere.py): a one-line description" in capsys.readouterr().out


def test_run_hands_back_a_failure_instead_of_raising(monkeypatch):
    monkeypatch.setattr(shell, "WINDOWS", False)
    monkeypatch.setattr(sys, "executable", "/opt/my python/bin/python")
    c = MockContext(run={"'/opt/my python/bin/python' /s/pr_scribe.py check 'a b.md'": Result(exited=2)})
    assert skillscripts.run(c, Path("/s/pr_scribe.py"), "check", "a b.md").exited == 2
    assert c.run.call_args.kwargs == {"echo": True, "warn": True, "encoding": "utf-8"}


def test_the_printed_command_is_one_a_person_can_paste():
    line = skillscripts.command(Path("/my skills/pr_scribe.py"), "merge", "7", "--wait", "600")
    assert line.split(" ", 1)[1] == '"/my skills/pr_scribe.py" merge 7 --wait 600'
    assert line.startswith("python")
