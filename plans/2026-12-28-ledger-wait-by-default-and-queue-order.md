---
status: idea
updated: 2026-12-28
---

# Ledger: the order of the queue

## Context

Left over from 2026-12-28, when the ledger stopped lowering the priority on Windows and `on-timeout`
gained `"wait"`. The same day the user made `"wait"` the default ("Wait by default: your heat limit
always holds"): `contributing/related-tests.md`, "The capacity ledger".

Released in v0.19.0. With no timeout, a queue is as long as the runs ahead of it, so its order
matters more.

First real queue under the new default, 2026-12-28: this repo's gate for a markdown-only commit, on
a budget of 4, started 4th behind the head of the queue and waited about 13 minutes, then passed.
The waiting lines appeared as built. Holders meanwhile had held for up to 15 minutes.

## Recommended direction

[DEFERRED: the order of the queue. A run of one test file waits behind two full gates. Look at it
after the queues of a few days at normal priority, which may be short enough.]
