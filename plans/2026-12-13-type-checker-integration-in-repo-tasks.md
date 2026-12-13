---
status: landed
updated: 2026-12-13
---

# Type-checker integration in repo-tasks: pyrefly in place of basedpyright

## Context

basedpyright's maintainer put it in maintenance mode on 2026-11-24, so the family needs a successor.
Every measurement behind this plan is in `contributing/type-checker-selection.md`: rule coverage,
speed, third-party typing, uv monorepos, the language server, inheritance, the Ruff audit. That doc
is the evidence; this plan is the design for repo-tasks and, through it, every consumer. Reopening
ty is `plans/2026-12-13-revisit-ty-as-the-type-checker-when-it-matures.md`.

What repo-tasks owns today, so the change list is concrete:

- `src/repo_tasks/configs/pyrightconfig.json`, shipped by `configs.pull` byte-identical but for two
  derived edits: `pythonVersion` from the consumer's `requires-python`, and `include` extended by
  `repo-tasks.toml`'s `[pyright] extra-include` (`projects.pyright_extra_include`,
  `pyright_unchecked`). It is **copied, not `extends`-ed**, and has no local-override path
  (`contributing/file-discovery.md`, "copied, not extends-ed").
- `quality.type_check` (`basedpyright`, optional `--python-version`), `quality.type_completeness`
  (`basedpyright --verifytypes`), `configs.check_include`, the `repo-tasks-quality` dependency
  group, `contributing/type-checking.md`, and the `# pyright: ignore[...]` comments in every
  consumer (84 in repo-tasks alone).

## What the measurements decide, and what they do not

Both candidates pass the experiment plan's criteria 1 to 3 (same real findings, much faster, a
usable language server). They differ on the two that decide the integration:

| **Question**                            | **pyrefly 1.5.3**                                                  | **ty 1.4.0**                                               |
| --------------------------------------- | ------------------------------------------------------------------ | ---------------------------------------------------------- |
| **Strictness parity with today**        | `Any` family, match exhaustiveness, not-required keys, private use | none of those; leans on Ruff and a `types-*` list          |
| **Untyped third-party code**            | infers through it, bundles typeshed stubs, per-library `Any`       | silent `Unknown`, no inference, no stub bundle             |
| **Consumer override mechanism**         | **native `extends`**, usable with the base beside the child        | **none**; only a per-machine user file merges              |
| **Python floor from `requires-python`** | no; must be set                                                    | yes                                                        |
| **Per-member Python floor, monorepo**   | no                                                                 | no                                                         |
| **Gate defaults**                       | `basic` preset hides errors with no config; exit 0 on warnings     | stricter defaults; exit 1 on warnings                      |
| **Editor server**                       | good                                                               | best (10× lighter than basedpyright), Helix not documented |

