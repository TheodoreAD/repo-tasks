---
status: landed
updated: 2026-12-22
source_repo: personal/power-user-linux-setup
source_session: d08021eb-9bff-4355-9e88-ca29b37a2357.jsonl
source_moment: 2026-12-21T23:28:00Z
source_plan: plans/2026-12-21-herdr-tsukimori-move-as-pull-requests.md
---

# Gitflow and trunkflow from the release rehearsal

## Context

A new public repository is about to take 32 replayed pull requests and a first release, and the
owner (2026-12-22) asked that it use "gitflow and trunkflow as we've already worked out in
repo-tasks, unless something there doesn't make sense", and that the whole process be thought
through "in all gitflow situations, all the way". This plan reads `contributing/release-flow.md`,
`gitflow.py` and `trunkflow.py` against two things measured on 2026-12-22: a rehearsal of
squash-merged releases on a throwaway repository, and a local lab that runs each release strategy
over the same situations. Nothing in this repository has been changed.

What exists is thorough: twelve gitflow tasks, a release-candidate cycle, the hotfix redirect,
support lines, `sync/<tag>` back-merge pull requests, guards that read real state, and eleven tests
against a permanent twin on GitHub. The gaps below are at its edges.

## Evidence

**The private repository that uses it has never released.** It runs gitflow with squash-merge only:
no tag, `main` is a single README commit, `develop` is 42 squashed features ahead. So what is proven
there is `feature_start` and `feature_finish`. The release half has only the twin's tests, in which
`develop` does not move between cutting the release and syncing it.

**The lab** (local git repositories, no network; one release then a second, over what `develop` did
after the cut). `sync-main` is the existing `sync/<tag>` merge, `sync-ours` merges `main` letting
`develop` win conflicting hunks, `sync-release` merges the release branch, as nvie describes:

| **Release entered by** | **Sync**       | **develop idle, other file, far lines** | **develop edits the same lines** | **first release, `main` nearly empty** |
| ---------------------- | -------------- | --------------------------------------- | -------------------------------- | -------------------------------------- |
| **squash**             | none           | release 2 conflicts, no version bump    | release 2 conflicts              | release 2 conflicts                    |
| **squash**             | `sync-main`    | clean                                   | **the sync conflicts**           | **the sync conflicts, every cell**     |
| **squash**             | `sync-ours`    | clean                                   | clean                            | clean, **the version bump is lost**    |
| **squash**             | `sync-release` | sync clean, **release 2 conflicts**     | release 2 conflicts              | release 2 conflicts                    |
| **merge commit**       | any, or none   | clean                                   | clean                            | clean                                  |

The same shape was seen on GitHub: a squash-merged release 0.1.0 left release 0.2.0 `CONFLICTING`
with the merge base still the seed commit, a plain back-merge conflicted too, and a release merged
with a merge commit left the next one `MERGEABLE` (but `BEHIND` when `main` requires branches to be
up to date).

**Per-branch merge methods are enforceable on the host.** Two rulesets with a `pull_request` rule
and `allowed_merge_methods`, `["squash"]` on `develop` and `["merge"]` on `main`, made the host
refuse a merge commit into `develop` and a squash into `main`, and accept the other. Tried on a
throwaway repository, 2026-12-22.

## Findings

1. **A squash-merged release is the one thing the flow cannot absorb.** Squashing gives `main` a
   commit with no ancestry from the release branch, so the next release's merge base is stale. The
   `sync/<tag>` pull request repairs that, but only when it merges cleanly: it conflicts when
   `develop` re-edits lines the release carried, and always on a first release into a nearly empty
   `main`. `sync-ours` hides the conflict and drops what only `main` had, which in the first-release
   case is the version bump. The twin's tests never see it because `develop` is idle in them.
2. **A merge commit has none of these problems, and it is what nvie's `--no-ff` already is.** The
   release branch's commits become ancestors of `main`, the sync adds only the bump, and release 2
   merges cleanly in every cell.
