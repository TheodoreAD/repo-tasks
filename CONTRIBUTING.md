# Contributing to repo-tasks

The nexus for "why is it built this way": [`README.md`](README.md) says what the tasks are and how
to use them, [`AGENTS.md`](AGENTS.md) holds the instructions an agent needs up front, and the files
under `contributing/` hold the reasoning — settled decisions, what was rejected, and the pitfalls
confirmed by hitting them. Read the relevant one before changing behavior it covers.

## Before a change is done

`inv quality.precommit` — fix, then check, then the unit tier. Every commit, markdown-only ones
included (`dprint` reflows prose, and a skipped gate is the most common red CI run in this family).
`inv quality.check` is the same gate without mutations; `inv -l` lists the individual tasks.

`inv ci.status` — before pushing. Nothing here runs on a schedule and nobody watches the Actions
tab, so this is what keeps a failed run from going unnoticed; see
[`contributing/quality-gate.md`](contributing/quality-gate.md).

## Where the reasoning lives

- [`contributing/task-module-conventions.md`](contributing/task-module-conventions.md) — the rules
  every task module follows: never silently mutate, single-writer ownership of `uv.lock` and version
  fields, no-op cleanly when an artifact kind is absent, zero-config defaults, stop loudly and say
  what to run next, one module per facility, sibling imports, and how a docstring opens so the task
  list and `inv help --topic` can show its first sentence and first paragraph.
- [`contributing/release-flow.md`](contributing/release-flow.md) — how gitflow is applied (branch
  first, then bump; PR mode as two steps; the hotfix redirect; `support/*`), the known bad states
  and how to get out of each, and how to rehearse a release on a throwaway repository.
- [`contributing/versioning.md`](contributing/versioning.md) — semver bumped explicitly, version
  groups, the python/docker/helm format split, why bump-my-version, and why `uv.lock` moves with the
  bump.
- [`contributing/shared-ci.md`](contributing/shared-ci.md) — why every repository's CI lives here,
  and how a change to it reaches them.
- [`contributing/release-workflows.md`](contributing/release-workflows.md) — how images reach GHCR,
  why the release workflows are dispatched by hand, how to check a workflow locally first.
- [`contributing/quality-gate.md`](contributing/quality-gate.md) — which classes of problem the gate
  looks for, why each tool is in `check` or standalone beside it, what the shipped configs commit
  every consumer to, and what was considered and not adopted.
- [`contributing/test-tiers.md`](contributing/test-tiers.md) — the unit / integration / clean-OS
  split and its fixtures.
- [`contributing/related-tests.md`](contributing/related-tests.md) — running only the unit tests a
  change can affect: the measured cost of the full gate, how a change maps to tests, the rule that
  anything unattributable runs everything and why a selector that selects too little is a silent
  pass, and what is deliberately not built yet.
- [`contributing/lease.md`](contributing/lease.md) — `lease run`: why the limit is set the way it is
  on each system, how a holder is known to be alive, what tells the exit codes apart, and how it
  lives beside the ledger.
- [`contributing/test-loop.md`](contributing/test-loop.md) — when to run how much: the three sizes
  of run, what makes a selection grow back into the whole suite, and what to read after each merge
  and each batch of work.
- [`contributing/imports.md`](contributing/imports.md) — the import graph: what `imports.report`
  measures, how `quality.imports-check` runs a repo's import-linter contracts, and why the rules are
  that tool's while the measurement is ours.
- [`contributing/file-discovery.md`](contributing/file-discovery.md) — which tools respect
  `.gitignore` and which are blind to it, why the shipped configs are include-shaped rather than
  carrying exclude lists, and who owns `.gitignore` itself.
- [`contributing/type-checking.md`](contributing/type-checking.md) — why the basedpyright profile is
  tiered rather than relaxed, why `invoke-stubs` exists and ships the way it does, every rule level
  that deviates from `recommended`, and what `failOnWarnings` demands of new code.
- [`contributing/type-checker-selection.md`](contributing/type-checker-selection.md) — why pyrefly
  replaces basedpyright and ty is kept ready: the measured comparison (speed, strictness, rule
  coverage, untyped libraries, inheritance, uv monorepos, language servers, what Ruff must cover)
  and what would reopen ty.
- [`contributing/modes-and-doctor.md`](contributing/modes-and-doctor.md) — the two ways a repo
  consumes repo-tasks (repo mode for a Python project, global for one without), why the mode is
  derived and not declared, and what `inv doctor` checks and why.
- [`contributing/javascript.md`](contributing/javascript.md) — the JavaScript half of the gate: why
  Biome and `tsc --checkJs`, why roots are declared in `repo-tasks.toml` and not found, where the
  tools live, what `biome-base.json` shares and what stays per root, and what is not in the gate.
- [`contributing/config-layering.md`](contributing/config-layering.md) — why ruff, dprint, Biome and
  pyrefly ship as bases in `.repo-tasks/` that a repo's own file extends, and the other four stay
  root copies; why a base is written for its own directory and named `*-base.*`; the three silent
  passes and what `inv doctor` asks each tool; `configs.migrate`; and what was rejected.
- [`contributing/which-command.md`](contributing/which-command.md) — one page: the five daily
  commands, then one command per job (one file changed, before a commit, a failing test, a setup
  that looks wrong, bumping repo-tasks, a release) and what each prints.
- [`contributing/task-list.md`](contributing/task-list.md) — `inv help`, the grouped task list that
  replaces reading `inv -l`: the daily commands, why the name, how a summary is cut from a
  docstring, how it finds a consumer's own namespace, and what invoke's own text cannot be made to
  say.
- [`contributing/consumer-sweep.md`](contributing/consumer-sweep.md) — who consumes this package,
  what a release changes for all of them, and the commands that walk each one forward after the
  shared tool manifest or a shipped config changes.

Organized by the question a reader arrives with, not by the plan that produced the content — a new
file is worth adding when a question has no home above, not per feature.

## Work that is not done yet

`plans/` — one file per idea or design, with a `status` in its frontmatter. Anything unfinished
belongs there and never as prose in the files above. Find it without opening files:

```shell
rg '^\s*[-*]?\s*\[DEFERRED:' plans/              # the backlog
rg '^\s*[-*]?\s*\[NEEDS CLARIFICATION:' plans/   # open questions
rg '^\s*[-*]?\s*\[UNVERIFIED:' plans/            # unproven claims
```

When a plan lands, its durable content moves into the files above and the plan is deleted;
`[DECISION:` and `[PITFALL:` tags in `contributing/` mark what came from where.
