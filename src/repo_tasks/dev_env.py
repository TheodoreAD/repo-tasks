"""Post-clone dev-environment bootstrap: wires venv, direnv and the repo's own agent skills together
into the one command to run after cloning. Owns no logic of its own — each concern's real
implementation lives in its own module (venv.py, direnv.py, agents.py)."""

from invoke import Collection, Context, task

from .agents import install_skills
from .direnv import allow
from .javascript import install as install_javascript
from .venv import create


@task(pre=[create, allow, install_skills, install_javascript])
def setup(c: Context):
    """Run once after cloning: create or refresh .venv and let direnv auto-activate it.

    It also installs the repo's own skills from skills/ for every agent, and the tools of each
    declared JavaScript root (a no-op where there is none). The one command to run before
    anything else.

    It no longer writes a Claude Code hook into the repo: an agent's per-directory venv is now a
    machine-level concern (power-user-linux-setup's `[packages.claude-direnv-hook]`)."""


# Explicit namespace, not Collection.from_module's auto-scan: the imports above exist for `setup`'s
# pre-chain, and the auto-scan republished each of them under a second name (`dev-env.create`,
# `dev-env.allow`) alongside their real ones in venv/direnv/agents. This module deliberately owns
# exactly one task.
ns: Collection = Collection(setup)
