---
status: idea
updated: 2026-12-28
---

# Ledger: waiting by default, and the order of the queue

## Context

Left over from 2026-12-28, when the ledger stopped lowering the priority on Windows and `on-timeout`
gained `"wait"` (`contributing/related-tests.md`, "The capacity ledger").

A run that waits past 1800 s still runs without a slot unless somebody sets `"wait"` or `"fail"`.
Queues passed that time on the night of 2026-12-27. `REPO_TASKS_LEDGER_ON_TIMEOUT=wait` in the
user's environment turns waiting on for one PC.

## Open questions

[NEEDS CLARIFICATION: should "wait" be the default, in place of "run"? It reverses the recorded "the
ledger is advisory". For it: the number of workers is the user's limit on heat, and the run that
skips it does so when the machine is fullest. Against: a ledger that breaks then stops every run
until somebody reads the line. The user's to decide.]

## Recommended direction

[DEFERRED: the order of the queue. A run of one test file waits behind two full gates. Look at it
after the queues of a few days at normal priority, which may be short enough.]
