---
status: superseded by contributing/type-checker-selection.md
updated: 2026-12-13
source_repo: personal/ataraxia
source_session: 68a986ad-1e2d-441a-90a7-f274f9225e03.jsonl
source_moment: 2026-12-13T00:20:00Z
source_plan: plans/2026-12-13-ux-pass-on-repo-tasks-the-backbone-of-the-python-repos.md
---

# Experiment: replace basedpyright with ty, the checker and the language server

## Context

The user, 2026-12-13, verbatim: "add an experiment to replace basedpyright with ty, including the
language server, to a repo tasks plan". An experiment, not a decision: repo-tasks ships basedpyright
as the type checker of the whole family (the canonical `pyrightconfig.json`, the `quality` gate's
type step, the editor setting each repo gets), and `ty` is Astral's type checker and language
server, from the makers of `ruff` and `uv`, which the family already uses.

What the current setup costs and does, so the experiment has a baseline (all in this repo's
`contributing/type-checking.md`, `contributing/file-discovery.md` and the python-floor plan):

- The canonical `pyrightconfig.json` is a strict profile ("all"-style, `failOnWarnings`, `reportAny`
  and the rest) plus an `include` list and `executionEnvironments` that treat tests under a looser
  profile. It is **copied, not extended**, because pyright's `extends` drops those two blocks
  (decided 2026-08-30).
- It has no additive exclude, an open upstream request.
- A version floor is carried per environment; the language server was probed with
  `plans/2026-08-29-python-floor-in-the-shipped-configs/lsp-floor-probe.py`, which can be reused.
- A consumer pyright tier and a subtree include are filed separately (2026-09-29).

## Open questions

- [NEEDS CLARIFICATION: what would make ty a win? Stated as measurable criteria before any run, so
  the result is not argued after: (1) it finds what basedpyright's strict profile finds on the same
  code, or what it misses is understood and acceptable; (2) the whole gate's type step is clearly
  faster, which matters most for the editor and for agents that run it many times; (3) the language
  server gives diagnostics, hover, go-to-definition and completion that an agent's LSP tool and an
  editor can use; (4) its configuration can express a per-environment strictness (tests looser than
  source) and an additive exclude, and **merges with a consumer's override** (the pass in
  `plans/2026-12-13-ux-pass-on-repo-tasks-the-backbone-of-the-python-repos.md`); (5) it is stable
  enough for a gate that fails a commit. Recommended: adopt only if 1 to 4 hold and 5 is judged on
  the release's own stability statement.]
- [UNVERIFIED: every statement about ty in this plan is from memory, with no source read. Its
  maturity (beta or stable), its rule set and strictness profiles, whether it has a `strict` mode at
  all, its config keys (a `ty.toml` or a `[tool.ty]` table and any per-path overrides), its
  Python-version and platform handling, its plugin or stub story (pydantic, `invoke-stubs`,
  `pytest`), its language-server feature coverage, and its licence. The first step reads the source,
  per the rule "clone it into the research library and read it".]
- [NEEDS CLARIFICATION: where does the experiment run? Recommended: in a throwaway branch of
  repo-tasks itself first (it type-checks its own `src` and `tests`), then against two consumers of
  different shape: agent-skills (scripts and tests, a small typed surface) and a large one with many
  modules (the game repo, which also relies on the stub package `invoke-stubs`). No change to any
  shipped config until the criteria are met.]
- [NEEDS CLARIFICATION: replace or choose? If ty wins, does repo-tasks switch every consumer, or
  keep both behind a `[type-checker]` setting in `repo-tasks.toml` (which fits the per-consumer
  override work) and let a repo pick? Recommended: a setting during the transition, one default
  after it.]

## Recommended direction

1. **Read first.** Clone ty's repository into the research library (`research-library`) and read its
   docs and its tests for the unverified items above, with the licence from the source (MIT or
   Apache is allowed; anything copyleft is out). Record what is found in
   `contributing/type-checking.md`'s successor, with dates.
2. **Run both, side by side, on the same code.** In a scratch branch, the same files under
   basedpyright (the canonical profile) and under ty at its strictest. Compare the diagnostics as
   sets: what only basedpyright reports, what only ty reports, and a sample of each read by a person
   to say which are real. Time both, cold and warm, on one and on a large tree.
3. **Probe the language server** with the existing LSP probe, adapted: initialize, open a file with
   a known error, wait for diagnostics, ask hover and definition on a symbol, and measure latency.
   Also try it through the editor and the agent's LSP tool, since "including the language server" is
   the user's condition.
4. **Check configuration against the repo-tasks model:** per-environment strictness, an additive
   exclude, the version floor, a merge with `repo-tasks.toml`, and what `configs.pull` would write.