3. **Features and releases want different methods**, so a repository that squashes features has to
   allow both and say which goes where. A ruleset does that.
4. **The flow does not notice which method was used.** `_require_merged_pr` reads the PR's state
   because a squash leaves no ancestry, which is right for "is it merged", and says nothing about
   whether the merge was the kind that keeps the next release mergeable.
5. **Trunkflow assumes an unprotected trunk.** `cut` commits the bump on the trunk and
   `release.push-tag` pushes the branch before the tag. A trunk whose ruleset requires a pull
   request rejects the push, so the model is "owner direct to `main`" only, as its doc says.

## Scenarios, and where each stands

| **Situation**                                   | **Gitflow or trunk** | **State**                                                     |
| ----------------------------------------------- | -------------------- | ------------------------------------------------------------- |
| **Feature, squash into develop**                | gitflow              | covered (twin); the PR title and body are placeholders        |
| **Release, develop idle after the cut**         | gitflow              | covered (twin)                                                |
| **Release, develop moves after the cut**        | gitflow              | **gap** when squashed: the sync conflicts on shared lines     |
| **First release into a nearly empty `main`**    | gitflow              | **gap** when squashed: the sync conflicts on every file       |
| **Release merged with a merge commit**          | gitflow              | covered (twin); measured clean everywhere                     |
| **Release with a candidate cycle**              | gitflow              | covered                                                       |
| **Hotfix straight, and into an open release**   | gitflow              | covered, the version-line conflict is documented              |
| **Support line and its patches**                | gitflow              | covered; no merge back, by design                             |
| **Abandoned branch, early finalize, wrong tag** | gitflow              | covered by guards and documented                              |
| **A sync pull request left unmerged**           | gitflow              | covered by the tag-exists guard                               |
| **`main` requires branches up to date**         | gitflow              | **gap**: release after release shows `BEHIND`; not documented |
| **Merge methods differ by branch**              | gitflow              | **gap**: not documented, verified here with rulesets          |
| **Release notes from the merged pull requests** | both                 | `release.create` takes a notes file; the skills produce them  |
| **Trunk, unprotected `main`, owner direct**     | trunk                | covered                                                       |
| **Trunk, protected `main`**                     | trunk                | **gap**: the bump and tag cannot reach `main`                 |
| **Trunk, a patch for an old version**           | trunk                | **gap**: the support tasks live only in the gitflow namespace |
| **A repository that has never released**        | both                 | unproven in practice; the first release is where it shows     |

## Recommended direction

Items 1 to 8 are approved (the owner, 2026-12-22, who also allowed changing anything in repo-tasks
and asked that the flows be exercised on throwaway repositories until every git operation and
failure is clear). The semver design below drives the order; nothing is built until its milestone
says so.

1. **Release and hotfix pull requests merge with a merge commit; document it as part of the model**,
   with the lab's table as the reason, and say that features squash. A repository that wants squash
   for everything else needs the two-ruleset recipe (the JSON is in the throwaway test and goes in
   the doc).
2. **`release_finalize` and `hotfix_finalize` check the method that was used.** After the PR reads
   `MERGED`, `git merge-base --is-ancestor <release head> origin/main` says whether it was a merge
   commit. If it was squashed, stop before tagging and print what will conflict and the recovery,
   with an explicit flag for someone who accepts it. It reads state, like the other guards.
3. **No automatic `sync-ours`.** It silently drops anything only `main` had; a hotfix hunk would go
   with it. When a sync does conflict, print the recipe: take `develop`'s content, take the
   release's version line.
4. **Document the protection settings**: `main` requires the checks but not "up to date", and the
   guard job gets a short name since its name is the required-check context.
5. **`*_finish` accepts `--title` and `--body-file`**, which is the open plan on the placeholder
   body, so a description written by the pr-scribe skill is what the pull request carries. No
   dependency on the skill.
