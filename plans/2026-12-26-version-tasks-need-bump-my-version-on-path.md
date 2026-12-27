---
status: landed
updated: 2026-12-27
source_repo: a private repo
source_session: 91f90cc4-dbef-4a37-b6ad-7b8c2aaa3be9.jsonl
source_moment: 2026-12-26T13:26:00Z
source_plan: # the filing repo's plan that owns this decision, or blank if it reports a fact
---

# Version tasks need bump my version on path

## Found

2026-12-26, switching a private consumer to gitflow with repo-tasks 0.16.0 as the global uv tool.

`inv semver.set-next --version 0.1.0.dev0` failed:
`'bump-my-version' is not recognized as an internal or external command`. The tool is installed with
`--with-executables-from invoke`, so bump-my-version, a runtime dependency of repo-tasks, is in the
tool environment but not on PATH, and it is called by name. A consumer that neither pins repo-tasks
in its lock nor declares bump-my-version cannot use any task that writes a version,
`gitflow.release-start` included. `configs.ensure-deps` does not add it.

Worked around once by prepending `<uv tool dir>/repo-tasks/Scripts` to PATH for that one call.

Fix to weigh: call it through the running interpreter (`sys.executable -m bumpversion`), which needs
nothing on PATH.

## Also seen

`inv protect.apply` on a private repo on the free plan sets the merge settings, then fails with a
raw HTTP 403 from the rulesets listing. It could say that rulesets need a paid plan or a public
repo, and exit cleanly after the settings.

## Migrated to

- `src/repo_tasks/version.py`: bump-my-version runs through the running interpreter.
- `src/repo_tasks/protect.py`: a repository that cannot have rulesets is told so.
