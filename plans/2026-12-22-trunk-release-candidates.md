---
status: abandoned
updated: 2026-12-27
source_repo: personal/power-user-linux-setup
source_session: d08021eb-9bff-4355-9e88-ca29b37a2357.jsonl
source_moment: 2026-12-22T03:11:00Z
source_plan: plans/2026-12-21-herdr-tsukimori-move-as-pull-requests.md
---

# Trunk release candidates

## Context

Carved out of repo-tasks' `plans/2026-12-22-gitflow-and-trunkflow-from-the-release-rehearsal.md`
when that plan's work landed: its last open question, which gates nothing that shipped.

`trunkflow.cut` goes straight to a final version: there is no `release-candidate` task in the trunk
namespace, and a trunk is always shippable, so its version file names the last release and nothing
is committed as a development or candidate version (`contributing/versioning.md`, the paragraph on a
trunk-based repository). Gitflow has the whole cycle (`release-start` bumps to `X.Y.0rc1`,
`release-candidate` tags `rc2`, `release-finish` drops the suffix).

## Evidence

No consumer has asked for a trunk candidate. The question was left open on 2026-12-22 when the flows
were exercised on throwaway repositories: the protected trunk (3 of 3 on GitHub) tags the release
pull request's own merge commit and needs no candidate to do it.

## Open questions

- [DECISION: No. User, 2026-12-27: we don't need rc releases for trunk flow. we should be able to
  test and installl things locally from feature branches and other branches like develop of hotfix.
  (decided 2026-12-27)]
  - The question as it stood: Does a trunk repository ever need a release candidate, or is that
    always the reason to choose gitflow? If it does, is a candidate a pre-release tag on a
    `release/<version>` branch (as `cut --pr` already makes one), with the version file left alone?

## Recommended direction

Leave it unbuilt until a trunk repository asks for a staging build. The cheapest honest answer if
one does is a pre-release tag (`vX.Y.ZrcN`) on the release pull request's branch, never a committed
candidate version on the trunk, since that would break the rule that the trunk's file is what
shipped.

## Migrated to

- `contributing/versioning.md`, the trunk-based paragraph: no release candidates, and why.
- `plans/2026-12-27-test-and-install-from-a-branch.md`: the user's second sentence, installing
  locally from a branch.