6. **Trunkflow for a protected trunk**: `cut --pr` branches `release/<version>` off the trunk, bumps
   on it and opens the pull request, and a `finalize` tags the merged tip. A trunk has no second
   branch to reconverge, so squash is right here and no sync exists.
7. **Make the support tasks reachable from a trunk repository**, or say that a trunk repo patching
   an old version needs gitflow's `support` line.
8. **Keep the lab as unit tests**: local repositories, no network, one test per cell of the table,
   so the strategy table cannot rot. The twin keeps what needs GitHub.

## Semver, made a rule of the flow rather than a habit

The owner asked for semver to be "a very serious part of all this", and for merging `main` into
`develop` to move the version on, for example `1.2.3` to `1.3.0.dev0`, "to avoid a semver mess at
the next merge if someone is careless". Today `develop` carries the released number after a sync, so
it holds `1.2.3` while holding unreleased work, and a careless merge of `main` can set it back to
whatever `main` says. bump-my-version was probed (1.5.1): with a `dev` part in the scheme every
transition below round-trips when stated outright with `--new-version` (`1.4.0.dev0`, `1.4.0rc1`,
`1.4.0rc2`, `1.4.0`, `1.5.0.dev0`, `2.0.0.dev0`), while part arithmetic on a dev version is wrong
(`minor` from `1.4.0.dev0` gave `1.5.0rc1.dev0`). So a transition that touches a dev version is
always stated outright.

**What a version file may hold, by where it is**

| **Where**           | **Holds**                       | **Means**                                                     |
| ------------------- | ------------------------------- | ------------------------------------------------------------- |
| **`develop`**       | `X.Y.0.dev0`                    | the next release is at least `X.Y.0`; never a released number |
| **`release/X.Y.0`** | `X.Y.0rcN`, then `X.Y.0`        | a candidate of exactly the version the branch is named for    |
| **`main`**          | a final `X.Y.Z`, equal to a tag | what shipped                                                  |
| **`hotfix/X.Y.Z`**  | `X.Y.Z` (or `rcN` with `--rc`)  | the latest tag on `main`, plus one patch                      |
| **`support/X.Y`**   | `X.Y.Z` patches                 | a line that never reconverges; each above its own latest tag  |

**The rules**

1. A final version is tagged once and never reused; the tag-exists guard stays.
2. Order is numeric by base, and for one base `dev < rc < final` (the same in PEP 440 and SemVer 2,
   already measured). `Version` gains an ordering, and "the later of two" is how every version
   conflict is settled.
3. After a release, `develop` is set to `X.(Y+1).0.dev0` in the same pull request that syncs `main`
   into it, and never to a lower dev base than it already holds. A dev base is a floor, not a
   promise: the release part is still chosen at `release_start`.
4. **A release is refused if its version is lower than `develop`'s dev base**, so a patch cannot be
   cut from a `develop` that already promises a minor. Patches ship as hotfixes from `main`.
5. **A release is refused if its part is below the impact recorded since the last tag**, read from
   `Impact:` trailers in the merged commits (pr-scribe writes them; a repository without them has no
   floor). Under `0.x` a recorded major means minor, the existing rule; from `1.0` a major means
   major, as `versioning.md` already says.
6. **Syncing resolves a version conflict by the later version**, mechanically, so the documented
   "expected" conflict of a hotfix redirect stops being a manual step. Any other conflict stops the
   task with the recovery printed.
7. **`version.verify` checks the table above for the current branch** and is what CI runs on a pull
   request, so a careless merge that moves `develop` back to a released number fails a check instead
   of reaching the next release.
8. Dev builds (`set_dev`) keep their git-derived distance, now counted from the committed `.dev0`
   base when there is one, so an artifact built from `develop` is `X.Y.0.devN+g<hash>` and agrees
   with the file.