5. **Decide against the criteria**, write the verdict and the numbers into this plan, and if it
   passes, plan the migration (the canonical config, the gate step, the editor settings, every
   consumer's suppressions, `# pyright: ignore` comments, which would need a ty equivalent) as its
   own plan. If it fails, record why, so nobody repeats it without a reason to.

Cost and reversibility: the experiment is read-only against the family until step 5, and
basedpyright stays the default throughout.

## Research library and sources (2026-12-13)

Clones, in `$RESEARCH_HOME/repos/` (grep these, not pages): `github.com--DetachHead--basedpyright`
(refreshed 2026-12-13, npm 1.40.2), `github.com--astral-sh--ruff` (**ty's source is here**, under
`crates/ty*`, with `ty_python_semantic` as the checker core and `ty_server` as the language server)
and `github.com--astral-sh--ty` (the thin distribution repo: `pyproject.toml`, docs, the issue
tracker). Saved pages in `$RESEARCH_HOME/pages/`: the basedpyright maintainer's post and Posit's
Positron comparison.

- **Verified from the clone:** ty is at 1.4.0 and classified
  `Development Status :: 5 - Production/Stable` in `github.com--astral-sh--ty/pyproject.toml`. That
  answers the maturity half of the unverified item below for its own claim; the stability of the
  rules is still unread.
- **basedpyright's maintainer put it in maintenance mode**, 2026-11-24, on
  <https://detachhead.codeberg.page/workproperly/blog/2026/11/24/the-state-of-python-type-checking-and-the-future-of-basedpyright/>:
  no new features, upstream pyright merges for the foreseeable future, simple bug fixes only. Their
  recommendation is **pyrefly, not ty**, because more of basedpyright's rules are covered by
  pyrefly, and ty lacks features they need; they disclose they are in contact with the pyrefly team.
  This is a first-party source and three weeks old, and it changes the question: the baseline is not
  moving.
- **Posit's "How we chose Positron's Python type checker"**, 2026-03-31
  (<https://opensource.posit.co/blog/2026-03-31_python-type-checkers/>): a credible but
  nine-month-old evaluation, and ty was pre-1.0 then. Treat it as history, not as the current
  comparison.
- Aggregator pages found (pydevtools, faun.dev, a personal blog, libhunt) were not saved: no
  identifiable author or method, so not credible enough to cite. Search for a dated, authored
  comparison again after ty 1.4 before the verdict.

## Added open questions

- [DECISION: Yes, per the user 2026-12-13: pyrefly is cloned into the research library and compared
  as a third candidate. (decided 2026-12-13)]
  - The question as it stood: does pyrefly join the comparison? The basedpyright maintainer
    recommends it over ty, and basedpyright being in maintenance mode makes "which successor" the
    real question, not only "ty or stay". Recommended: yes, as a third column in step 2, cloned into
    the library first. Not cloned yet, since the request named two tools.
- [DEFERRED: a pin on basedpyright's pyright base version and its merge cadence. Maintenance mode
  makes a stall plausible; check the commit log of the clone for the last upstream merge before the
  verdict.]

## Measured comparison, 2026-12-13

Run on this machine (Windows 11), each tool at its latest release: **basedpyright 1.40.2** (on
pyright 1.1.414), **ty 1.4.0**, **pyrefly 1.5.3**, **mypy 2.4.1**. repo-tasks' own venv still pins
basedpyright 1.39.10, so the gate is one release behind. Everything below was read-only against the
repos, with mypy's cache pointed at scratch. Single runs, so the timings are indicative, not
benchmarks. Raw output is in the session scratchpad, not kept. Clones used for source reading:
`github.com--astral-sh--ruff`, `--astral-sh--ty`, `--facebook--pyrefly`,
`--DetachHead--basedpyright`, `--python--typing`.

### Speed and diagnostics on this family's own code

Same scope per repo (the directories the basedpyright config's `include` names). basedpyright runs
the repo's real strict-ish `pyrightconfig.json`; the others run their defaults, so the counts show
what each reports unprompted, not a tuned gate.

| **Repo (Python lines)**               | **basedpyright** | **ty**             | **pyrefly**                        | **mypy**       |
| ------------------------------------- | ---------------- | ------------------ | ---------------------------------- | -------------- |
| **repo-tasks (12.4k)**                | 0 diag, 1.9 s    | 47 diag, 0.1–0.2 s | 73 diag, 0.2–0.3 s (reads pyright) | 2 diag, 1.7 s  |
| **power-user-linux-setup (24.6k)**    | 0 diag, 4.5 s    | 8 diag, 0.13 s     | 12 diag, 0.22 s                    | 13 diag, 2.1 s |
| **agent-skills (86k, tests + tasks)** | 0 diag, 2.8 s    | 3 diag, 0.24 s     | 3 diag, 1.2 s                      | 4 diag, 4.9 s  |

- **Speed is real and large**: ty is 10–20× faster than basedpyright here, pyrefly 5–10×. On a
  12k-line repo that is 2 s against 0.15 s, which matters for an editor and for an agent that runs
  the gate repeatedly, less for a single CI run.
- **The same diagnostics are behind most counts.** repo-tasks' 47 (ty) and 73 (pyrefly) are almost
  all `missing-attribute` on mock-call sites in tests (`c.run.assert_called_once_with`,
  `.call_args_list`), the very sites that carry 64 `# pyright: ignore[reportAttributeAccessIssue]`
  comments today (84 pyright ignores in total). So switching does not find new bugs there. It needs
  the same suppressions in the new tool's syntax: **neither ty nor pyrefly honours
  `#
  pyright: ignore`** (0 of the flagged lines were suppressed by it).
- **ty found two real behaviour differences in `src`**: it refuses `callable.__name__` on a plain
  `Callable` (`requirements.py:60,93`), which pyright allows and which ty's own FAQ calls
  deliberate. The rest of what ty flagged in `agent-skills/skills/` (outside the pyright `include`)
  looked like real findings, for example a `stream.reconfigure` call on `object`, but that tree is
  not gated today and was not triaged.
- **pyrefly imports `pyrightconfig.json` when no config of its own exists.** That made it report
  5,176 errors on agent-skills, 5,173 of them `explicit-any-use` from `reportAny: error`, against 3
  once forced to `--preset default`. A zero-config run in a directory with no pyright config prints
  `using preset basic` and, in the probe below, reported **0 errors on code with 8 genuine type
  errors**. Both defaults are surprising; neither is wrong, but a migration has to pick a preset
  deliberately.

### Strictness

- **basedpyright (current config)**: `recommended` plus about 16 rules raised to error: `reportAny`,
  `reportUnreachable`, the `reportUnused*` family, `reportUnnecessary*`, `reportMatchNotExhaustive`,
  `reportImplicitOverride` (via recommended), ignore-comment hygiene.
- **ty**: default mode is already stricter than mypy/pyright defaults on inference (it checks bodies
  of unannotated functions, has no `strictListInference` switch, infers from every assignment).
  `--error all` on repo-tasks: 90 diagnostics, of which 28 `truthiness-test-of-none-union`
  (opinionated), 6 `unsound-assignment`, 4 `unsound-return`, 3 `missing-override-decorator` (the
  same 3 sites as `reportImplicitOverride` ignores), 2 `disjoint-cast`. ty has **no rule for `Any`
  use, unused imports/variables/functions, or non-exhaustive `match`** (grep of
  `docs/reference/rules.md`), and its FAQ points unused-name and missing-annotation checks at Ruff
  (`F401`, `F841`, `ARG`, `ANN`). That is workable here, since ruff is already in the gate, but it
  means the type step stops being the one place those live. ty does cover ignore-comment hygiene:
  `blanket-ignore-comment`, `unknown-rule-in-ignore-comment`, `unused-ignore-comment` (default
  `warn`, so it takes the place of `reportUnnecessaryTypeIgnoreComment`) and `unused-coroutine`.
  `unused-ignore-comment` was found by name in `rules.md`, not exercised.
- **pyrefly**: has the `Any` family (`explicit-any-use`, `implicit-any-parameter`,
  `implicit-any-lambda`, `implicit-any-empty-container`, `no-any-return`), `import-cycle`,
  `ignore-without-code`, `bad-match`, and a `strict` preset. On repo-tasks `--preset strict` gives
  1,059 `implicit-any-parameter` (tests mostly, fixed by a per-path sub-config) plus the same 67
  `missing-attribute`. It is the closer match to the current `reportAny`/`reportUnknown*` posture.
- **mypy**: default 2 diagnostics on repo-tasks and `--strict` 1,029, mostly `no-untyped-def` in
  tests. Strictness is a bundle whose members change between releases (pyrefly's own comparison page
  says the same of all three tools' `strict`).
- **Conformance** (`python/typing` results, in the clone, automated column, 146 files): pyrefly
  1.5.0 **145**, zuban 0.10.2 144, pyright 1.1.414 **137**, ty **1.0.0** 137, mypy 2.4.0 83. The ty
  row is one release line behind what was run above, and the suite measures spec conformance, not
  usefulness on real code. Read it as: no candidate is spec-weak, mypy is far behind.

### Third-party libraries with poor or no typing

Probe: a scratch venv with `requests`, `PyYAML`, `tabulate`, `docopt` and one file with 6 reveals
and 8 deliberate misuses (wrong attribute, wrong assignment, wrong arguments).

| **Tool**         | **Stubs for untyped libs**                                    | **Missing stubs, signalled?**                                  | **Misuses caught, no `types-*`** | **With `types-*` installed** |
| ---------------- | ------------------------------------------------------------- | -------------------------------------------------------------- | -------------------------------- | ---------------------------- |
| **basedpyright** | Bundles typeshed's third-party stubs                          | Yes: `reportMissingTypeStubs` warning for `docopt`             | all 8                            | not needed                   |
| **pyrefly**      | Bundles them too (`tabulate` resolved to `str`)               | **No** for `docopt`; reveals `Unknown`, no diagnostic          | all 8 (`--preset default`)       | not needed                   |
| **ty**           | **None bundled**; uses `types-*` installed in the environment | **No**: `yaml`, `tabulate`, `docopt` become `Unknown` silently | 4 of 8 (from `requests` source)  | all 8 (14 incl. reveals)     |
| **mypy**         | None bundled; asks you to install `types-*`                   | **Yes**: `import-untyped` error with the exact pip hint        | 4 of 8, plus 3 import errors     | all 8                        |

- **ty's third-party story is the biggest usability gap found.** A library without inline types and
  without an installed stub package silently becomes `Unknown`, and the checks on it quietly do
  nothing. Nothing in the run said so. Installing `types-requests`, `types-PyYAML`, `types-tabulate`
  and `types-docopt` fixed it completely, and ty finds them on its own, so the fix is a
  dev-dependency list, not a config. For the family that means each consumer's dev group carries the
  `types-*` packages it needs, and `repo-tasks` would have to own that list or the reminder. ty's
  docs say the same ("you install those stubs separately").
- basedpyright and pyrefly are the forgiving ones, which is the main thing basedpyright's bundled
  stubs buy, and the thing to give up knowingly.
- mypy is the loudest and the most honest: it tells you exactly which stub package to install.
- Also noted: ty has `analysis.replace-imports-with-any` and `allowed-unresolved-imports` for a
  library that stays untyped; pyrefly has `replace-untyped-imports-with-any`. Not exercised.

### Ease of use, from config and docs (not yet from daily use)

- **ty**: config in `pyproject.toml` `[tool.ty]` or `ty.toml`, one rule table, per-path
  `[[tool.ty.overrides]]` with `include`/`exclude` (this covers "tests looser than source"), a
  `baseline` in preview, `--python` for the interpreter, and uv-workspace awareness. A `src.exclude`
  **adds to** the default excludes (measured: with `exclude = ["gen"]`, `dist/` stayed excluded),
  which is the additive exclude pyright lacks (pyright#10795). Severities are `ignore|warn|error`
  only.
- **pyrefly**: `pyrefly.toml` or `[tool.pyrefly]`, presets (`basic`, `default`, `strict`, `legacy`),
  per-path `[[sub-config]]` including a per-path preset (1.5.0), `--extend-project-excludes` (1.5.0,
  additive), `baseline`, `pyrefly init` migrating a mypy or pyright config, and `pyrefly infer` to
  add annotations. It is still pre-1.6 and moving fast: 1.6.0-dev in the clone.
- **basedpyright**: unchanged baseline: `pyrightconfig.json`, `executionEnvironments`, mature
  baseline, the only one of the four with a per-rule severity ladder that this family already tuned.
- **Licence**: ty, pyrefly and basedpyright are all MIT (ty's source lives in ruff's MIT tree).
- **Not measured**: editor behaviour in a real editor, peak memory, and the 10M-line `ataraxia`
  tree, whose layout was not inspected, so the large-repo claim above rests on agent-skills at 86k
  lines. The language server and a uv monorepo were measured later; see the sections below.

### Inheritance and override, the repo-tasks tension (measured 2026-12-13)

The tension: one shipped profile, per-consumer deltas (extra trees, unchecked trees, a rule or two,
the Python floor), and today a copy that cannot be edited locally because `configs.pull` rewrites
it. `contributing/file-discovery.md` records why pyright's `extends` failed (paths resolve against
the base, `include` and `executionEnvironments` not inherited, silent-green). Scratch projects with
a base in a "package" directory and a consumer beside it, run with `pyrefly dump-config` and
`ty check`.

| **Question**                            | **pyrefly 1.5.3**                                       | **ty 1.4.0**                                                                                                 |
| --------------------------------------- | ------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------ |
| **Config inheritance**                  | `extends = "<path>"` (since 1.4.0)                      | **none** (no `extends` in the source)                                                                        |
| **Scalars and tables**                  | child overrides; tables merge by key (`[errors]` works) | user-level file merged under project; project wins                                                           |
| **Lists** (includes, per-path tiers)    | **child replaces**                                      | user-level and project **concatenate**, project last                                                         |
| **Relative paths in the base**          | resolve against the **base's** directory                | resolve against the project root                                                                             |
| **Broken or missing base**              | fatal, exit 1, message names the path                   | n/a                                                                                                          |
| **Explicit config file**                | `-c`: that file only                                    | `--config-file`, `TY_CONFIG_FILE`, editor `configurationFile`: **replace** every discovered config, no merge |
| **Python floor from `requires-python`** | **no** (a 3.12-only syntax passed under `>=3.11`)       | **yes**, with no config (flagged under `>=3.11`)                                                             |
| **Respects `.gitignore`**               | yes (`use-ignore-files`)                                | yes (`respect-ignore-files`)                                                                                 |
| **Include-shaped file selection**       | `project-includes`                                      | `src.include`                                                                                                |

- **pyrefly `extends` works, with the pyright traps still in it.** A child that only says
  `extends =
  "../pkg/base.toml"` **checks zero files and exits green**, because the base's
  `project-includes` resolve inside the package directory. A child that sets its own
  `project-includes` fixes that, but the base's `[[sub-config]]` tests tier **did not apply** to the
  consumer's `tests/` (also not with `matches = "**/tests/**"`), because `matches` also resolves
  against the base's directory. A child that declares any `[[sub-config]]` replaces the base's list,
  so the tests tier is lost the same way. With the base file **in the same directory as the child**,
  everything inherited: includes, tiers, `[errors]` and `python-version`.
- **ty's only merge is the user-level file** (`%APPDATA%\ty\ty.toml` on Windows,
  `$XDG_CONFIG_HOME/ty/ty.toml` elsewhere). It does what pyright cannot: arrays concatenate, so
  `src.include`, `src.exclude` and `[[overrides]]` from a shared file **add** to a project's rather
  than replace them, and an `extra-include` is a plain project-level append. But it is per machine,
  so CI, a fresh clone and any agent without that file get default ty, which defeats a gate reaching
  every consumer through a pinned dependency. It suits editors, not the gate.
- **Migration is mechanical for both**: on a scratch copy of repo-tasks, `ty check --add-ignore`
  added 47 `# ty: ignore[...]` comments and the next run was clean; `pyrefly suppress` added 68 and
  reported `0 errors (68 suppressed)`. Neither honours the 84 `# pyright: ignore` comments, which
  would be deleted and re-derived rather than translated one by one.

Sketch of the two integrations (not a decision, to be filed as its own plan once the other probes
are in):

- **pyrefly**: `configs.pull` writes a byte-identical `pyrefly-base.toml` **beside** the consumer's
  `pyrefly.toml`, and the consumer owns that second file: `extends = "pyrefly-base.toml"`, its own
  `project-includes` (so `configs.check-include` keeps its job), local `[errors]` overrides, and
  nothing derived by regex. This gives the first consumer-editable override the family has had. The
  cost is two files, a consumer restating the tests tier if it adds a `[[sub-config]]`, and a
  derived `python-version` still being needed.
- **ty**: no native route. `configs.pull` would generate one complete `ty.toml` by merging the
  shipped base with `repo-tasks.toml` deltas as TOML (not regex line edits), committed and
  drift-checked like today. Gains: the Python floor needs no derived line, `src.include` exists, and
  `unused-ignore-comment` replaces `reportUnnecessaryTypeIgnoreComment`. A user-level `ty.toml`
  carrying the family profile could additionally be deployed to dev machines through the
  machine-setup repos, for editors only.

### Rule coverage matrix (measured with snippets, 2026-12-13)

One violating and one clean snippet per rule, each basedpyright rule confirmed as the only error
first. ruff 0.17.7 with `--select ALL --preview`. pyrefly's installed 1.5.3 lacks several error
kinds its newer docs and the clone describe (`property-type-mismatch`, `import-cycle`,
`ignore-without-code`, `redundant-type-check`, `untyped-import-no-stubs`), which therefore could not
be measured.

| **basedpyright rule**                                   | **ty**                                                            | **pyrefly 1.5.3**                                                 | **Ruff**                         |
| ------------------------------------------------------- | ----------------------------------------------------------------- | ----------------------------------------------------------------- | -------------------------------- |
| **reportAny**                                           | -                                                                 | `explicit-any-use` (`all` or explicit)                            | -                                |
| **reportUnreachable**                                   | `redundant-condition-strict` (dead `elif` only)                   | `unreachable` (after `return` only)                               | -                                |
| **reportIgnoreCommentWithoutRule**                      | `blanket-ignore-comment` (bare `# ty: ignore` only)               | none in 1.5.3                                                     | PGH003 (`# type:`, `# pyright:`) |
| **reportUnnecessaryTypeIgnoreComment**                  | `unused-ignore-comment`, `unused-type-ignore-comment` (warn)      | `unused-ignore`, `unused-type-ignore`                             | RUF100 (noqa only)               |
| **reportUnusedImport / Variable**                       | -                                                                 | `unused-import`, `unused-variable` (explicit)                     | F401, F841                       |
| **reportUnusedFunction / Class**                        | -                                                                 | -                                                                 | **-**                            |
| **reportUnusedCoroutine**                               | `unused-coroutine`                                                | `unused-coroutine`                                                | -                                |
| **reportUnnecessaryIsInstance / Comparison / Contains** | `redundant-condition-strict` (inside `if` only)                   | `incompatible-comparison` (`==` only)                             | -                                |
| **reportUnnecessaryCast**                               | `redundant-cast`                                                  | `redundant-cast`                                                  | -                                |
| **reportMatchNotExhaustive**                            | - (tracked, ty#1060)                                              | `non-exhaustive-match`                                            | -                                |
| **reportRedeclaration**                                 | -                                                                 | `redefinition` (variables only)                                   | F811                             |
| **reportPropertyTypeMismatch**                          | - (tracked, ty#3633)                                              | none in 1.5.3                                                     | -                                |
| **reportImportCycles**                                  | - (tracked, ty#3647; a real a↔b cycle passed `--error all`)       | none in 1.5.3 (cycle passed); `import-cycle` arrives in **1.6.0** | -                                |
| **reportMissingTypeArgument**                           | `missing-type-argument`                                           | `implicit-any-type-argument` (strict)                             | -                                |
| **reportImplicitOverride**                              | `missing-override-decorator`                                      | `missing-override-decorator` (strict)                             | -                                |
| **reportMissingParameterType / UnknownParameterType**   | -                                                                 | `implicit-any-parameter` (strict)                                 | ANN001, ANN002, ANN003           |
| **reportUnknownVariable / Member / ArgumentType**       | -                                                                 | partial, did not fire on `list[Unknown]`                          | -                                |
| **reportPrivateUsage**                                  | -                                                                 | `protected-access`                                                | SLF001                           |
| **reportMissingTypeStubs**                              | - (tracked, ty#3638)                                              | none (see imports below)                                          | -                                |
| **reportDeprecated**                                    | `deprecated`                                                      | `deprecated`                                                      | -                                |
| **reportIncompatibleMethod / VariableOverride**         | `incompatible-method-override`, `incompatible-attribute-override` | `bad-override`                                                    | -                                |
| **reportOptionalMemberAccess**                          | `missing-union-attribute`                                         | `missing-attribute`                                               | -                                |
| **reportPossiblyUnbound**                               | `possibly-unresolved-reference` (off by default)                  | `unbound-name`                                                    | -                                |
| **reportTypedDictNotRequiredAccess**                    | - (tracked, ty#2810)                                              | `not-required-key-access`                                         | -                                |
| **reportUnusedExpression**                              | -                                                                 | -                                                                 | B015, B018                       |
| **reportExplicitAny**                                   | -                                                                 | `explicit-any`                                                    | ANN401                           |

- **Nobody else flags** (in the released versions): unused function and unused class, import cycles,
  property type mismatch, the `reportUnknown*` family on partially-unknown values, and
  `reportMissingTypeStubs`. ty's own migration table agrees and lists most as tracked issues.
  **Import cycles, rechecked 2026-12-13:** ty has no such rule (its migration table says "None yet,
  tracked in #3647"; a two-module cycle passed `--error all`). What ty does have is
  `cyclic-class-definition` and `cyclic-type-alias-definition`, which are about a class or alias
  defined in terms of itself, not about imports. pyrefly's source docs describe an `import-cycle`
  error kind **since 1.6.0** (default severity `ignore`, "matches basedpyright's
  `reportImportCycles`", counts imports inside functions and under `TYPE_CHECKING`); the installed
  1.5.3 rejects it and passed the same cycle.
- **Only pyrefly covers**: `reportAny`, `reportMatchNotExhaustive`,
  `reportTypedDictNotRequiredAccess`.
- **Per-directory strictness works in all three** (tests relaxed, a real return-type bug still
  reported there). basedpyright can relax any diagnostic rule per `executionEnvironments` root but
  not `typeCheckingMode` or `failOnWarnings`; ty's `[[overrides]]` cover its rules, and it has no
  Unknown, Any or untyped-parameter rules to relax; pyrefly's `[[sub-config]]` applies the first
  matching one that sets `errors`, and cannot change the file list, environment or Python version.
- **Warnings and exit codes**: basedpyright exits 0 on warnings in `standard` and 1 in `recommended`
  or with `failOnWarnings`; **ty exits 1 on warnings by default** (`--exit-zero-on-warning` to
  change it), which is the family's `failOnWarnings: true` for free; pyrefly exits 0 on warnings and
  needs `--min-severity warn` to fail on them.
- **Ignore comments are not portable.** Only a bare `# type: ignore` is honoured by all three. ty
  does **not** honour a coded `# type: ignore[x]` (only `# type: ignore[ty:rule]`) and ignores
  `# pyright: ignore`; pyrefly honours any `# type: ignore[...]` and, with `--permissive-ignores` or
  `--enabled-ignores type,pyrefly,pyright,...`, `# pyright:` too, but never reports an unused
  `# pyright:` comment; basedpyright ignores `# type: ignore` altogether unless
  `enableTypeIgnoreComments` is set.

### What Ruff must now cover, and what it no longer needs to (measured 2026-12-13)

Source of the mapping: ty's own `docs/coming-from-mypy-or-pyright.md`, checked against runs. Ruff
0.17.7 with `--isolated --preview`, on `src`/`tasks` and on `tests` separately, three repos.

- **Already selected in the shipped `ruff.toml` and still needed, nothing to drop:** `F401` and
  `F841` (ty and pyrefly's default have no unused import or variable rule), `F811`, `F403`, `F5xx`
  and `F631`, `B006`/`B008`/`B015`/`B018`/`B025`, `PGH003` (bare `# type:` and `# pyright:` ignores;
  ty's `blanket-ignore-comment` only covers bare `# ty:`), `RUF100`, and `F822`/`PLE0604`/`PLE0605`.
- **Overlap that is harmless and not worth removing:** `F821` against ty's `unresolved-reference`,
  `E9` against ty's `invalid-syntax`, and `F811` against pyrefly's `redefinition`. Ruff runs without
  the environment, in milliseconds, so keeping it costs nothing and removing it saves nothing.
- **Missing from the shipped config, to add if basedpyright leaves** (each is what ty's own doc says
  covers the pyright rule that ty lacks): `ANN001`, `ANN002`, `ANN003` (parameter annotations, the
  `reportMissingParameterType` family), `ANN401` (explicit `Any` in a signature, function
  annotations only), `SLF001` (`reportPrivateUsage`), `N804`/`N805` (`reportSelfClsParameterName`),
  `W605` (`reportInvalidStringEscapeSequence`), `PYI024` and `PYI033` (named tuple and type
  comments; `PYI033` on `.py` needs preview). **Measured cost: 0 hits in `src`/`tasks` in all three
  repos.** In `tests`, `ANN001` 1,055 / 815 / 1,884 and `SLF001` 185 / 339 / 168 (repo-tasks,
  power-user-linux-setup, agent-skills), so a `per-file-ignores` for `tests/**` is the same tier
  boundary as today's `executionEnvironments[root=tests]`.
- **Not to add:** the whole `ANN` family. `ANN201`/`ANN202` (missing return annotation) is 89 + 1
  hits in repo-tasks `src` alone and 114 + 2 in power-user-linux-setup `tasks`, because basedpyright
  only ever required parameter annotations and inferred returns; adding it is a new policy, not a
  replacement. Also not `ARG` (`reportUnusedParameter` is `hint` today) and not `ISC`
  (`reportImplicitStringConcatenation` is off).
- **Nobody covers once basedpyright is gone, and Ruff cannot:** unused class and function, import
  cycles (ty#3647), property type mismatch (ty#3633), `reportMissingTypeStubs` (ty#3638, see below),
  and the `reportUnknown*` family. With ty alone, `reportAny`, match exhaustiveness (ty#1060) and
  not-required TypedDict access (ty#2810) join that list; pyrefly covers those three. Possible homes
  for the gaps (an import-cycle or dead-code tool, a repo-tasks check) are not evaluated.

### Third-party typing, wider probe and the levers (measured 2026-12-13)

Fourteen cases in a scratch venv, each with correct use and deliberate misuse, with and without the
`types-*` package. Cells are misuses caught out of the total.

| **Case**                                                             | **basedpyright**        | **ty**          | **pyrefly**     | **mypy**    |
| -------------------------------------------------------------------- | ----------------------- | --------------- | --------------- | ----------- |
| **No types, no stubs anywhere** (`retrying`)                         | 2/4, warns              | 2/4, silent     | **4/4**, silent | 0/4, errors |
| **No inline types, `types-*` exists, not bundled** (`humanfriendly`) | 2/4, warns              | 1/4, silent     | 1/4, silent     | 0/4, errors |
| **Same, after installing `types-*`**                                 | 4/4                     | 4/4             | 4/4             | 4/4         |
| **Typeshed stubs bundled** (`xmltodict`)                             | 4/4                     | **1/4**, silent | 4/4             | 0/4, errors |
| **Module-level `__getattr__`** (`toolz`)                             | 1/4, warns              | 0/4, silent     | 1/4             | 0/4         |
| **`py.typed`, partly annotated** (`pyfiglet`)                        | 5/5                     | 4/5             | 5/5             | 4/5         |
| **`py.typed`, class `__getattr__`** (`tinydb`)                       | 2/4                     | 0/4             | 2/4             | 0/4         |
| **Compiled, stubs in another package** (`lxml`)                      | 0/4, hints `lxml-stubs` | 0/4, error      | 0/4, **silent** | 0/4, hint   |
| **Dynamic: `attrs`, `peewee`, `bs4`**                                | all caught              | all caught      | all caught      | all caught  |
| **Dynamic: `pydantic` v2**                                           | 5/5                     | 3/5             | 3/5             | 5/5         |
| **Dynamic: `sqlalchemy` 2.x**                                        | 3/4                     | 3/4             | 3/4             | 3/4         |

- **ty does not infer return types from unannotated code in installed packages; it gives
  `Unknown`.** basedpyright and pyrefly infer. That is the single cause of most of ty's gaps above.
- **Missing versus untyped import diagnostics:**

  | **Situation**                           | **basedpyright**                         | **ty**                   | **pyrefly**                          | **mypy**                |
  | --------------------------------------- | ---------------------------------------- | ------------------------ | ------------------------------------ | ----------------------- |
  | **Installed, untyped, no stubs**        | warning `reportMissingTypeStubs`         | **silent**               | **silent**                           | error `import-untyped`  |
  | **Not installed**                       | error `reportMissingImports`             | error `import-not-found` | error `missing-import`               | error                   |
  | **Stubs bundled, source not installed** | error `reportMissingModuleSource`        | same as not installed    | error `missing-source-for-stubs`     | `import-untyped` + hint |
  | **Which `types-*` to install**          | names `<pkg>-stubs` for 3 hardcoded libs | never                    | only with a config file, full output | always, exact name      |

- **Levers, per tool** (measured working config):

  | **Want**                         | **basedpyright**                                   | **ty**                                                               | **pyrefly**                                     |
  | -------------------------------- | -------------------------------------------------- | -------------------------------------------------------------------- | ----------------------------------------------- |
  | **One library becomes `Any`**    | **none** (`allowedUntypedLibraries` only silences) | `[analysis] replace-imports-with-any = ["pkg", "x.**"]`              | `replace-untyped-imports-with-any = ["pkg"]`    |
  | **Silence an unresolved import** | `reportMissingImports` per environment             | `allowed-unresolved-imports = [...]`                                 | `ignore-missing-imports = [...]`                |
  | **Per directory**                | severity overrides only in `executionEnvironments` | `[[overrides]]` with `[overrides.analysis]`                          | `[[sub-config]]` with the same keys             |
  | **Local stub**                   | `typings/<pkg>/` picked up automatically           | `environment.extra-paths = ["stubs"]` (`typings/` **not** picked up) | `search-path = ["stubs"]`, `typings/` picked up |
  | **Inline suppression**           | `# pyright: ignore[rule]`                          | `# ty: ignore[rule]`, bare `# type: ignore`                          | `# pyrefly: ignore[rule]`, `# type: ignore[*]`  |

- **Net for the third-party question:** pyrefly is the most forgiving (inference through untyped
  code, bundled stubs, per-library Any), basedpyright the most informative about _why_ a type is
  missing, ty the least tolerant: it needs the `types-*` list installed and says nothing when it
  isn't. mypy is the only tool that always names the package to install.

### A uv monorepo (measured 2026-12-13)

A scratch workspace with three members (`requires-python` `>=3.11`, `>=3.13`, `>=3.14`), one shared
`.venv` from `uv sync`, editable installs, a deliberate error in one member, and a 3.12-only and a
3.14-only syntax sample in each.

| **Question**                                         | **basedpyright**                                            | **ty**                                                                              | **pyrefly**                                                                                                         |
| ---------------------------------------------------- | ----------------------------------------------------------- | ----------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| **From the root, no config**                         | all files, cross-member imports resolve                     | all files, cross-member imports resolve                                             | resolves, but preset `basic` hides everything                                                                       |
| **From a member directory, no config**               | **fails** (no `./.venv`), works with `--pythonpath`         | **fails** (no walk-up), works with `--python`                                       | finds the root `.venv` by walking up                                                                                |
| **Python version per member, one run**               | **yes**, `executionEnvironments` per member root            | **no**: root `requires-python` only (member versions only when run from the member) | **no**: `python-version` not allowed in a sub-config; only per-member configs via `pyrefly check <member> <member>` |
| **Reads `requires-python`**                          | no                                                          | yes (root project only)                                                             | **no**                                                                                                              |
| **Root config plus member config**                   | root config found from a member; member used when run there | nearest wins, **no merge**; root ignores member configs                             | nearest wins, no merge; member configs ignored from root                                                            |
| **Namespace-package confusion, no editable install** | yes (`import core` is the directory)                        | yes (`missing-module-member`, misleading)                                           | no, a clean `missing-import`                                                                                        |
| **Multi-root language server**                       | supported, one service per workspace root                   | no statement found in the docs                                                      | one server per window, per-folder checking                                                                          |

- **ty in a uv monorepo is good at the root and weak per member**: with the root `.venv` and
  editable installs it checks every member and cross-member imports with no config, but it cannot
  express a Python floor per member in one run (a member declaring `>=3.13` is checked as the root's
  `>=3.11` and wrongly flagged), and it does not find the root venv from inside a member.
- basedpyright is the only one that gets per-member Python versions from one config.

### Language server

Measured with a stdlib LSP client over stdio (`lsp_probe.py`, not kept), basedpyright 1.40.2, ty
1.4.0, pyrefly 1.5.3, all launched through `uvx`. A small project with three planted errors, then
`agent-skills`' 7,900-line `plans.py` with that repo's venv. Each answer was checked against the
expected symbol (definition on the `def` line, references and rename against a grep, completion
containing the attribute).

| **Measure**                                   | **basedpyright**    | **ty**                                                       | **pyrefly**                                      |
| --------------------------------------------- | ------------------- | ------------------------------------------------------------ | ------------------------------------------------ |
| **Capabilities advertised**                   | full set, push only | full set plus pull diagnostics, type and folding hierarchies | full set, push only                              |
| **First diagnostics, small, cold**            | 343 ms              | **22 ms**                                                    | 95 ms                                            |
| **First diagnostics, 7,900-line file**        | 1,753 ms            | **94 ms**                                                    | 288 ms                                           |
| **Diagnostic update after an edit, big file** | 2,546 ms            | **43 ms**                                                    | 192 ms                                           |
| **Completion, big file**                      | 544 ms              | 2 ms                                                         | 1 ms                                             |
| **References, big file**                      | 227 ms              | 10 ms                                                        | 2 ms                                             |
| **Hover**                                     | 2–6 ms              | 0–1 ms                                                       | **135–139 ms** (first call)                      |
| **Server memory, small / big**                | 223 MB / 376–680 MB | **32 MB / 120 MB**                                           | 40 MB / 349–412 MB                               |
| **CPU time, small / big**                     | 1.6 s / 11.6 s      | **0.03 s / 0.5 s**                                           | 0.2 s / 2.2 s                                    |
| **Every request answered correctly**          | yes                 | yes (one edge case below)                                    | yes                                              |
| **Two workspace folders, one file each**      | correct             | correct                                                      | correct                                          |
| **CLI and server agree on a diagnostic set**  | yes                 | yes                                                          | yes, **and both report 0 errors with no config** |

- **All three are fully usable as editor servers.** ty is the lightest and fastest by a wide margin;
  basedpyright is the slowest and heaviest (about 10× ty on a large file, and a node process).
- **ty edge case**: completion with the cursor right after the dot and an identifier already after
  it (`v.|age`) returned 0 items; at the end of the identifier or on a bare `v.` it worked.
- **pyrefly with no config reports 0 errors in the editor too**, so the IDE and the CLI agree, but a
  user setting (`typeCheckingMode`) can make the IDE show errors the CLI does not, for files with no
  pyrefly config.
- **basedpyright's server checks any open file even outside the config's `include`**: plans.py gave
  472 diagnostics in the editor that the CI profile never sees. Editor settings are ignored when a
  config file exists, for all three tools in different ways.
- **No cache or config file was written** into the read-only repo by any server (`git status`
  identical before and after).
- **Editors**: VS Code has an official extension for each. PyCharm uses its LSP tools page for all
  three. Neovim and Zed work for all three (ty is bundled with Zed). **Helix documents basedpyright
  and pyrefly but not ty.** pyrefly documents a **Claude Code plugin** (`pyrefly-lsp` from its
  marketplace) that runs `pyrefly lsp` for `.py` and `.pyi`; not installed or tested here, and no
  equivalent was found for the other two.
- **TSP** (the type-server protocol): basedpyright's `type-server.md` says it is unsupported.
  Whether ty or pyrefly implement it was not checked.
- **invoke-stubs, the family's partial stub package**: all three resolve it identically. A `@task`
  function is `Task[(c: Context, flag: bool = False) -> None]`, `c.run(...)` is `Result` with
  `.stdout: str`, `Collection.collections` is `Lexicon[Collection]`, and a wrong `run` argument and
  an unknown attribute on a task are caught by each. So the stub package is not a reason to prefer
  either tool.

### What this suggests, not yet a decision

- On raw usefulness on this family's code the three candidates **find the same real issues**; the
  difference is how the strict profile is carried and how third-party libraries are handled.
- **pyrefly** is the closest match to the current profile: the `Any` family, exhaustive match,
  per-path sub-configs, bundled stubs, inference through untyped libraries, native `extends`. Its
  gaps are Python-version handling (never reads `requires-python`; not settable per path), a `basic`
  default that hides errors, error kinds missing in the installed release, and youth.
- **ty** wins on speed, `requires-python`, additive `src.exclude`, `src.include`, exit-1-on-warnings
  by default and uv cohesion, and loses on rule coverage (no `Any`, match exhaustiveness,
  not-required keys, unknown-type family), on silent `Unknown` for every untyped or stub-less
  library, on coded `# type: ignore`, and on having no inheritance at all. A ty gate leans on Ruff
  for the rows above and on a `types-*` list in every dev group.
- **basedpyright in maintenance mode** is the only tool with a per-member Python version in one run,
  per-environment severities, and the whole current profile; the cost of staying is no new features
  and a pyright base that is one upstream merge behind at the maintainer's discretion.
- **mypy** is not a contender for the editor role, but its explicit missing-stubs errors are worth
  borrowing as a rule: whichever tool is chosen, a stub-less import has to be surfaced, which a ty
  gate would need from elsewhere (a repo-tasks check).
- **Language server**: all three are fine; ty is 10× lighter and faster than basedpyright and
  pyrefly sits between, so the editor does not decide this.
- Next: the integration plan (filed separately) and the throwaway-branch experiment (step 2) for the
  finalists with the 84 suppressions regenerated.

## Migrated to

- **The measured comparison, all its subsections, the sources, the versions run and the rejected
  options** → `contributing/type-checker-selection.md`, with the decision and the two points that
  decided it. The "What this suggests" section became its decision and "What ty is better at".
- **The design for repo-tasks** (the pyrefly layout, the ty alternative, Ruff additions, suppression
  migration, rollout) → `plans/2026-12-13-type-checker-integration-in-repo-tasks.md`.
- **What would reopen ty** (the five tracked gaps, as checkable conditions) →
  `plans/2026-12-13-revisit-ty-as-the-type-checker-when-it-matures.md`, and the vault verdict note
  `30-resources/python-type-checkers.md`.
- **Not migrated:** the original experiment steps and criteria (superseded by the decision), the
  `[UNVERIFIED:]` statements about ty from memory (all replaced by measured ones), the aggregator
  pages that were not used, and the progress log (git history keeps it). The LSP, rule-matrix,
  library and monorepo probe scripts were scratch files and were not kept.

## Progress

- 2026-12-13: filed with the user's words and the baseline. Nothing run; nothing about ty read yet.
- 2026-12-13: cloned the sources into the research library and found the maintenance-mode
  announcement (above). Step 1 of the direction is half done: the repos are in, the reading is not.
- 2026-12-13: pyrefly and `python/typing` cloned; all four checkers (latest releases) run on
  repo-tasks, power-user-linux-setup and agent-skills, plus a third-party-typing probe. Results in
  "Measured comparison". Not done: the language-server probe, a translation of the 84 suppressions,
  a monorepo run.
- 2026-12-13: inheritance, rule-coverage matrix, wider third-party probe and a uv monorepo run
  recorded, plus the Ruff audit (what Ruff must now cover, what it need not). Language-server report
  still pending, and the integration plan not yet filed.