[DECISION: pyrefly, per the user 2026-12-13: "let's adopt pyrefly, but keep all this valuable
research for when ty matures." (decided 2026-12-13)]

The question as it stood: which tool goes first. Recommended: **pyrefly for the gate**, because it
is the only candidate that keeps the current profile (`reportAny`, exhaustive `match`) and the only
one with a native inheritance mechanism, which is the tension this package has carried since
2026-08-30. ty is the better engine and the better fit for uv, and is the one to revisit when it
ships an `Any` rule and match exhaustiveness (ty#1060). Not recommended: ty for the editor and
pyrefly for the gate, which recreates the "IDE and CI disagree" problem basedpyright's own
maintainer left pyright over.

## Status of the pyrefly path (on `main`, not yet tagged)

Built: the shipped `pyrefly-base.toml` and its test suite; `typecheck.adopt` (pins the floor and
`python-platform = "linux"`) and `typecheck.check-config` (floor, platform, tests tier, include
list); `quality.type_check` choosing the checker by the repo's config; `configs.check_include`
reading `project-includes`; `configs.pull` writing LF bytes. repo-tasks itself runs pyrefly with
three suppressions, all `missing-override-decorator` on a 3.11 floor. Mock assertions need none
since invoke-stubs 0.4.1.

Next, in this order:

1. Tag `v0.9.0`, when the user says so.
2. `power-user-linux-setup`, held until everything works here (user, 2026-12-13: "update only after
   everything works in repo tasks"). Its branch `try-pyrefly` is local and passes both checkers by
   hand; its gate still runs basedpyright on `v0.8.0`. Its Windows modules use early returns, which
   pyrefly does not narrow: see `contributing/type-checking.md`.
3. scaffoldapy's template and the consumer CI runs.

Not built: Ruff additions (item 7; recheck each against the final profile, which already covers some
of them), a `verify-types` counterpart (basedpyright stays in the manifest for it), language-server
settings. Items 1 to 6 below are the design as built, with `typecheck.py` as the seeding step
instead of `configs.pull` writing the file (it is repo-owned).

## Design for pyrefly (the recommended path)

1. **Two files in the consumer, one shipped and one owned.** `configs.pull` writes a byte-identical
   `pyrefly-base.toml` at the repo root beside the consumer's `pyrefly.toml`, which holds
   `extends = "pyrefly-base.toml"`. The base **must sit in the same directory**: measured, a base in
   another directory silently drops the base's `[[sub-config]]` tests tier (the shipped base
   declares no `project-includes`, so there is nothing else to drop). `pyrefly.toml` is created once
   when absent and never rewritten, so it is the consumer-editable override the family has not had:
   `[errors]` tables merge by key, so a repo lowers one rule locally without forking the profile.
2. **The base carries** the preset (`strict`, or `default` plus an explicit `[errors]` list; decide
   with the experiment), the tests tier as a `[[sub-config]] matches = "tests/**"` (the
   `executionEnvironments` equivalent), `use-ignore-files = true`, and `required-version` pinning
   the pyrefly release so a bump is deliberate. It carries **no** `project-includes` and no
   `python-version`.
3. **The consumer file carries** `project-includes` (include-shaped, as
   `contributing/file-discovery.md` requires, still a list of trees the repo names), its own
   `python-version`, and local `[errors]`. `configs.pull` seeds it from the same derivations it uses
   today (`requires-python` floor, `[pyright] extra-include` renamed), and `configs.check-include`
   keeps reporting tracked Python no entry covers.
4. **Lists replace, so a consumer that adds its own `[[sub-config]]` restates the tests tier.**
   Rare; document it in `contributing/type-checking.md` and have `configs.check` warn when a
   consumer file declares `[[sub-config]]` without the tests match.
5. **`quality.type_check`** runs `pyrefly check` with `--min-severity warn` so warnings fail the run
   (the `failOnWarnings: true` the family has; pyrefly exits 0 on warnings by default).
   `--python-version` becomes `pyrefly check --python-version`. A broken `extends` is already fatal,
   unlike pyright's.
6. **Floor drift check**: pyrefly never reads `requires-python`, so `configs.check` compares the
   consumer file's `python-version` with the project's floor and fails on a mismatch, instead of a
   silent wrong floor.
7. **Ruff additions** in the shipped `ruff.toml`: `ANN001`, `ANN002`, `ANN003`, `ANN401`, `SLF001`,
   `N804`, `N805`, `W605`, `PYI024`, `PYI033`, with `per-file-ignores` for `tests/**` on `ANN` and
   `SLF001`. Measured at zero hits in `src` and `tasks` across three repos. Not the blanket `ANN`
   (return annotations) and not `ARG`.
8. **Suppressions**: delete every `# pyright: ignore[...]` and regenerate with `pyrefly suppress`
   (measured 68 on a scratch copy of repo-tasks, clean afterwards). Alternatively `enabled-ignores`
   including `pyright` during the transition, so a consumer can move one commit at a time. [NEEDS
   CLARIFICATION: transition via `enabled-ignores` then a regenerate pass, or one hard cut per repo?
   Recommended: the transition setting, removed at the end of the sweep.]
9. **Dependency group**: swap `basedpyright` for `pyrefly` in the packaged manifest's
   `repo-tasks-quality` group; `ensure_deps` and `require_tool` already derive names from it.
10. **Docs**: `contributing/type-checking.md` is rewritten (the tier shape is kept, the rule list is
    replaced), `file-discovery.md` loses the pyright-specific `extends` section's premise and gains
    this measurement, and `AGENTS.md`'s `reportImportCycles` note changes.

## Design for ty (the alternative, kept ready)

No native inheritance, so repo-tasks generates one complete `ty.toml` per consumer: the shipped base
merged with the deltas in `repo-tasks.toml` as TOML (arrays concatenated, scalars overridden),
instead of today's regex line edits, committed and drift-checked by `configs.check`. Gains: the
Python floor and gate exit code are free, `src.include` and an additive `src.exclude` exist,
`unused-ignore-comment` replaces `reportUnnecessaryTypeIgnoreComment`. Costs: a `types-*` list in
every consumer's dev group (ty names no missing package and infers nothing from untyped installs),
the Ruff additions above plus the `Any`, exhaustive-match and not-required-key gaps with no owner,
and no consumer-editable file. `ty check --add-ignore` regenerates suppressions (47 on the scratch
copy).

## Gaps either way, and who could own them

- [DEFERRED: unused functions and classes, property type mismatch and the `reportUnknown*` family
  have no owner under either tool. Evaluate a dead-code tool separately; do not block the migration
  on them.]
- [DEFERRED: import cycles. **ty has no rule** (tracked in ty#3647; a two-module cycle passed
  `--error all`). **pyrefly 1.6.0 adds `import-cycle`**, same semantics as basedpyright's
  `reportImportCycles`, default severity `ignore`, so the shipped base would set it to `warn` the
  way `reportImportCycles` is a warning today (with a file-level opt-out). Under pyrefly this closes
  once 1.6 is released and re-measured; under ty it needs a separate tool.]
- [DEFERRED: `reportMissingTypeStubs` has no equivalent in either tool (ty and pyrefly stay silent
  on an installed untyped library). Candidate: a `repo-tasks` check that lists imported third-party
  packages without `py.typed` and without a `types-*` or `-stubs` distribution, run from the gate.]
- [DEFERRED: pyrefly kinds present in its source but absent from 1.5.3 (`import-cycle`,
  `property-type-mismatch`, `ignore-without-code`, `redundant-type-check`,
  `untyped-import-no-stubs`) arrive in 1.6. Re-measure after that release before the sweep and
  revisit item 7.]
- [DEFERRED: a uv monorepo needing a Python floor per member. Neither candidate expresses it in one
  run (basedpyright's `executionEnvironments` do). Run `pyrefly check <member> <member>` with member
  configs, or accept the root floor; no consumer in the family needs this today.]

## Rollout

1. A throwaway branch of repo-tasks itself: base file, consumer file, `type_check`, regenerated
   suppressions, Ruff additions, `inv quality.precommit` green. Measure the criteria again with the
   branch's numbers in the experiment plan.
2. Two consumers of different shape: `agent-skills` (scripts and tests) and `power-user-linux-setup`
   (largest `tasks/`), through `contributing/consumer-sweep.md`'s gate, naming which gate was run.
3. `scaffoldapy`'s template and its end-to-end test, since generated repos pull the shipped config
   at generation time.
4. The language-server settings in the machine-setup repos (editor, and the Claude Code
   `pyrefly-lsp` plugin if wanted), not in any repo.
5. Retire basedpyright from the manifest only after the last consumer is green, and keep
   `quality.type_completeness` replaced by `pyrefly coverage` or dropped on purpose.

## Rejected

- **Running ty and pyrefly together in the gate**: two sets of ignore comments in every file, and
  two answers to "is this clean".
- **A user-level `ty.toml` as the profile carrier**: per machine, so a fresh clone, CI and an agent
  without it check against ty's defaults.
- **Keeping basedpyright until it breaks**: it is one upstream merge from stalling, and the family's
  new-rule and bug requests stop being answerable.

## Migrated to

Landed: `v0.9.0` to `v0.9.2`, and every declared consumer moved (2026-12-13).

- The design as built: `contributing/type-checking.md`.
- Everything unbuilt, including the deferrals above: `plans/2026-12-13-pyrefly-follow-ups.md`.
- The ty design: `plans/2026-12-13-revisit-ty-as-the-type-checker-when-it-matures.md`.
- The evidence and the rejected options: already in `contributing/type-checker-selection.md`.
- The open question on transition is answered by what happened: no `enabled-ignores`; each repo
  moved in one commit and kept its `# pyright:` comments.
