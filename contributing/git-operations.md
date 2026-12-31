# Every git operation, and every way it goes wrong

What each task runs, in order, what it leaves behind, and what to do when a step cannot finish. It
is the reference under [`release-flow.md`](release-flow.md) (why the flows are shaped this way) and
[`versioning.md`](versioning.md) (what a version may hold and where). Nothing below is asserted from
memory: each flow is run against real git by `tests/integration/test_gitflow_lab.py`, a bare
repository standing in for `origin` and a second clone playing GitHub, so a sequence that stops
being true fails a test.

## Read this first

- **Features squash. Releases, hotfixes and syncs merge with a merge commit.** The release PR into
  the trunk and the `sync/<tag>` PR back into `develop` must be merge commits, or the next release
  conflicts on its version line. This is the one thing the tasks cannot do for you, because merging
  is GitHub's act. [Protecting the branches](#protecting-the-branches) makes GitHub refuse the wrong
  method on the trunk.
- **`develop` holds a development version, `X.Y.0.dev0`.** Never a released number. The trunk holds
  the last release. A release branch holds its candidate. `inv semver.verify` checks all of it and
  is what CI should run on every pull request.
- **A task that stops prints what to run next**, and a refusal names the one thing that makes it
  succeed. The commands here are for reading what happened, not for typing from memory.

### The state of each branch, always

| **Branch**               | **Holds**                        | **Example after `v1.3.0` shipped** |
| ------------------------ | -------------------------------- | ---------------------------------- |
| **`develop`**            | `X.Y.0.dev0`, above every tag    | `1.4.0.dev0`                       |
| **`release/X.Y.0`**      | `X.Y.0rcN`, then `X.Y.0`         | `1.4.0rc2`, then `1.4.0`           |
| **`main`**               | a final version equal to a tag   | `1.3.0`                            |
| **`hotfix/X.Y.Z`**       | `X.Y.Z` (`rcN` with `--rc`)      | `1.3.1`                            |
| **`support/<line>`**     | shipped patches only, final      | `1.2.5`                            |
| **`sync/v<tag>`**        | whatever its target will hold    | `1.4.0.dev0`                       |
| **a topic or `feature`** | what its base held when it began | `1.4.0.dev0`                       |

A trunk-only repository has no `develop`, so its topic branches hold the trunk's released version.

## Gitflow

### A feature

```shell
inv gitflow.feature-start --name=login      # git checkout -b feature/login develop
# ... commits ...
inv gitflow.feature-finish --name=login     # git push -u origin feature/login ; gh pr create --base develop
```

**Leaves:** a branch on `origin` and an open PR. **Merge it with a squash**: one commit on
`develop`. Pass `--title` and `--body-file` to carry a description written elsewhere instead of the
placeholder. Nothing about versions happens: a feature never touches the version file.

### A release

| **Step**          | **Command**                          | **What it runs, in order**                                                                                                                                                                                                   | **State left**                                                                                             |
| ----------------- | ------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| **1. start**      | `gitflow.release-start --bump minor` | `git checkout develop` · `git fetch origin develop` (refuses if behind) · `git fetch origin main` · `git merge-base --is-ancestor origin/main develop` · `git tag --list v<ver>` · `git checkout -b release/<ver>` · set rc1 | `release/<ver>` holds `<ver>rc1`; `develop` untouched                                                      |
| **2. candidates** | `gitflow.release-candidate`          | `bump-my-version bump pre_n` (commit + tag `v<ver>rcN`) · `git push origin release/<ver> v<ver>rcN` · with an open PR, both refreshes; `--open-pr` opens a draft                                                             | one commit and one tag per candidate, on the release branch                                                |
| **3. finish**     | `gitflow.release-finish`             | `bump-my-version bump pre_l` (drops the rc, one commit) · `git push -u origin release/<ver>` · `gh pr create --base main`, or `gh pr edit` and `gh pr ready` when one is open                                                | the branch holds `<ver>`; an open PR into `main`                                                           |
| **4. merge**      | on GitHub                            | **merge commit**                                                                                                                                                                                                             | `main` holds `<ver>`; the branch is an ancestor of `main`                                                  |
| **5. finalize**   | `gitflow.release-finalize`           | see below                                                                                                                                                                                                                    | tag `v<ver>` on `main`; `sync/v<ver>` pushed with a PR into `develop`; the release branch deleted          |
| **6. sync**       | on GitHub                            | **merge commit**                                                                                                                                                                                                             | `develop` contains `main`, and holds the next development version (`<ver>` with its minor raised, `.dev0`) |

