---
status: landed
updated: 2026-12-13
source_repo: personal/agent-skills
source_session: 4c7ce63f-99c4-4230-9f5b-a78644ce587a.jsonl
source_moment: 2026-11-29 # the first `inv quality.precommit` of the session, right after `absorb --apply`
source_plan: # blank: reports a fact
---

# Gate tools not found when the global `inv` runs outside an active venv

## Context

In a "configs only" consumer (one that does not depend on repo-tasks and runs the global `uv tool`
install, like agent-skills, scaffoldapy and ingesta in `contributing/consumer-sweep.md`), bare
`inv quality.precommit` on Windows fails at its first step. The gate's tools are installed in the
project's `.venv`, but nothing puts that venv on `PATH`:

```
[configs] ruff not found on PATH — ruff is not installed in this project's environment. repo-tasks
ships it in the repo-tasks-quality manifest, so either this project's dependency-groups.dev is
behind that manifest or .venv is out of sync with the lock.
```

`uv run inv quality.precommit` in the same directory passes, with 1554 tests green.

**Why.** This repo's `.venv` has no `inv.exe`, because invoke is not a dependency of a configs-only
consumer. So the venv shim from power-user-linux-setup (`~/.local/share/venv-shims/inv.ps1`) finds
no `.venv\Scripts\inv.exe` and falls back to the next `inv` on `PATH`, which is the global tool
(`…\uv\tools\shims\inv.exe`, repo-tasks v0.8.0, `9096e68`). The shim prepends `.venv\Scripts` to
`PATH` and sets `VIRTUAL_ENV` only on its found-in-venv branch, not on the fallback. The global tool
then runs with a `PATH` that lacks `.venv\Scripts`, so `configs.require_tool`'s
`shutil.which("ruff")` returns None. Every `c.run("ruff
…")` after it would fail the same way.
`uv run inv` works because uv puts `.venv\Scripts` on `PATH` before it resolves `inv`, and then
finds the same global tool.

On Linux the user-level direnv hook activates the venv for the agent's shell, so this has not been
seen there. Any shell without that hook (a plain terminal, an IDE task runner, another harness) hits
it the same way.

**The message is wrong as well as unhelpful.** It says ruff "is not installed in this project's
environment" and sends the reader to `configs.ensure-deps`, `inv deps.lock` and `inv venv.sync`.
ruff was installed: `.venv\Scripts\ruff.exe` exists, and `inv venv.sync` reported "Checked 22
packages" and changed nothing. All three remedies are no-ops, and the session that hit it spent
three calls on them before finding the cause.

## Evidence

- agent-skills, Windows 11, PowerShell 7, 2026-11-29: `inv quality.lint-check` reproduces it in
  seconds. `Test-Path .venv\Scripts\inv.exe` returns False, `.venv\Scripts\ruff.exe` exists, and
  `VIRTUAL_ENV` is unset in the agent's shell.
- `(Get-Command inv -All).Source` lists `~\.local\share\venv-shims\inv.ps1` first, then
  `~\scoop\persist\uv\tools\shims\inv.exe`.
- The message comes from `repo_tasks/configs.py`, `require_tool`, which checks only
  `shutil.which(tool)`.

## Open questions

Decided by the user 2026-11-29: **in repo-tasks only.** The venv shim in power-user-linux-setup
stays as it is. A fix inside repo-tasks covers every way `inv` can be started (the shim's fallback,
a plain terminal, an IDE task runner, another harness), while a shim change would cover only shells
that have the shim.

## Recommended direction

- **Make the project's venv visible from inside repo-tasks.** When the collection loads and
  `VIRTUAL_ENV` is unset, or names a different directory, find the nearest `.venv` at or above the
  project root and prepend its `Scripts` (Windows) or `bin` (POSIX) directory to
  `os.environ["PATH"]`, setting `VIRTUAL_ENV`. Every `shutil.which` and `c.run` after that sees the
  project's tools, whichever `inv` was started. It should be a no-op when that venv is already
  active, so Linux under direnv and `uv run inv` are unchanged.
- **Split `require_tool`'s message into its two real cases.** When the tool exists in the project's
  `.venv` but is not on `PATH`, say exactly that, and name `uv run inv …` as the immediate
  workaround. Keep the current dev-group drift message for the case where the venv really lacks the
  tool.
- **A test that fails on this shape.** Run a gate preflight in a consumer fixture whose `.venv`
  holds a tool, from an environment with `VIRTUAL_ENV` unset and that venv off `PATH`. It should
  find the tool, and the message test should cover the venv-but-not-on-`PATH` case.

## Progress

- 2026-12-13: hit again in agent-skills, so the fault is still open. **Fixed for that one repo by
  moving it to repo mode** (the user: "perhaps we need to use repo-tasks in repo mode, so it's
  imported and the repo installs invoke in its venv"): `repo-tasks` is now a pinned dev dependency
  there (agent-skills `e793ddf`), `.venv\Scripts\inv.exe` exists, the venv shim starts it and puts
  the venv on `PATH`, and bare `inv quality.lint-check` passes. The repo-tasks-side fix above (a
  venv-aware lookup) is still wanted for the configs-only consumers that keep the global tool,
  `scaffoldapy` and `ingesta`; the decision to do it in repo-tasks only stands. A question for the
  user: should those two also move to repo mode, which removes the need?

## Migrated to

- The fix and why it lives in repo-tasks rather than the shell shim: `expose_project_venv` in
  `src/repo_tasks/venv.py`.
- Whether `scaffoldapy` and `ingesta` move to repo mode: the "one mode or two" question in the UX
  plan.
- Not migrated: the two-case `require_tool` message it proposed. With the venv on `PATH` the
  present-but-unfound case no longer arises.
