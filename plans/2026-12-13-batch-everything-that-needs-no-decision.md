---
status: in-progress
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
