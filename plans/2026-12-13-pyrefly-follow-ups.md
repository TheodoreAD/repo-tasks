---
status: idea
updated: 2026-12-13
---

# What the move to pyrefly left unbuilt

## Context

The family moved from basedpyright to pyrefly in `v0.9.0` to `v0.9.2`, and every declared consumer
runs it. How it works is `contributing/type-checking.md`, why pyrefly is
`contributing/type-checker-selection.md`. These are the items the migration did not build.

## Open questions

## Recommended direction

Start with the 1.6 re-measure, which may close several of these at once.

- [DEFERRED: re-measure on pyrefly 1.6. `import-cycle`, `property-type-mismatch`,
  `ignore-without-code`, `redundant-type-check` and `untyped-import-no-stubs` are in its source and
  absent from 1.5.3. `tests/unit/test_pyrefly_profile.py` pins the gaps as strict xfails, so the
  release that closes one turns that test red. `import-cycle` has basedpyright's semantics and
  default severity `ignore`, so the shipped base would set it to `warn`.]
- [DEFERRED: Ruff additions in the shipped `ruff.toml`: `ANN001`, `ANN002`, `ANN003`, `ANN401`,
  `SLF001`, `N804`, `N805`, `W605`, `PYI024`, `PYI033`, with `per-file-ignores` for `tests/**` on
  `ANN` and `SLF001`. Measured at zero hits in `src` and `tasks` across three repos, before the
  profile was final, so check each against what `pyrefly-base.toml` already covers. Not the blanket
  `ANN` (return annotations) and not `ARG`.]
- [DEFERRED: unused functions and classes, property type mismatch and the `reportUnknown*` family
  have no owner. Evaluate a dead-code tool separately.]
- [DEFERRED: `reportMissingTypeStubs` has no equivalent: pyrefly stays silent on an installed
  untyped library. Candidate if 1.6's kind does not cover it: a gate step listing imported
  third-party packages with no `py.typed` and no `types-*` or `-stubs` distribution.]
- [DEFERRED: editor and agent language servers. Set them in the machine-setup repos, not in any
  repo, including the Claude Code `pyrefly-lsp` plugin if wanted.]
- [DEFERRED: drop basedpyright from `repo-tasks-quality`. It stays for two things:
  `quality.verify-types`, which pyrefly has no counterpart for (`pyrefly coverage` is the thing to
  measure), and editors still running it. When both are settled, delete the `# pyright: ignore`
  comments and `pyrightconfig.json` in every consumer in one sweep.]
- [DEFERRED: a uv monorepo needing a Python floor per member. pyrefly does not express it in one
  run. Run it once per member with member configs, or accept the root floor. No consumer needs
  this.]
