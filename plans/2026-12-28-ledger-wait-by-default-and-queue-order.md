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
matters more. Not seen yet: a real queue of several sessions under the new default, which the unit
tier covers with a stepped clock only.

## Recommended direction

[DEFERRED: the order of the queue. A run of one test file waits behind two full gates. Look at it
after the queues of a few days at normal priority, which may be short enough.]
