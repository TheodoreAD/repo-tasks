"""Tests for repo_tasks.dev_env: setup is pure orchestration (pre=[venv.create, direnv.allow,
agents.install_skills, javascript.install]) with no logic of its own to unit test beyond that wiring — covered by
test_init.py's collection-shape check plus each real task's own module tests."""

from repo_tasks import agents, dev_env, direnv, javascript, venv


def test_setup_composes_venv_direnv_skills_and_the_javascript_tools():
    # No Claude Code hook any more: writing one into the repo published the developer's home path.
    assert dev_env.setup.pre == [venv.create, direnv.allow, agents.install_skills, javascript.install]
