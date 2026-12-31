---
status: idea
updated: 2026-12-31
---

# Codex sandbox cannot take a ledger slot

## Context

Seen on 2026-12-30 on Windows, running Codex 0.179.0 (`codex exec -s workspace-write`, the sandbox
`unelevated`) in a fresh clone of a repo that uses repo-tasks: the test ledger could not write its
folder under `~/.local/state/repo-tasks/ledger/`, said `unavailable ... waiting`, and the agent
wrote its code without ever running a test, in three of three tasks.

Fixed on 2026-12-31: the waiting line now says the folder cannot be written and names it
(`_waiting_for` in `src/repo_tasks/ledger.py`). The run still waits, `wait` being the chosen
default, which answers the plan's one question (no error at once).

## Recommended direction

[UNVERIFIED: whether `pytest` runs in that sandbox once it is given the ledger's folder
(`--add-dir`); it also failed to open its own temp folders there.]

Try it in one Codex run the next time Codex is used on a repo-tasks repo; retire this plan with the
answer.