Trunkflow does not get a committed dev version: a trunk is always shippable, its file names the last
release, and `set_dev` already stamps anything built after it. That choice is recorded in
`versioning.md` with the reason.

## Milestones

Each is its own commit in repo-tasks, through its gate, and each ends with the lab or the throwaway
repository showing it work. Tick them here as they land.

- [x] **M1 Version model** (`4e086f9`): `Version` ordering, a committed `.devN`, `next_development`,
      `later`, `set_version` stating a version outright, the bump config's dev part, the integration
      pin extended. The ordering is checked pair by pair against `packaging`.
- [x] **M2 `semver.verify` and `semver.set-next`** (`2c2c4cf`), with `tags.py` reading releases and
      `Impact:` trailers. They are in a `semver` collection and not `version`, which was already
      about writing a version.
- [x] **M3 Gitflow**: release start guards (dev base, impact floor, trunk contained in develop),
      squash detection at finalize with `--allow-squash`, the sync branch cut from the target with
      version-aware conflict resolution and the next-dev commit (`syncback.py`), `--title` and
      `--body-file` on every finish. Proved by `tests/integration/test_gitflow_lab.py`, real git.
- [x] **M4 Trunkflow for a protected trunk**: `cut --pr` and `finalize`, tagging the pull request's
      own merge commit; `semver.verify` knows a repository with no `develop`; the shared
      pull-request helpers moved to `pullrequest.py` so neither model imports the other's private
      names.
- [x] **M5 Support lines** in a trunk repository's own namespace (the four tasks, same names), a
      support line must start from a commit the trunk contains, and support branches have version
      rules.
- [x] **M6 The lab**: `tests/integration/test_gitflow_lab.py`, real git against a bare origin and a
      clone that plays GitHub, 37 scenarios. It is in the **integration tier, not the unit tier** as
      first planned, because it shells out for real, and it needs no network, so it never skips.
- [x] **M7 Documentation**: `contributing/git-operations.md` (every operation as commands and the
      state it leaves, every failure with the way out, the ruleset and protection recipe), the rules
      in `versioning.md`, `release-flow.md` corrected, the lab in `test-tiers.md`.
- [x] **M8 Exercised on GitHub** with the real tasks: the gitflow twin (11 of 11) against the
      changed tasks, and a protected trunk against a throwaway repository with a squash-only ruleset
      (3 of 3, `tests/integration/test_trunkflow_twin_integration.py`). Findings below.

## What the real GitHub twin found (M8, so far)

1. **A squash-merged release is refused before anything is tagged**, which is the new behaviour; the
   old twin test merged one and went on. GitHub had already merged the PR by the time the task
   refused, so the twin was left with `main` holding the release, no tag, and `develop` behind. That
   is the recovery in `git-operations.md`, run for real: `release_finalize --allow-squash` from the
   kept release branch tagged `v0.14.0`, the sync branch merged the tag into `develop` with no
   conflict, the version settled to `0.15.0.dev0`, and the pull request read `MERGEABLE` and
   `CLEAN`.
2. **The twin's tests encoded the old behaviour in five places** (develop's version after a sync,
   the squash round trip, the tag-exists message, the hand-resolved hotfix conflict, the
   hotfix-after-release assertion); each now states the new one.
3. **A squashed hotfix is refused too**, and the recovery is the same
   (`hotfix_finalize
   --allow-squash` from the kept branch, then merge the sync with a merge
   commit): run for real on `v0.16.1`.
4. **A failed run leaves the twin dirty and the next test refuses to start**, so the failures after
   the first in a run are a cascade; the twin is repaired with the commands in `git-operations.md`.
5. **The tag-exists guard is mostly shadowed.** A release finalized whose sync was never merged is
   now caught by "develop does not contain main", which says why; `_require_tag_absent` stays as the
   backstop for a tag created by hand.

## What the real-git lab found (M3)

Each of these was a prediction that the lab confirmed or corrected, and each is now a test.