**When another worktree has `develop` checked out**, step 1 runs `git checkout --detach develop` in
place of the checkout (`origin/develop` where that `develop` is only behind it), and when one has
`main`, step 5 skips the checkout and the fast-forward. The rest is the same. See
[a release from a second worktree](release-flow.md#a-release-from-a-second-worktree).

**What step 1 decides, and refuses.** On a development `develop`, the release is the `--bump` part
of the _latest release_, never lower than the development base:

| **develop holds** | **latest tag** | **`--bump`**    | **result**                                                                    |
| ----------------- | -------------- | --------------- | ----------------------------------------------------------------------------- |
| `1.4.0.dev0`      | `v1.3.0`       | `minor`         | `release/1.4.0`, first candidate `1.4.0rc1`                                   |
| `1.4.0.dev0`      | `v1.3.0`       | `major`         | `release/2.0.0`                                                               |
| `1.4.0.dev0`      | `v1.3.0`       | `patch`         | **refused**: a patch of 1.3.0 is below the work develop holds. It is a hotfix |
| `1.3.0.dev0`      | `v1.3.0`       | any             | **refused**: develop is not above the release; its sync was never merged      |
| `0.1.0.dev0`      | none           | `minor`/`patch` | `release/0.1.0`: the first release is the development base itself             |
| `0.1.0.dev0`      | none           | `major`         | `release/1.0.0`                                                               |
| `0.0.3.dev0`      | `v0.0.2`       | `patch`         | `release/0.0.3`, where `[branches] next = "patch"` put develop                |

It also refuses a release whose part is **below the `Impact:` recorded since the last tag** (a
commit trailer pr-scribe writes: `none`, `patch`, `minor`, `major`; under `0.x` a recorded major
needs a minor), and one cut from a `develop` that **does not contain `main`** (see
[a squashed sync](#a-sync-was-squashed-or-never-merged)).

**What step 5 runs.**

```text
gh pr view release/<ver> --json state          # must be MERGED
git fetch origin main
git merge-base --is-ancestor HEAD origin/main  # a merge commit leaves the branch inside main; else REFUSED
git checkout main
git merge --ff-only origin/main
git tag v<ver> origin/main ; git push origin v<ver>
git fetch origin develop
git checkout -b sync/v<ver> origin/develop     # cut from the TARGET, not from main
git merge --no-ff -m "Merge v<ver> into develop" v<ver>
  # a conflict that is only a version line is settled by the later version; anything else aborts, see below
bump-my-version ... --new-version <next>.dev0  # only if the file does not already hold it
pr_scribe.py describe --kind back-merge --base origin/develop --head sync/v<ver> --title "Merge v<ver> into develop"
pr_scribe.py check <the description>           # both only with the pr-scribe skill; a failure falls back to one line
git push -u origin sync/v<ver> ; gh pr create --base develop --head sync/v<ver>
git branch -D release/<ver> ; git push origin --delete release/<ver>
```

The sync branch is **cut from `develop`**, so the PR says "`develop` plus what shipped" and not
"replace `develop` with `main`". Its version is settled by one rule, in `syncback.settle_version`:
**the later version wins, and `develop` never ends below the development version after the tag.**

| **develop held** | **main brought** | **develop ends on** | **why**                                   |
| ---------------- | ---------------- | ------------------- | ----------------------------------------- |
| `1.3.0.dev0`     | `1.3.0`          | `1.4.0.dev0`        | the release shipped; move on              |
| `2.0.0.dev0`     | `1.3.0`          | `2.0.0.dev0`        | a base raised on purpose is never lowered |
| `1.4.0.dev0`     | `1.3.1` (hotfix) | `1.4.0.dev0`        | a patch does not take the line backwards  |
| `0.0.3.dev0`     | `0.0.3` (hotfix) | `0.0.4.dev0`        | `next = "patch"`: the hotfix took 0.0.3   |

### A hotfix

```shell
inv gitflow.hotfix-start --bump patch       # from main: checkout, fetch, tag check, hotfix/1.3.1, bump to 1.3.1
# ... the fix ...
inv gitflow.hotfix-finish                   # push, PR into main (merge commit)
inv gitflow.hotfix-finalize                 # tag v1.3.1 on main, then sync
```

Straight to the final version; `--rc` opts into a candidate cycle. Finalize asks **origin** which
`release/*` is in flight and syncs into it, or into `develop` when there is none. Either way:

- **into `develop`:** its version stays `1.4.0.dev0`. A hotfix does not move the development line,
  except where that goes on by patches and the hotfix has taken its number.
- **into an open `release/1.4.0`:** it keeps `1.4.0rcN`. The merge may bring `1.3.1` along; the
  later version is restored, so the candidate is never renamed to a patch.

A hotfix's sync PR **must be merged before the next release starts**: a release cut from a `develop`
that lacks it would ship without the fix. The start refuses.

### A support line

```shell
inv gitflow.support-start --version=1.2.x --base=v1.2.0       # refused unless the base is on main
git push -u origin support/1.2.x                              # protect it exactly like main
inv gitflow.support-hotfix-start --support=1.2.x --bump=patch # support-hotfix/1.2.x/1.2.1
inv gitflow.support-hotfix-finish --support=1.2.x             # PR into support/1.2.x
inv gitflow.support-hotfix-finalize --support=1.2.x           # fetch, ff-only, tag v1.2.1, push, delete
```

**A support line never reconverges.** No sync, no development version, nothing touches `develop` or
`main`. The mainline's next release still counts from the mainline (a support tag is for a while the
highest on the machine, and the lab pins that the release after it is unaffected). The same tasks
are in `trunkflow.*` for a trunk repository.

### Local mode

`--local` on a `*-finish` does the whole thing in one step with direct merges, for a repository with
nothing to protect: `git checkout main`, `git merge --no-ff`, `git tag`, `git checkout develop`,
`git merge --no-ff`, then the same version settling as a sync, then `git branch -d`. `--push` also
pushes. It has none of the PR stops, so it has none of the squash risks.

## Trunk

### Unprotected trunk (the owner pushes straight to `main`)

```shell
inv trunkflow.cut --bump minor     # clean tree, in sync with origin, bump + commit + tag, NOTHING pushed
inv release.push-tag               # git push origin main ; git push origin v<ver>   (the release gate)
inv release.create                 # a GitHub Release, if one is wanted
```

### Protected trunk (a ruleset requires a pull request)

```shell
inv trunkflow.cut --bump minor --pr    # git checkout -b release/<ver>, bump WITHOUT tagging, push, gh pr create
# merge the PR on GitHub, any method: a trunk has nothing to bring the release back into
inv trunkflow.finalize                 # from release/<ver>
```

`finalize` runs: `gh pr view ... state` (must be `MERGED`) · `gh pr view ... mergeCommit` ·
`git tag --list v<ver>` · `git fetch origin main` · `git checkout main` ·
`git merge --ff-only origin/main` · `git tag v<ver> <merge commit>` · `git push origin v<ver>` ·
delete the release branch.

**The tag goes on the pull request's own merge commit, not on the trunk's tip.** If another PR
merged before you ran `finalize`, the tip holds work nobody reviewed for this release; a tag there
is the wrong-commit tag. The lab merges an extra commit first and checks the tag does not contain
it.

No development version on a trunk: it is always shippable and its file names the last release, so a
build after it is stamped by `version.set-dev`.

## What goes wrong, and the exact way out

Each entry: what you see, why, and the commands. They are ordered by how often they happen.

### A sync was squashed, or never merged

**You see** `release-start` refuse: _"develop does not contain main"_.

**Why.** After a release (or a hotfix) `main`'s tip must be an ancestor of `develop`. A sync PR
merged as a squash leaves `develop` with the same content and no ancestry, so release two finds a
merge base that predates release one and conflicts on the version line at its own pull request. An
unmerged sync or an unsynced hotfix looks the same, and for a hotfix the fix would be missing from
the release.

**If it was never merged:** merge `sync/v<tag>` into `develop` with a **merge commit**.

**If it was squashed**, merge `main` into `develop` once, through a branch because `develop` is
protected:

```shell
git fetch origin
git checkout -b repair/main-into-develop origin/develop
git merge --no-ff origin/main          # conflicts on the version line only
# keep the LATER version in pyproject.toml, uv.lock and every Chart.yaml (develop's X.Y.0.dev0)
git add -u && git commit --no-edit
inv semver.verify
git push -u origin repair/main-into-develop    # PR into develop, MERGE COMMIT
```

The lab runs the merge, settles the version-only conflict with `syncback.resolve_version_conflicts`,
and then starts a release from the result.

### A release was squashed into the trunk

**You see** `release-finalize` refuse: _"was squashed or rebased into main"_. Nothing was tagged.

**Why.** A squash makes the branch's commits unrelated to the trunk's, so `main` does not contain
them and the next release meets a merge base from the beginning of history.

**Best:** allow merge commits on `main` ([the ruleset](#protecting-the-branches)), then undo and
redo the merge. GitHub cannot merge the same pull request twice, so it takes a new one from the same
branch:

```shell
# on main, through a pull request if it is protected: revert the commit the squash put there
git checkout release/<ver>
inv gitflow.release-finish              # opens the new pull request; merge it with a MERGE COMMIT
inv gitflow.release-finalize
```

**If it is already merged and cannot be undone**, carry on knowingly:

```shell
inv gitflow.release-finalize --allow-squash
```

The lab shows what that costs. The sync conflicts on the version line only, which is settled, when
`develop` did not re-edit anything the squash carried; the sync PR (merged with a merge commit) then
brings the squash commit into `develop` and the next release is clean. If `develop` did re-edit a
carried line, the sync stops: see the next entry.

### The sync stops on a conflict that is more than a version

**You see** `release-finalize` or `hotfix-finalize` raise _"conflicts in more than a version line:
<files>"_.

**State, exactly:** the tag is pushed, the checkout is back on `main`, no `sync/` branch exists, no
merge is in progress, and the release/hotfix branch is **kept**. Only the way back into `develop` is
open.

```shell
git checkout -b sync/v<tag> origin/develop   # or origin/release/<ver> when a hotfix goes into a release
git merge v<tag>                        # resolve each file; for a version line keep either one
git add <files> && git commit --no-edit
git checkout release/<ver>
inv gitflow.release-finalize            # takes the branch from here: version, push, PR, clean-up
```

The re-run recognises `sync/v<tag>` because it contains the tag, here or on origin, so it never cuts
it again and never discards the resolution. It puts the version file on the right line and opens the
pull request with the same description as any other sync, in which pr-scribe shows how the conflict
was resolved.

### `main` was merged into `develop` by hand

**You see** `inv semver.verify` fail on `develop`: _"not a development version"_ and _"not above the
latest release"_. The merge took the released number onto the branch that holds unreleased work.

```shell
inv semver.set-next        # writes X.(Y+1).0.dev0 in one commit; never lowers a base raised on purpose
git push                   # through a PR if develop is protected
```

Run `semver.verify` in CI on every pull request and this is caught in the PR that carried it,
instead of by a release that collides with a tag.

### A release was refused for its version

| **Message**                           | **Meaning**                                        | **Do**                                             |
| ------------------------------------- | -------------------------------------------------- | -------------------------------------------------- |
| _below develop's development base_    | a patch cut from a develop that promises a minor   | `--bump=minor`, or ship it as a hotfix             |
| _not above the latest release_        | the last sync was never merged                     | merge it, or `inv semver.set-next`                 |
| _below what has been merged since v…_ | a commit recorded `Impact: minor` or `major`       | start with the larger `--bump`, or fix the trailer |
| _v… already exists_                   | develop is behind a release `main` already shipped | merge the missing sync                             |
| _is open and will ship as v…_         | a release and a hotfix would share one number      | put the fix on the release, or ship the hotfix     |

### A branch was abandoned, or a finalize ran too early

- **Abandoned release or hotfix:** nothing reached `develop` or `main`, and the next start refuses
  with _"already exists"_ and both ways on: check the branch out and carry on, or close its pull
  request, delete it on origin and `git branch -D` it. It deletes nothing itself, since the branch
  may hold fixes nobody else has. The number was never tagged, so the next start computes it again.
  Candidate tags stay, because what they published cannot be taken back, and the new cycle's first
  candidate is the number after the last of them.
- **`finalize` before the PR merged:** refused by the PR state check, before anything is fetched.
- **A tag on the wrong commit:** `git tag -d <tag>` · `git push origin :refs/tags/<tag>` · re-tag ·
  push. Clones that fetched it keep the old one. If a tag-triggered publish already ran, the version
  is burned: ship the next patch and leave the wrong tag in place.

### A candidate tag already exists

`release-candidate` checks `v<ver>rcN+1` first and refuses. Someone tagged it by hand, or a retry
ran twice; list with `git tag --list 'v<ver>rc*'` and continue from there.

## Protecting the branches

GitHub enforces the merge method **per target branch** with a ruleset, and requires checks with
branch protection. Verified on a throwaway repository: GitHub refused a merge commit into a branch
whose ruleset allowed only squash, and a squash into one that allowed only merge commits.

**Do not paste what follows: run it.**
`inv protect.apply --model gitflow --main-checks check,guard --develop-checks check` sets the
repository settings and creates or updates the rulesets below (`--model trunk` for a protected
trunk, `--dry-run` to print what would be sent), and `inv protect.status` reads them back and exits
non-zero naming each difference, so it can gate a release. It is idempotent, never deletes a ruleset
it does not know, and puts the required checks in the ruleset (`strict` off) rather than in classic
branch protection. Applied to a real repository on 2026-12-22 it left two rulesets after two runs,
GitHub refused a direct push to `develop` (`push declined due to repository
rule violations`), and a
feature pull request into `main` was `BLOCKED` by the failing `guard` check while `check` passed.
The JSON and the `gh api` calls below are what it sends, kept as the reference for a repository that
cannot run it.

**When small things go to `develop` without a pull request**, a plan, a note, a one-line fix, add
`--develop-direct`. `develop` then refuses only a force push and its own deletion, and work still
comes by pull request because that is agreed, not because GitHub insists. The default requires one,
since a team wants that and a sole owner has to say otherwise. It cannot be combined with
`--develop-checks`: a required check refuses a direct push, which has no run yet. `protect.status`
takes the option too and says when a branch is stricter or looser than wanted.

**Repository settings:** allow merge commits and squash merges, disallow rebase, and turn on
_Automatically delete head branches_.

```shell
gh api -X PATCH repos/OWNER/REPO -f allow_merge_commit=true -f allow_squash_merge=true \
  -f allow_rebase_merge=false -f delete_branch_on_merge=true
```

**A ruleset per branch** (`gh api -X POST repos/OWNER/REPO/rulesets --input ruleset.json`), with an
empty bypass list so the owner is bound too:

```json
{
  "name": "main-takes-merge-commits-only",
  "target": "branch",
  "enforcement": "active",
  "conditions": { "ref_name": { "include": ["refs/heads/main"], "exclude": [] } },
  "bypass_actors": [],
  "rules": [
    {
      "type": "pull_request",
      "parameters": {
        "required_approving_review_count": 0,
        "dismiss_stale_reviews_on_push": false,
        "require_code_owner_review": false,
        "require_last_push_approval": false,
        "required_review_thread_resolution": false,
        "allowed_merge_methods": ["merge"]
      }
    }
  ]
}
```

| **Branch**                    | **`allowed_merge_methods`** | **Because**                                                                             |
| ----------------------------- | --------------------------- | --------------------------------------------------------------------------------------- |
| **`main`** (gitflow)          | `["merge"]`                 | only a release or a hotfix lands here, and it must be a merge commit                    |
| **`develop`**                 | `["squash", "merge"]`       | features squash, but the **sync** is a merge commit, and a ruleset sees the target only |
| **`support/*`**               | `["merge", "squash"]`       | a patch PR: either is fine, it never reconverges                                        |
| **`main`** (trunk, protected) | `["squash"]`                | nothing reconverges, so the simplest history is the right one                           |

**On `develop` the ruleset cannot tell a feature from a sync**, because it matches the target branch
and not the head. The choice belongs to whoever merges: a squash for a feature, a merge commit for a
`sync/*` PR. A tool that merges for you has to pick by the head branch, which `pr_scribe.py merge`
does; by hand it is `gh pr merge --merge`. `*-finalize` prints whichever of the two applies.
`release-start` refuses to begin from a `develop` that lacks `main`, which is how a squashed sync
shows itself.

**Required checks** (classic branch protection; `strict` off, so the trunk is not "behind" after
every release):

```shell
gh api -X PUT repos/OWNER/REPO/branches/main/protection --input - <<'JSON'
{"required_status_checks": {"strict": false, "contexts": ["check", "guard"]},
 "enforce_admins": false, "required_pull_request_reviews": null, "restrictions": null}
JSON
```

**Why `strict` is off on `main`:** with it on, GitHub shows `BEHIND` on every release PR after the
first, because each release merge advances `main`. Measured on the rehearsal: a merge-commit release
leaves the next one `MERGEABLE`, but `BEHIND` under strict. The required check is the job's own
name, so keep it short and stable (`guard`, not a sentence).

**A job that only lets a release or a hotfix reach `main`** (its name is the required context):

```yaml
guard:
  if: github.base_ref == 'main'
  runs-on: ubuntu-latest
  steps:
    - run: |
        case "$HEAD" in release/*|hotfix/*) ;; *) echo "only a release or a hotfix goes to main"; exit 1 ;; esac
      env:
        HEAD: ${{ github.head_ref }}
```

And **`inv semver.verify` on every pull request**, which turns each version rule above from advice
into a failed check.
