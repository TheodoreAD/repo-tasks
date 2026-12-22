"""The skill this repo ships for running its tasks (skills/repo-tasks/) must not go stale: every
task it names exists, and every scope it names is one `test.related` takes."""

import re
from pathlib import Path

import pytest

from repo_tasks import ns
from repo_tasks.related import SCOPES

_SKILL = Path(__file__).resolve().parents[2] / "skills" / "repo-tasks" / "SKILL.md"
_TEXT = _SKILL.read_text(encoding="utf-8")


def test_the_frontmatter_names_the_skill_after_its_folder_and_fits_the_description_limit():
    _, frontmatter, _ = _TEXT.split("---\n", 2)
    fields = dict(line.split(": ", 1) for line in frontmatter.strip().splitlines())
    assert fields["name"] == _SKILL.parent.name
    assert 0 < len(fields["description"]) <= 1024


@pytest.mark.parametrize("name", sorted(set(re.findall(r"`inv ([a-z-]+\.[a-z-]+)", _TEXT))))
def test_every_task_the_skill_names_exists(name):
    assert name in ns.task_names


def test_every_scope_the_skill_names_exists():
    assert set(re.findall(r"--scope (\w+)", _TEXT)) <= set(SCOPES)