1. **A squashed sync pull request breaks the next release**, not only a squashed release. The
   trunk's tip is then not an ancestor of develop, so release two meets a merge base that predates
   release one and conflicts on the version line. It is caught at the next `release_start` (develop
   must contain the trunk), which also catches an unmerged sync and a hotfix that never reached
   develop. The repair is a plain `git merge --no-ff origin/<trunk>` on develop: it conflicts on the
   version line alone, which `resolve_version_conflicts` settles.
2. **A squashed release is survivable.** With `--allow-squash` the sync conflicts only on the
   version line when develop did not re-edit what the squash carried, the later version wins, the
   sync is merged with a merge commit, and the release after it is clean. When develop did re-edit a
   carried line the sync stops, puts the checkout back and prints the recovery.
3. **Both the release and the sync must be merge commits**, so a repository that squashes features
   needs `develop` to allow both methods and the merge of a `release/*`, `hotfix/*` or `sync/*` head
   to pick the merge commit. The ruleset alone cannot tell them apart (per target branch, not per
   head), so that choice belongs to whoever merges: the `pr-scribe` filed plan for the method.
4. **The sync conflict message was wrong** about what had changed when the tag was already pushed.
5. **The first release of a repository** is its development base, or the next major with
   `--bump=major`; `patch` and `minor` give the base. A patch before any release is meaningless.

## Open questions

- [DECISION: Refused by default, and an explicit --allow-squash for whoever accepts the
  consequences: item 2 of the approved list (the owner, 2026-12-22, items 1 to 8 approved). Built in
  release_finalize and hotfix_finalize. (decided 2026-12-22)]
  - The question as it stood: Should a squash-merged release be refused outright, or allowed with a
    flag, for the private repository whose settings allow squash only? Leaning: refuse by default,
    an explicit `--allow-squash` for those who accept the consequences.
- Whether a trunk repository ever needs a release candidate moved to its own plan,
  `plans/2026-12-22-trunk-release-candidates.md`, when this one was retired; it gates nothing that
  shipped.

## What the protected-trunk trial found (M8)

The throwaway repository is `TheodoreAD/repo-tasks-trunk-trial-4eab3828aa86` (public, left in place:
the `gh` token has no `delete_repo` scope).

1. A direct push is refused (`GH013`) and a merge commit is refused by the host ("Merge commits are
   not allowed on this repository"), so the squash-only ruleset needs nothing from the task.
2. **`finalize` tags the pull request's own commit.** The first trial merged the other pull request
   before the release and so could not tell the tip from the release commit; the second merged the
   release first. Tag `v0.3.0` was on the release's squash commit, lacked the later file, and `main`
   kept it.
3. `semver.verify` passes on a trunk with no `develop`, before and after.
4. Not driven: a support line on GitHub (the lab covers it in both models), and a rebase merge.

## Migrated to

- **The release strategies, the lab's table and the rejected `sync-ours` and `sync-release`:**
  `contributing/release-flow.md`, "What the strategy lab measured, and the two syncs it rejected",
  and the decision above it (merge commits for releases, hotfixes and syncs; features squash).
- **Every operation as commands, the failure recoveries and the ruleset and protection recipe:**
  `contributing/git-operations.md`.
- **The version rules by branch kind, the table of what a version file may hold, and why a trunk has
  no committed development version:** `contributing/versioning.md`.
- **What the real GitHub twin and the protected-trunk trial found:** `contributing/release-flow.md`,
  "What has and hasn't been exercised for real" and "The protected trunk, on GitHub".
- **The lab itself:** `tests/integration/test_gitflow_lab.py`, described in
  `contributing/test-tiers.md`.
- **The trunk release-candidate question:** `plans/2026-12-22-trunk-release-candidates.md`.

Not migrated, on purpose: the milestone list (the commits carry it), the lab's per-cell predictions
(each is a test), and the twin's cascade after a failed run (the recovery is in
`git-operations.md`).
