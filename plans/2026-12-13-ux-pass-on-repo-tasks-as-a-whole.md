---
status: idea
updated: 2026-12-13
---

# A UX pass on repo-tasks as a whole, and on every tool it installs

## Context

The user, 2026-12-13: "we need repo tasks to have awesome ux for all the tools it installs, and
itself as a whole." This plan records what was measured in one session while adopting pyrefly, so
the pass starts from findings rather than impressions. Nothing here has been designed yet.

Fixed in that session, because each was a defect rather than a taste:

- `configs.pull` wrote CRLF on Windows (text mode), so a pull left six of seven files showing as
  modified with no content change. It now writes bytes.
- `version.bump` could not run on Windows: the generated bump-my-version config held
  `members\svc\pyproject.toml`, which TOML reads as an escape. Paths in generated files, commands
  and messages are now spelled with forward slashes.
- `release.push-tag` refused a tag that was on main under cmd.exe (single-quoted `--format`).
- `inv quality.check` had 29 failing unit tests on Windows since v0.7.2; it is green there now.

## Findings still open

- **`inv -l` is one flat list of 233 lines** across about twenty namespaces, with each task's
  summary cut at the first wrapped line. A newcomer cannot tell which five commands matter. The
  daily ones are `quality.precommit`, `quality.check`, `test.unit` and `configs.pull`. [NEEDS
  CLARIFICATION: invoke has no grouping. Options: a short `inv`-with-no-args screen that names the
  daily tasks and the namespace list, a README table generated from the same source `docs.generate`
  already renders, or both. Which?]
- **The "running from outside this project" warning repeats on every gate step.** It is printed once
  per tool (`ruff`, `basedpyright`, `dprint`, ...) in a repo with no dev group, each with the same
  three next steps. It could print once per run, naming every tool it saw.
- **Adopting pyrefly is three manual steps** (`configs.pull`, `typecheck.adopt`, `pyrefly suppress`)
  and the next-steps block names them. It is a candidate for one task, `typecheck.migrate`, that
  runs all three and reports the counts, once a second consumer has done it by hand and the shape is
  known.
- **pyrefly uses the interpreter on `PATH`, not the repo's `.venv`.** In a clone without an
  activated venv it reports `missing-import` for every dependency. Measured on a scratch clone of
  agent-skills before `uv sync`. `quality.type-check` could pass `--python-interpreter` from the
  venv the repo-tasks shim resolves, or say so when imports fail wholesale.
- **72 `# pyrefly: ignore[missing-attribute]` comments in repo-tasks' own tests**, all on
  `c.run.assert_called_once_with(...)` and `c.run.call_args_list` against invoke's `MockContext`. A
  typed fixture or helper (`calls(c)`) removes them and every consumer's copy. Worth doing before
  other consumers adopt, or each repeats the same suppressions.
- **Every Windows-only gap found so far was a platform assumption in a test or a string.** Worth one
  Windows CI job for the unit tier, so the next one is found by CI and not by a person. See
  `plans/2026-09-06-windows-support.md`, whose premise "no machine in this family runs Windows" no
  longer holds.
- **`quality.verify-types` has no pyrefly counterpart**, so a pyrefly repo still needs basedpyright
  installed for it. Either drop the task or keep basedpyright in the dev group for it alone.

## Open questions

[NEEDS CLARIFICATION: what does "awesome UX" mean to the user for the first five minutes in a new
repo versus the daily loop? The findings above are the daily loop. A first-run walkthrough
(`inv configure` end to end in a fresh generated repo, on Windows and Linux) has not been timed or
read as a newcomer would, and is the other half.]

[NEEDS CLARIFICATION: "all the tools it installs" — the quality tools in `repo-tasks-quality`, or
also the machine tools `power-user-linux-setup` installs? This plan assumes the first.]

## Recommended direction

1. Land the pyrefly migration first (`plans/2026-12-13-type-checker-integration-in-repo-tasks.md`),
   since most of the config UX changes with it.
2. Then one pass over `inv -l` and the README task table, using the daily-loop list above.
3. Collapse the repeated outside-the-project warning.
4. Add the Windows unit job.
