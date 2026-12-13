---
status: idea
updated: 2026-12-13
---

# Revisit ty as the family's type checker when it matures

## Context

The user, 2026-12-13: "let's adopt pyrefly, but keep all this valuable research for when ty
matures." pyrefly replaced basedpyright in `v0.9.0`; `contributing/type-checker-selection.md` holds
the evidence and the versions it was measured on (ty 1.4.0, pyrefly 1.5.3, basedpyright 1.40.2). ty
is the better engine (10 to 20 times faster, a language server a tenth the size, uv-aware,
`requires-python` read for free) and lost on rule coverage, third-party typing and inheritance. This
plan holds what would make a second look worth the time, so the next look re-measures only what
changed.

## Open questions

- [NEEDS CLARIFICATION: how often to look? Recommended: when a ty release changelog names one of the
  conditions below, not on a calendar, since nothing here runs on a schedule. `rg` the ty clone's
  `CHANGELOG.md` for the issue numbers after `library.py update`.]

## Recommended direction

Re-measure only the rows that were blocking, in this order, each against the same probes the
selection doc used (the rule snippets, the 14-case third-party probe, the inheritance scratch
projects, the monorepo workspace). Reopen the decision only when the first three hold.

- [DEFERRED: ty gains a rule for explicit `Any` and for non-exhaustive `match` (ty#1060), and
  `not-required` TypedDict key access (ty#2810). Today none exist, and they are what keeps the
  family's `reportAny` and `reportMatchNotExhaustive` posture from being carried by ty alone.]
- [DEFERRED: ty gains config inheritance, or a project-level merge that is not per machine. Today
  the only merge is the user-level `ty.toml`, and `--config-file`, `TY_CONFIG_FILE` and the editor's
  `configurationFile` replace discovered config. Without it a ty gate needs a generated complete
  `ty.toml`, which is the copy model the family is leaving.]
- [DEFERRED: ty reads untyped installed code the way pyrefly and basedpyright do, or names the
  missing `types-*` package (ty#3638). Today `yaml`, `tabulate` and `docopt` become `Unknown`
  silently and 4 of 8 deliberate misuses were caught against 8 of 8 with the `types-*` packages
  installed.]
- [DEFERRED: ty gains import-cycle detection (ty#3647) and property type mismatch (ty#3633).
  pyrefly's `import-cycle` arrives in 1.6.0 with basedpyright's semantics, so this is parity, not a
  blocker.]
- [DEFERRED: a Python floor per workspace member in one run. Only basedpyright expresses it today;
  neither ty nor pyrefly does, and no consumer needs it.]
- [DEFERRED: the 84 `# pyright: ignore` comments in this repo become pyrefly or ty suppressions
  during the migration, so a ty trial after it starts from pyrefly's suppressions; keep the
  scratch-copy approach (`ty check --add-ignore` on a copy) so the trial never touches a consumer.]

## Integration design for ty, kept ready

Drawn up beside the pyrefly one on 2026-12-13, on ty 1.4.0. No native inheritance, so repo-tasks
would generate one complete `ty.toml` per consumer: the shipped base merged with the deltas in
`repo-tasks.toml` as TOML (arrays concatenated, scalars overridden), committed and drift-checked by
`configs.diff`.

- **Gains:** the Python floor comes from `requires-python` and the gate exit code is right with no
  setting, `src.include` and an additive `src.exclude` exist, and `unused-ignore-comment` replaces
  `reportUnnecessaryTypeIgnoreComment`.
- **Costs:** a `types-*` list in every consumer's dev group (ty names no missing package and infers
  nothing from untyped installs), the Ruff additions in `plans/2026-12-13-pyrefly-follow-ups.md`,
  the `Any`, exhaustive-match and not-required-key gaps with no owner, and no consumer-editable
  file.
- **Suppressions:** `ty check --add-ignore` regenerates them (47 on a scratch copy of this repo).

## Integration design for ty, kept ready

Drawn up beside the pyrefly one on 2026-12-13, on ty 1.4.0. No native inheritance, so repo-tasks
would generate one complete `ty.toml` per consumer: the shipped base merged with the deltas in
`repo-tasks.toml` as TOML (arrays concatenated, scalars overridden), committed and drift-checked by
`configs.diff`.

- **Gains:** the Python floor comes from `requires-python` and the gate exit code is right with no
  setting, `src.include` and an additive `src.exclude` exist, and `unused-ignore-comment` replaces
  `reportUnnecessaryTypeIgnoreComment`.
- **Costs:** a `types-*` list in every consumer's dev group (ty names no missing package and infers
  nothing from untyped installs), the Ruff additions in `plans/2026-12-13-pyrefly-follow-ups.md`,
  the `Any`, exhaustive-match and not-required-key gaps with no owner, and no consumer-editable
  file.
- **Suppressions:** `ty check --add-ignore` regenerates them (47 on a scratch copy of this repo).

## Evidence scripts

The probes that produced the comparison are kept beside this plan in
`plans/2026-12-13-revisit-ty-as-the-type-checker-when-it-matures/probes.zip`, with a README saying
what each does and what was left out. They are zipped because the gate's `ruff check .` covers every
file and they are scratch code not written to pass it. They are deleted with this plan.

## What to do when a condition holds

1. `library.py update` the ty, ruff, pyrefly and typing clones. Record the new versions.
2. Re-run the probe that the condition names, not the whole comparison. The selection doc says what
   each probe was and where its numbers sit.
3. If the first three conditions hold, reopen the question with the speed and language-server
   numbers already in hand and the user's decision as the baseline. ty would replace pyrefly the
   same way, through the same shipped-base-plus-consumer-file layout or a generated `ty.toml`.
