---
status: idea
updated: 2026-12-27
---

# Test and install from a branch

## Context

The user, 2026-12-27, on why a trunk repository needs no release candidates: "we should be able to
test and installl things locally from feature branches and other branches like develop of hotfix."

What works today:

- `inv dist.build --dev` (and `docker.build --dev`, `helm.package --dev`) stamps a git-derived
  version on any branch, without committing, so a branch build is told apart from a release.
  `inv venv.install-wheel` puts a built wheel into the project's `.venv`.
- repo-tasks itself: `uv tool install --force --with-executables-from invoke <path of a checkout>`,
  or `'repo-tasks @ git+<repo url>@<branch>'`, installs any branch. It replaces the one global
  install every repository on the machine uses.

What is missing:

- No task installs a branch. `inv repo-tasks.update` installs the latest tag only, so the way back
  is to run it again, and nothing says so.
- A project with a console script has no task to install the branch at hand as a global tool.

## Open questions

[NEEDS CLARIFICATION: is a task wanted for this (for example `inv repo-tasks.update --ref <branch>`,
and one that installs the current checkout as a tool), or are the two uv commands, written down in
the README, enough?]

## Recommended direction

Write the two commands and the way back in the README first; that needs no decision. Add `--ref` to
`repo-tasks.update` if the commands get typed often: opt-in, the default stays the latest tag.
