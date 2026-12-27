---
status: idea
updated: 2026-12-26
---

# Os username in published history

## Context

Found 2026-12-26 by `plans.py scan --mode outgoing` run from a branch with no upstream, which made
it scan every ref. Ten lines in this public repo's history carry a Linux OS username inside home
paths (mostly in plans, one in a harness settings snippet). Commit `8102673` took one such path out
of the tip; older commits still hold them, from the initial commit on. The branch that found it adds
none.

To list them: `git log origin/main --format="%h %ad %s" --date=short -i -G<the username>`.

## Open questions

- [NEEDS CLARIFICATION: leave the history as it is, or rewrite it, force-push and ask the host to
  expire the old commits? A rewrite changes every SHA, and projects pin repo-tasks by commit and by
  tag, so their pins would have to be raised. The user's decision.]

## Recommended direction

Leave it: a username in a path is low in value to anyone else, and a rewrite breaks the consumers'
pins. Check the tip is clean and record the decision.
