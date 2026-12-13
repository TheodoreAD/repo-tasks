---
status: landed
updated: 2026-12-13
source_repo: personal/nexus
source_session: 34294f1e-3eff-4138-9e6f-91db7335af4d.jsonl
source_moment: 2026-11-27
source_plan:
---

# Windows quoting and shipped config bugs

## Context

Findings from two sessions that were about to close: the repo-tasks v0.8.0 release session
(repo-tasks-0a) and an ataraxia session that measured repo-tasks' shipped configs (ataraxia-9e). Not
yet reproduced by a session working in repo-tasks.

### Windows quoting bug in `release.push-tag`

[DECISION: fixed 2026-12-13 with double quotes at both sites (`release.py`, `gitflow.py`), measured
on cmd.exe and through `git for-each-ref`: single quotes keep the quote characters in every ref name
there, double quotes are stripped by cmd.exe and inert in bash. The tests that pin the strings and
`contributing/release-flow.md` changed with it. The 29 Windows-only unit failures mentioned below
are also resolved: 24 were backslash paths spelled into commands, messages and a generated TOML file
(`version.bump` could not parse its own config on Windows), five need a POSIX shell or an exec bit
and are skipped on win32. `inv quality.check` is green on Windows. Still open from this plan: the
four shipped-config bugs below.]

`src/repo_tasks/release.py:66`, `_require_tag_on_branch`: on Windows, cmd.exe keeps the single
quotes in `--format='%(refname:short)'`, so the guard refuses a tag that really is on main. Still
present on `main` at `e59c7cf` (checked 2026-11-27).

**The same quoting is in a second place the fix must cover:** `src/repo_tasks/gitflow.py:54`
(`git for-each-ref --format='%(refname:short)' refs/heads/release/*`), pinned by
`tests/unit/test_gitflow.py:16`; `tests/unit/test_release.py:98` pins the release one. **The quotes
are there on purpose:** `contributing/release-flow.md:184` says the format must stay single-quoted
because bash breaks on the bare parentheses, so the fix has to satisfy both shells and that doc line
changes with it. Double quotes do (`--format="%(refname:short)"`: bash keeps `%(...)` literal,
cmd.exe strips the quotes and leaves a lone `%` unexpanded); not yet tried on either. When fixed,
also update `plans/2026-09-06-windows-support.md`, whose premise "No machine in this family runs
Windows" no longer holds. Separately, `inv quality.check` on a Windows checkout has 29 failing unit
tests, all Windows-only; they also fail at v0.7.2, and CI passes on Linux.

[DECISION: fixed 2026-12-13, the rest of the single-quoted commands: `repo-tasks.update` and `stamp`
(the tag list came back empty and the install command split at `@`, so `update` had never worked on
Windows), and every file listing behind the gate, which matched nothing, so shellcheck, shfmt,
actionlint, zizmor and hadolint passed on Windows without running. `tests/unit/test_projects.py`
runs the listing through a real shell and fails on any literal single-quoted command.]

[DEFERRED: **quoting built at run time is still POSIX-only.** `shlex.quote` produces single quotes,
which cmd.exe keeps: the PR title and body in `gitflow._open_pr`, `release.create --notes`, and
`dist.py`'s import probe, which also looks for `<venv>/bin/python`. Prose with newlines cannot be
passed through cmd.exe at all, so the fix is a host-aware runner that passes an argument list, or
files for bodies.]

### Shipped-config bugs (measured on ataraxia)

1. **pytest `anyio_mode`** — `pytest.ini` keeps `anyio_mode` whenever `uv.lock` contains AnyIO, even
   when only an optional group pulls it in, so pytest stops with "Unknown config option" in a
   dev-only venv
2. **basedpyright `extraPaths: ["."]`** — switches off basedpyright's automatic src lookup, so a
   src-layout app without `py.typed` gets "missing type stubs" warnings for its own package
3. **`configs.pull` shadows repo config** — silently shadows a repo's `[tool.ruff]`,
   `[tool.basedpyright]` and `[tool.pytest.ini_options]`
4. **ruff `extend` and banned-api** — `extend` replaces the parent's banned-api table instead of
   merging it (tested by that session)

### Related, in other repos

- Done: scaffoldapy dropped the `~/.cache/claude-code` e2e assertion in `5d81543` (2026-11-26) and
  swept to v0.8.0 in `157caf7`
- Done: power-user-linux-setup dropped wire-claude-hook from `docs/tasks.md` in `cc86ee4`

## Evidence

Cross-session wrap-up messages received in the nexus session above on 2026-11-27, from repo-tasks-0a
("one question is still waiting on the user … release.py:66") and ataraxia-9e ("Four bugs: (a)
pytest.ini keeps anyio_mode …"). The user had not yet said whether to file the quoting bug; it is
filed here so it isn't lost when those sessions close.

## Open questions

- Pass git arguments as a list (no shell), or double quotes that both shells read the same? Double
  quotes keep `c.run` and the tests' exact-string pins; a list would mean leaving `c.run` for those
  two calls.
- Onboard ataraxia onto repo-tasks partially (dev dependency plus venv/deps/ci tasks), or only after
  the config redesign below?

## Recommended direction

Fix the push-tag quoting first: it blocks releasing from Windows. For the config bugs, consider the
design idea from the ataraxia measurement: `configs.pull` writes the shipped base files to
`.repo-tasks/`, root configs inherit from them (ruff `extend`, basedpyright `extends`, dprint
`extends`) with a repo layer on top, and pytest extras come from a `[pytest]` table in
`repo-tasks.toml`. The type checker needs none of it since the move to pyrefly, whose config the
consumer owns and which extends the shipped base.

## Migrated to

- The quoting fix and the cmd.exe rules: `src/repo_tasks/shell.py` and its tests.
- AnyIO behind an extra: `contributing/test-tiers.md`, `anyio_mode`.
- Shadowed `pyproject.toml` tables: `configs.pull` now names them.
- Config layering, the `banned-api` and `extraPaths` traps, and onboarding ataraxia: the UX plan,
  "Config layering".
