---
status: landed
updated: 2026-12-26
source_repo: personal/agent-skills
source_session: 99bac9b7-ed5d-4aa1-9590-e4b42fb62389.jsonl
source_moment: 2026-12-26T02:31:00Z
source_plan: # the filing repo's plan that owns this decision, or blank if it reports a fact
---

# `docs.link-check` takes a link with another scheme for a missing file

## Context

`docs.link-check` fails on `![what it shows](pic:e56f482e926999fa.png)`:

```text
[docs.link-check] 1 broken relative link(s)
[docs.link-check] docs/decisions/4.md:23: pic:e56f482e926999fa.png
```

`plan-conveyor`'s decision desk writes `pic:<hash>.<ext>` for a picture that is kept outside git, so
that repos stay small and a public one publishes no private picture. The first record with a picture
in a repo that uses repo-tasks failed the gate, 2026-12-26 in agent-skills. Every repo with that
check will hit it.

The cause is in `src/repo_tasks/docs.py`:
`_EXTERNAL = ("http://", "https://", "mailto:", "tel:", "ftp://")` (line 47 on origin/main), used at
lines 92 and 415. The comment above it says "Anything with a scheme is somebody else's uptime", but
the list holds five. `data:`, `obsidian:`, `vscode:` and `file:` fail the same way.

## Open questions

None.

## Recommended direction

1. Do what the comment says: a target that begins with a URI scheme is external,
   `^[A-Za-z][A-Za-z0-9+.-]+:` (RFC 3986, with at least two letters so that `C:\x` is still
   reported). Both places use it.
2. Tests: `pic:`, `data:` and `obsidian:` pass; `C:/x.md`, `missing.md` and `docs/a:b.md` are still
   reported. The last has a slash before its colon, so it is no scheme.
3. Rejected: adding `pic:` to the list. The next scheme fails again, and repo-tasks would know one
   skill's mark.

Waiting for it: `docs/decisions/4.md` in agent-skills, uncommitted in the worktree
`decision-ledger`. After the release, agent-skills raises its repo-tasks version.

## Migrated to

- `src/repo_tasks/docs.py`, the comment on `_SCHEME_RE`: what counts as external, and why two
  characters.
- `tests/unit/test_docs.py`: the cases.
- Not migrated: the rejected `pic:` list entry, which the scheme rule makes plain.
