---
status: idea
updated: 2026-12-23
source_repo: personal/ataraxia
source_session: 3ed4952a-3294-406b-8c5c-d2d3a9d15d62.jsonl
source_moment: 2026-12-23T13:49:00Z
source_plan:
---

# A changed test helper picks fewer tests

Seen in a consumer with about 650 test files, where one shared helper module was imported by 142 of
them and any one-line change to it ran all 142 at a merge. It was mended there by splitting the
module and by moving a list into a data file; three causes are in the selector itself. Read at
`14cbcb1`.

Point 1, a local name counting as a use, is done (`helper_names._refers`). What is left keeps its
numbers.

## 2. A second helper that passes a name on answers "every user"

`users`, line 341: where another helper takes a changed name, the answer is None, so every test that
imports the changed helper runs.

Proposed: follow it. Ask `changed_names` which of the second helper's names depend on the changed
ones, and take the tests that use those. Keep None for what cannot be told (`import *`, `getattr`, a
name bound at module level by a call). Depth: as far as helpers import helpers, with the visited set
there already is.

## 3. A data file's id counts as a mention whatever folder it is in

`related.py`, `_id_mentions`, line 617: a changed `assets/<kind-a>/<id>.yaml` picks every test that
says `<id>`, also those that mean `assets/<kind-b>/<id>.yaml`. In the consumer one decoration file
picked 26 tests that only name the place it decorates.

Proposed: a setting, off by default, that says which folders' ids are looked for, for example
`[test] ids-from = ["assets/locations/**"]`. The documented behaviour stays the default.

## Order

2, then 3. Point 2 changes no setting and only narrows; it needs a case showing that a real user is
still picked. It was not taken with point 1: it needs the second helper's own importers, which
`users` is not given, and a module alias to be followed through attributes.
`contributing/related-tests.md`, "what a selection can miss", gets a line for each.
