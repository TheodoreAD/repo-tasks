# Modes, and `inv doctor`

[DECISION: **two modes, derived from the project and not declared** (the user, 2026-12-21: "let's
keep both, as some repos might not have a venv, and we shouldn't force that ... for python projects
we could make a rule to always use repo mode"). A repo with a `pyproject.toml` is in **repo mode**:
repo-tasks is a pinned dev dependency, in `.venv`, always. A repo without one is in **global mode**:
the global tool and the shipped configs, with no venv kept for it. A mixed repo (Python and
JavaScript) is a Python repo. `projects.mode()` is the whole rule: the file exists or it does not,
so there is nothing to declare and nothing to get wrong, and a `[mode]` key in `repo-tasks.toml` is
not read.]

Why not one mode (repo mode for everyone, the plan's first recommendation): a JavaScript-only or
docs-only repo has no reason to hold a uv-managed venv just to run `inv`, and forcing one is the
kind of cost the user named. Why not a setting: the two modes differ in ways a person cannot see,
which is what the 2026-12-21 walk of six consumers found, and a declared mode is one more thing to
disagree with the files on disk. Deriving it makes the mode a fact of the repo, which `inv doctor`
can then check.

## `inv doctor`

Unnested, beside `configure`: the command to run first when a task misbehaves and its message does
not say why. One line per question (`ok`, `warn` or `FAIL`), the fix beside each problem, exit 1
when something is broken. Read-only and offline; the one subprocess is `uv lock --check`, which the
gate runs offline already. It composes answers other modules own and adds none: the venv reader is
`venv.py`'s, the drift report `configs.drift_summary`'s, the roots and the mode `projects.py`'s.

What it checks, and why each is there:

- **The mode, and what follows from it.** Global mode asks for nothing a venv would hold. Repo mode
  needs a `.venv`; a `.venv` on a different Python than `requires-python` declares is a warning
  (`venv.check` reports it too).
- **That the run is the project's own repo-tasks.** In repo mode a run from another copy, the global
  tool, means the version the lock pins is not the one that ran. Not reported for this repo, which
  develops repo-tasks from its own source tree.
- **That the namespace was wired with `runner.configure`.** The silent failure
  [`quality-gate.md`](quality-gate.md) records: a consumer that builds its own root collection and
  does not call it gets neither the failure line nor report mode, however `REPO_TASKS_RUN_REPORT` is
  set, and nothing said so. The doctor says so, and names the call to add.
- **The lock, the shipped configs and the dev group** in repo mode, and **each declared JavaScript
  root's tools** (`inv javascript.install`).

A consumer that hand-builds its own root collection has to publish the task itself
(`Collection(..., doctor.doctor)`), as it does for `runner.configure`.

From the prior art
([`task-runner prior-art notes` in the plan](../plans/2026-12-13-ux-pass-on-repo-tasks-the-backbone-of-the-python-repos.md)):
only mise has a doctor among tox, nox, just, mise, poethepoet, hatch and pre-commit, and its shape
(what is loaded, what is ignored, a fix per warning, exit 1) is what this takes. Not in it, on
purpose: the network (`repo-tasks.status --latest` owns "am I current?"), and anything that writes.
