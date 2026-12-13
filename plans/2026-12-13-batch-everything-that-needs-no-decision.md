---
status: landed
updated: 2026-12-13
---

# Batch: what the pyrefly effort left that needs no decision

## Context

The user, 2026-12-13, after the list of what was left: "do all the things you can do without my
input". Scope is that list; other open plans are not part of it.

## Open questions

## Recommended direction

In this order, each its own commit, pushed as it passes:

1. Refresh the installed `research-library` skill.
2. Absorb the plans filed for this repo; merge the two UX plans; retire the superseded xdist one.
3. `repo-tasks` defects, each with a test: the gate's tools not found by the global `inv` (decided
   2026-11-29); POSIX-only quoting and the `bin/python` probe; `anyio_mode` for an optional-group
   AnyIO; `configs.pull` saying what it removes; the outside-project warning once per run;
   `deps.lock` with several packages; a gate check that matches no file saying so; the Ruff
   additions.
4. Release, and sweep the consumers to it.
5. `hekate`: Docker in WSL, then `inv tilt.ci` and the integration tier.
6. `agent-skills`: type-check `skills/*/scripts` (user, 2026-09-29).
7. `scaffoldapy`: template filenames that Windows accepts.
8. `power-user-linux-setup`: the no-CI-on-private-repos rule in the global instructions.

Close-out: retire this plan and every plan filed for the items above, then say the session can be
cleared.

## Waits on the user

- The UX pass's four questions: what repo-tasks promises, one mode or two, how a repo overrides a
  shipped config, what the cheap gate is.
- How `scaffoldapy` learns that a generated repo is private.
- Dropping basedpyright (needs an answer for `quality.verify-types`).
- Whether a dead-code tool or a missing-stubs check joins the gate.

## Progress

- Done: the installed skill, the absorbed and merged plans, the `repo-tasks` defects, the Ruff
  rules, a Windows unit job, and release `v0.10.0` (steps 1 to 3, and the release half of 4).
- Done: all six consumers on `v0.10.0` and green, `scaffoldapy` included. `hekate`'s `tilt ci` and
  integration tier passed on Linux (132 tests). `agent-skills` type-checks `skills/*/scripts`.
  `scaffoldapy` checks out on Windows. The no-CI rule is in the global instructions and deployed.
- Differs from the plan: xdist is on in the unit tier only, not in `pytest.ini`'s `addopts`, and the
  plugin did not join the manifest. Of the Ruff rules listed, only five were added: pyrefly already
  reports what the rest would.

## Migrated to

- Each step's result is in the code, docs and commits of the repo it changed.
- What waits on the user: the UX plan (its four questions), `2026-12-13-pyrefly-follow-ups.md`
  (dropping basedpyright, the dead-code tool), `2026-09-06-windows-support.md` (declaring the
  platform), and `scaffoldapy`'s filed plan about CI in generated private repos.
- Not migrated: the step order.
