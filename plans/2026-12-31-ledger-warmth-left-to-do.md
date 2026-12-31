---
status: in-progress
updated: 2026-12-31
---

# Ledger warmth: what is left

## Context

The user allowed it on 2026-12-31: up to 8 test workers within 70 C, off unless a setting turns it
on. Built in `src/repo_tasks/warmth.py`; how it decides: `contributing/related-tests.md`, "The
temperature moves the budget".

## Left

- Turn it on, on the Windows machine only: the file in README.md, "The processor's temperature can
  move that number", at `~/.config/repo-tasks/ledger.toml`. The sensor there read 56 C on 2026-12-31
  (`/intelcpu/0/temperature/16`). The session that built this could not write outside its worktree.
- It acts only in a checkout that has the code. Every other repository gets it with a release, which
  is the user's to ask for, and its new pin.
- [UNVERIFIED: the rule under a real load over several minutes; the tests step a made-up sensor.]
- Once it is on there, a consumer's own warmth rule can only lower what the ledger grants, so it may
  be dropped.
