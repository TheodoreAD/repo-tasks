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
- Mock assertions on invoke's `MockContext` needed a suppression each under pyrefly (65 in this
  repo). Fixed in invoke-stubs 0.4.1, so no consumer writes any.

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
  runs all three and reports the counts. Six consumers have now done it by hand; what recurred is in
  `contributing/type-checking.md`, "Moving an existing repo".
- **`configs.pull` silently drops what a repo added to a shipped file.** agent-skills lost its own
  `behaviour` marker from `pytest.ini`, its opt-in tier then failed to collect, and the gate did not
  notice. The pull prints "pulled" either way; it could show what it is about to remove.
- **pyrefly uses the interpreter on `PATH`, not the repo's `.venv`.** In a clone without an
  activated venv it reports `missing-import` for every dependency. Measured on a scratch clone of
  agent-skills before `uv sync`. `quality.type-check` could pass `--python-interpreter` from the
  venv the repo-tasks shim resolves, or say so when imports fail wholesale.
- **`inv deps.lock --package a --package b` fails with "No idea what 'b' is!".** `check-currency`
  lists one command per package, and there is no way to take several at once. An iterable flag would
  do.
- **Every Windows-only gap found so far was a platform assumption in a test or a string.** Worth one
  Windows CI job for the unit tier, so the next one is found by CI and not by a person. See
  `plans/2026-09-06-windows-support.md`, whose premise "no machine in this family runs Windows" no
  longer holds. The worst case so far passed: until `v0.9.1` five file checks in the gate matched no
  files on Windows and it reported success. A check that finds nothing to run on should say so.
- **`quality.verify-types` has no pyrefly counterpart**, so a pyrefly repo still needs basedpyright
  installed for it. Either drop the task or keep basedpyright in the dev group for it alone.

## Open questions

[DECISION: the pass covers **daily use** first, per the user 2026-12-13: "daily use". The first-run
walkthrough in a fresh generated repo is a later, separate look.]

[NEEDS CLARIFICATION: "all the tools it installs" — the quality tools in `repo-tasks-quality`, or
also the machine tools `power-user-linux-setup` installs? This plan assumes the first.]

## Recommended direction

1. One pass over `inv -l` and the README task table, using the daily-loop list above.
2. Collapse the repeated outside-the-project warning.
3. Add the Windows unit job.

## Migrated to

Merged 2026-12-13 into `plans/2026-12-13-ux-pass-on-repo-tasks-the-backbone-of-the-python-repos.md`:
the open findings, the user's words and both open questions. The fixed defects are in their commits.
