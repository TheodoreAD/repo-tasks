# Release flow

How the two branching models are applied — `src/repo_tasks/gitflow.py` and
`src/repo_tasks/trunkflow.py` — what each flow does, why it is shaped that way, and where it can
leave you stuck. For what a version _number_ is and how it is written across python/docker/helm, see
[`versioning.md`](versioning.md). For **every operation as the exact git commands, the state each
leaves, and the way out of each failure**, see [`git-operations.md`](git-operations.md); this page
is the reasoning behind it.

## Two models ship, and a repo uses one

| model       | namespace     | for                                                                                 |
| ----------- | ------------- | ----------------------------------------------------------------------------------- |
| gitflow     | `gitflow.*`   | a repo with `develop`, staged releases, PRs, an rc cycle                            |
| trunk-based | `trunkflow.*` | `main` only, no release branch, no rc; direct, or `cut --pr` for a protected `main` |

They are alternatives, never both. Which one a repo uses follows from whether it has a `develop`
branch. This repo has one since 2026-12-26 and uses `gitflow`. The `-flow` suffix is the marker for
the class; see [`task-module-conventions.md`](task-module-conventions.md), "A shared suffix marks a
family of interchangeable modules".

[DECISION: a second namespace, not a mode flag on `gitflow.*`. The two are not near-duplicate trees
— gitflow is twelve tasks, trunkflow is one — so a `model = "..."` config key would leave ten task
names advertised in `inv --list` and inert in a repo with no `develop`, which is a least-surprise
failure. The existing PR-vs-local axis stays orthogonal to the model choice: a trunk repo can still
want a PR.]

### The trunk flow, end to end

```shell
inv trunkflow.cut --bump minor   # bump + tag, locally, nothing pushed
inv release.push-tag             # the release gate
inv release.create               # a GitHub Release, if one is wanted
```

A trunk whose ruleset **requires a pull request** cannot take the bump or the tag from there, so
`trunkflow.cut --pr` branches `release/<version>`, bumps without tagging and opens the PR, and
`trunkflow.finalize` tags the commit that PR left on the trunk once it is merged. Any merge method
works (a trunk has nothing to reconverge with), and the tag names the PR's own merge commit, not the
trunk's tip, which may have moved. See
[`git-operations.md`](git-operations.md#protected-trunk-a-ruleset-requires-a-pull-request).

Three commands rather than one, and the split is the design rather than an omission.

[DECISION: **`trunkflow.cut` pushes nothing by default.** Pushing the tag is what publishes across
this ecosystem — `requests`, `flask` and `httpx` all trigger their publish workflow on a tag push,
and PyPA's own guide tells you to push a tagged commit to publish. So a bump that pushed its own tag
would make publication a side effect of asking for a version number. `--push` opts back in for
someone who genuinely wants one command. Researched from those projects' own workflow files,
2026-09-04.]

[PITFALL: this repo proved the point on itself. `publish.yml` used to fire on `push: tags: v*` with
an **unconditional** TestPyPI job, so `inv trunkflow.cut` — as first written, pushing its own tag —
meant "upload to TestPyPI and queue a PyPI approval". The unit tests could not catch it, because
they mock every `c.run` and so know nothing about what a real push triggers. `publish.yml` is now
disabled at its trigger; see the header comment in that file for what re-enabling needs.]

**Re-check that before every tag push rather than remembering it.** The property that makes a tag
push cheap — no workflow in this repo triggers on tags — was once false here, and re-establishing it
costs one `rg` over `.github/workflows/`. That is the difference between a version number and a
publication, and it was confirmed again before pushing `v0.3.0` on 2026-09-08.

[PITFALL: **a `release:` line in a workflow is as likely to be a job name as a trigger, and they
mean opposite things.** `docker-release.yml` reads as though it fires on `release:`, which would
couple `inv release.create` to an image push; that `release:` is the job's name and the workflow is
`workflow_dispatch` only. A grep for `^  release:` finds both spellings at the same indent, so read
the block it belongs to rather than the line.]

[DECISION: both publication steps live in `release.py`, not in either flow, because neither is
specific to a branching model — gitflow tags `main` after a PR merges, trunkflow tags it directly,
and either tag is published identically. `release.push-tag` sends the branch first, then the tag, so
the tagged commit arrives under a ref rather than reachable only from a tag; it refuses a tag that
does not point at a commit on that branch, which is how a tag left on an abandoned branch would
otherwise ship as the release.]

### Which part to bump

Not SemVer's breaking-vs-non-breaking, which under `0.x` guarantees nothing anyway and would cost
judgement on every release. **Minor means the shipped surface moved; patch means it did not** — see
[`versioning.md`](versioning.md) for the enumerated surface. The question it answers is the one a
consumer actually has: whether they need to run `configs.pull` and read a diff, or can upgrade
without looking.

## Why raw git, not the `git-flow` binary

No mainstream python library does gitflow branch orchestration; the traditional answer is nvie's
`git-flow` / `git-flow-avh`, an external shell tool. Depending on it would add a system binary this
repo doesn't otherwise require — the assumed-on-`PATH` set is `git`, `ruff`, `pyrefly`, `dprint`,
`shfmt`, plus `gh` only when PR mode actually runs. Every step is therefore a plain
`c.run("git ...", echo=True)`, following nvie's branch-naming and merge-back conventions directly.

## The branch model

- `feature/*` branches off `develop` and merges back to `develop` only.
- `release/*` branches off `develop`; `hotfix/*` branches off `main`. Both finish by merging back
  into **both** `develop` and `main`, with the release tag created on `main`.
- `support/*` branches off an old tag and never reconverges.

### Branch first, then bump — the order matters

The release/hotfix branch is cut **first, unbumped**, off its base; the version bump commit is made
**on the branch itself**, after it exists. This is nvie's own order, and the reason is failure
behavior: bump-the-base-then-branch leaves a stray bump commit sitting on `develop`/`main` when a
release is abandoned, with no release branch to show for it.

That ordering is why `version.py` exposes `next_version(current, part)` as pure arithmetic — the
branch has to be _named_ before the real, file-writing `bump` runs on it. See
[`versioning.md`](versioning.md#why-next_version-is-hand-rolled) for why hand-rolling that one
computation is safe.

An earlier implementation had this backwards and bumped on whatever branch happened to be checked
out. The regression test that pins it asserts the full call _order_, not just the tail of the call
list — asserting the tail is precisely why the original tests missed the bug.

## PR mode (default) vs. local mode

A protected `main`/`develop` rejects a direct push outright, merge or no merge. A single-person repo
has nothing to protect against and gains nothing from the ceremony. Both are real, so both exist:

- **PR mode** (default, needs `gh`) — the primary path for every `*_finish`.
- **Local mode** (`local=True`) — direct merge and optional push. For a single-person repo, or fast
  local testing with no `gh`, no network, and no waiting on a reviewer.

GitHub only. No GitLab/Merge Requests support, deliberately.

### A release from a second worktree

Git lets one worktree at a time have a branch, and a repository worked on in several usually keeps
`develop` in the first. So PR mode never needs the checkout of a branch another worktree has:

- **A start** (`release`, `hotfix`, `support-hotfix`) checks out the commit of its base, detached,
  runs its checks there and cuts the branch. A refusal puts the worktree back where it was. A base
  that is only behind origin's is passed over: the branch is cut from `origin/<base>`, the start
  says so, and the other checkout is not touched. One where each side has commits the other lacks is
  refused, naming the checkout to merge in (`git -C "<path>" pull --no-rebase ...`).
- **A finalize** leaves the trunk's own checkout alone, tags `origin/main` by name and says which
  checkout is now behind. After a sync that stops on a conflict, the worktree is back on the release
  branch and not on `main`.
- **Local mode** merges into both branches directly, so it does need them, and git refuses there.

[DECISION: detached, not `git checkout -b release/<version> develop` in one step. The version, and
with it the branch's name, is read from the files of `develop`, a workspace's included, so they have
to be in the working tree first; and cutting the branch before the checks would leave one behind
after every refusal. (2026-12-25)]

[DECISION: a stale base held elsewhere is cut from origin's, not refused. Pull requests merged on
the host leave that checkout behind every time, and a session held to its own worktree may not pull
it, so the 0.19.0 and 0.20.0 releases waited for one that could. A checkout of its own that is
behind is still refused: there the pull is the caller's to run. (2026-12-31)]

### PR mode is two steps, because it has to be

A real PR needs human review before it merges, so `*_finish` cannot complete synchronously:

| task                                       | does                                                                                                          |
| ------------------------------------------ | ------------------------------------------------------------------------------------------------------------- |
| `feature_finish(name)`                     | push branch, open PR against `develop`, stop. Nothing further — a feature has no version or tag to finalize.  |
| `release_finish()` / `hotfix_finish()`     | drop the rc if there is one, push branch, open PR against `main`, stop. **No tag yet, no develop merge yet.** |
| `release_finalize()` / `hotfix_finalize()` | run _after_ a human merged that PR, from the same branch.                                                     |

`*_finalize` does: confirm the PR is `MERGED` (`gh pr view`, see "Known bad states") →
`git fetch origin main` → **refuse if the PR was squashed**
(`git merge-base --is-ancestor HEAD
origin/main`) → `git checkout main` →
`git merge --ff-only origin/main` → tag `origin/main` → push the tag → **cut `sync/<tag>` from the
target** (`develop`, or for a hotfix an open `release/*`) and merge the tag into it → settle the
version file → open a **second** PR into that target.

The `--ff-only` is deliberate: it fails loudly if history diverged unexpectedly rather than silently
overwriting.

[DECISION: **the sync branch is cut from the target and the tag is merged into it**, where it used
to be cut from the trunk. A branch cut from the trunk proposes "replace `develop` with `main`", and
its version line is the released number sitting on a branch that holds unreleased work. Cut from
`develop`, it proposes "`develop` plus what shipped", the version is settled by one rule (the later
version wins, and `develop` never ends below the development version after the tag), and a conflict
that is only a version line is no longer a manual step. `src/repo_tasks/syncback.py`.]

[DECISION: **releases, hotfixes and syncs merge with a merge commit; features squash.** The strategy
lab measured every combination: with merge commits the next release merges cleanly whatever
`develop` did in between; with a squashed release or a squashed sync it conflicts on the version
line (and on every file when `main` is nearly empty). `*_finalize` refuses a squashed release unless
`--allow-squash`, and `release-start` refuses a `develop` that does not contain `main`. A repository
that squashes features needs a ruleset per target branch, see
[`git-operations.md`](git-operations.md#protecting-the-branches).]

`push` is accepted by `*_finish` but only means anything for `local=True` — PR mode always pushes,
since that is what makes the PR possible.

#### What the strategy lab measured, and the two syncs it rejected

One release, then a second after `develop` moved on, in local repositories (2026-12-22). `sync-main`
is the `sync/<tag>` merge this package makes, `sync-ours` merges `main` letting `develop` win every
conflicting hunk, and `sync-release` merges the release branch as nvie describes.

| **Release entered by** | **Sync**       | **develop idle**            | **develop edits the same lines** | **first release, `main` nearly empty**  |
| ---------------------- | -------------- | --------------------------- | -------------------------------- | --------------------------------------- |
| **squash**             | none           | release 2 conflicts         | release 2 conflicts              | release 2 conflicts                     |
| **squash**             | `sync-main`    | clean                       | **the sync conflicts**           | **the sync conflicts, every file**      |
| **squash**             | `sync-ours`    | clean                       | clean                            | clean, **and the version bump is lost** |
| **squash**             | `sync-release` | sync clean, release 2 fails | release 2 conflicts              | release 2 conflicts                     |
| **merge commit**       | any, or none   | clean                       | clean                            | clean                                   |

A merge commit is what nvie's `--no-ff` already is: the release branch's commits become ancestors of
`main`, so the merge base of the next release is right. **`sync-ours` is rejected, not merely
unbuilt**: it hides the conflict by dropping whatever only `main` had, which for a hotfix is the fix
and for a first release is the version bump. When a sync conflicts on more than the version line it
stops and prints the recovery (keep `develop`'s content, take the release's version line).
`sync-release` is rejected because it leaves the squash commit off `develop`'s history, so the next
release still meets a stale merge base. The same shape was seen on GitHub: a squash-merged release
0.1.0 left release 0.2.0 `CONFLICTING` with the seed commit as merge base, and a release merged with
a merge commit left the next one `MERGEABLE`. Strict "require branches to be up to date" on `main`
shows that next release as `BEHIND`, which is why the protection leaves it off.

### Why `sync/<tag>` instead of reusing the release branch

Many GitHub repos auto-delete a branch the moment its first PR merges. Reusing the original
`release/*`/`hotfix/*` branch for the second PR would break silently on exactly those repos, so
`*_finalize` cuts a fresh `sync/<tag>` branch, from the target branch.

### What the sync pull request says, and the two optional skills

With the `pr-scribe` skill installed, `*_finalize` has it describe the sync
(`describe --kind back-merge`, then its own `check`) and opens the pull request with that text. The
merged parents were each reviewed in their own pull requests, so what a reviewer needs to see is the
**residue**: what the branch changed beyond the merge itself, a settled conflict or the version
line. Nothing else can say it, and the one-line body never did. The title is
`Merge v<ver> into <target>` with or without the skill.

[DECISION: **neither `pr-scribe` nor `release-herald` is a requirement.** `skillscripts.py` looks
for a script (`REPO_TASKS_PR_SCRIBE` / `REPO_TASKS_RELEASE_HERALD` if set, else `.agents/skills/`
and `.claude/skills/` in the repository, else the same two under the home directory), and a task
that finds none does what it did before and says in one line what it left out. A variable naming a
missing file switches the skill off rather than falling through to another copy. A package
dependency was not an option: a skill is a folder of files an agent's installer copies, with no
distribution to depend on.]

[DECISION: **a description that cannot be written never stops the sync.** The tag is public by the
time it is tried, so the pull request opens with the one-line body and the next steps print the two
commands that repair it. Refusing would leave a published release with no way back into `develop`
over a piece of prose.]

The last steps `*_finalize` prints are the sync's merge command
(`pr_scribe.py merge <N> --wait 600`: right after opening, the checks are pending and a merge
without a wait is refused) and the one that drafts the GitHub release. After a hotfix went into an
open release there is one between them, which brings that release's branch and pull request up to
date. For the draft, with `release-herald` that is
`herald.py publish --tag <tag> --notes-from-pr <N>`, where N is the pull request that **shipped**
(the notes are proposed there), not the sync's; without it, `inv release.create --draft`. No release
is created by the task.

### Every stopping point prints what to run next

Any command that stops short of "the whole flow is done" — because a PR needs a human, or because a
guard clause tripped — prints the next command via `nextsteps.next_steps(*lines)`, rather than
leaving the caller to read source. This is a general convention, not a gitflow-local one; see
[`task-module-conventions.md`](task-module-conventions.md#stop-loudly-and-say-what-to-run-next).

## The release-candidate cycle

A release is staged before it ships, and staging needs a real artifact with a real version. The
cycle lives on the release branch, nvie's canonical shape with one addition — a tag per candidate:

1. `release_start --bump minor` cuts `release/X.Y.0` and bumps to `X.Y.0rc1` (no tag). The branch is
   named after the _final_ version it will ship, from the start.
2. `release-candidate`, as many times as staging needs: bumps `rcN` → `rcN+1`, tags `vX.Y.0rcN+1`
   **on the release branch**, pushes branch and tag. The tag is what the tag-triggered workflows
   build from (`publish.yml` sends an rc to TestPyPI only, never the real index). The first
   candidate is `release_start`'s own rc1 — tag it by hand if it should be built, or cut rc2.
3. `release_finish` bumps to the final `X.Y.0` as its first step (one more commit on the branch),
   then proceeds as before. `main` receives the final version and `*_finalize` tags it `vX.Y.0`.

**The pull request can be open for the whole cycle.** `release-candidate --open-pr` opens it as a
draft, so every candidate is reviewed in one place and none can be merged by accident;
`release-finish` updates that pull request and marks it ready instead of opening one. While it is
open, each candidate's push is followed by `pr_scribe.py refresh <N>` and
`herald.py propose --pr <N> --refresh`, so the description and the proposed release notes describe
the head that was pushed. `release-push` does the same for a fix pushed between candidates.

[DECISION: **a refresh never fails the task.** Its exit 1 (the words need a person) or 2 (it could
not run) is printed as a next step with the command, because the push it follows is already public
and running `release-candidate` again would cut another candidate.]

**A `--body-file` pr-scribe wrote is sealed and checked, and a failed check stops before the push.**
Dropping the candidate suffix is a commit, so a description written before `release-finish` is
always one commit behind; `seal` re-derives its computed parts for the head that will be reviewed.
`release-candidate --open-pr` checks before it cuts the candidate, so a refusal leaves no tag, and
seals again after. The title is the one the description holds unless `--title` says otherwise. A
file written any other way is used as it is.

A hotfix goes straight to its final version by default — it ships as soon as it is reviewed — and
`hotfix_start --rc` opts into the same cycle; `release-candidate` accepts a `hotfix/*` branch for
that. A support patch never has a candidate. The rc tags stay on the branch's history, which after
the sync merge is reachable from `develop` too; `_require_tag_absent` checks each candidate's tag
before cutting it, the same guard as the final's.

A repo that does not want a release branch at all wants `trunkflow`, not a lighter gitflow — see
"Two models ship, and a repo uses one" above. A lighter gitflow (release straight from `develop`, or
rc tags cut on `develop`) was considered and not built.

## The hotfix redirect

Quoting nvie directly: _"when a release branch currently exists, the hotfix changes need to be
merged into that release branch, instead of develop."_ Both modes implement this —
`git for-each-ref
refs/heads/release/*`, and a raise if more than one release branch is open, since
that is ambiguous and this repo's model assumes at most one release in flight.

The `for-each-ref` format string must stay **double**-quoted (`"%(refname:short)"`). Unquoted, the
bare parentheses break the shell that `c.run` invokes through — a real bug found in a dry run. It
was single-quoted until 2026-12-13, which bash reads as a string and cmd.exe does not: the quotes
stayed in every name (`'main'`), so `release.push-tag` refused a tag that really was on main. Double
quotes are inert in bash (`%` and `(` are not special there) and are stripped by cmd.exe; measured
on both.

## Known bad states and how to get out

### Version-line merge conflict during a hotfix redirect

**Settled by the task now.** A hotfix redirected into an in-flight release branch used to conflict
on the version line whenever both had bumped it, and the recovery was by hand (keep the release's
higher version in every file the bump wrote). `*_finalize` now cuts the sync branch from the release
branch and merges the tag into it; a conflict whose every block is a version line is settled by the
later version (`syncback.resolve_version_conflicts`, PEP 440 and SemVer spellings, so
`pyproject.toml`, `uv.lock` and `Chart.yaml` alike), and a merge that did not conflict but moved the
file to the patch number is put back on the candidate. Anything that is more than a version aborts
cleanly and prints the by-hand recovery:
[`git-operations.md`](git-operations.md#the-sync-stops-on-a-conflict-that-is-more-than-a-version).
`test_a_hotfix_during_an_open_release_goes_into_the_release_and_keeps_its_candidate_version` drives
it against real git, and the twin test still drives it against GitHub.

### A hotfix's sync PR opened into a release that already shipped

This one comes from repo-tasks before 2026-09-28, not from your own actions. PR mode's `*_finalize`
left the finished `release/*` branch in the clone, and `hotfix_finalize` picked its sync PR's target
from local branches. So in a clone that had finished one release, the next hotfix's sync PR went
into that shipped release, and the fix never reached develop. Reproduced against the twin before the
fix: hotfix 0.8.1's sync PR opened into `release/0.8.0`.

Now `*_finalize` deletes the finished branch locally and on origin, and `hotfix_finalize` asks
origin which release is in flight.
`test_hotfix_after_a_finished_release_in_the_same_clone_syncs_into_develop` pins it. To recover a PR
opened by an older version, retarget it before merging, then clear what was left behind:

```shell
gh pr edit <number> --base develop
gh pr merge <number> --merge
git branch -D release/<shipped version>
git push origin --delete release/<shipped version>
```

The retarget was done on the twin to clean up the reproduction, and `develop` came out containing
the hotfix tag.

### A start refused because the base is behind origin

`release_start`, `hotfix_start` and `support_hotfix_start` fetch their base and refuse when the
local copy is behind origin's. Without the check, a clone that had not pulled cut its branch from an
old commit and nothing said so. Run the `git pull --ff-only origin <base>` the message names, then
re-run the task. Offline, or with no `origin`, the check is skipped, and a failed fetch says so.

### Abandoning a release or hotfix branch

The cheap one, by construction: branch-then-bump means `develop`/`main` never received anything. The
version number was never tagged, so it stays available and the next `release_start` computes it
again. While the branch exists, that start refuses and prints both ways on, carry on with it or give
it up (close its PR, `git push origin --delete release/<v>`, `git branch -D release/<v>`), and
deletes nothing itself.

[DECISION: **candidate tags of an abandoned cycle stay.** A tag-triggered workflow may have
published them, which cannot be taken back, so no printed recovery deletes one. The next cycle's
first candidate is the number after the last tagged one instead.]

### `*_finalize` run before the PR merged

Refused by `_require_merged_pr`: `*_finalize` asks `gh pr view <branch> --json state` first and
stops unless it reports `MERGED`, before fetching or touching `main`. The task is guarded because
the failure was silent, not loud — `git merge --ff-only origin/main` succeeds trivially whenever
local and remote `main` already agree, so an early `_finalize` used to tag the _old_ tip and push
that tag, which is the next state below. The guard reads the PR's state rather than checking
ancestry because a squash or rebase merge leaves no ancestry for `git merge-base --is-ancestor` to
find; `gh` is already a PR-mode requirement, so it costs nothing new.

[PITFALL: this guard did not exist until 2026-08-25. On a repo where `*_finalize` ran early before
that, look for a tag pointing at a commit that is not the merge — `git log -1 <tag>` — and treat it
as the wrong-commit case.]

### A tag on the wrong commit

Moving a tag is only clean while nobody else has it. Locally: `git tag -d <tag>`,
`git push origin :refs/tags/<tag>`, re-tag the right commit, push again. Every clone that already
fetched keeps the old one — git does not update a tag that moved on the remote without
`--force`/`--prune-tags` — so on a shared repo tell people, or expect stale tags.

**If a tag-triggered publish already ran, the version is gone, not the tag.** `publish.yml` fires on
`v*`; a wrong tag that reached PyPI has burned that version number permanently (a PyPI release can
be deleted but its number can never be re-uploaded). The recovery there is not moving the tag but
shipping the next patch version with the right content, and leaving the wrong tag in place so the
history says what actually happened. GHCR image tags and OCI chart versions _can_ be overwritten,
but a consumer that already pulled by tag will not notice.

### `sync/<tag>` PR closed without merging

`main` is tagged and released; `develop` still carries the pre-release version. Nothing breaks
immediately — which is the problem: the next `release_start` computes its version from `develop`'s
stale number and lands on one `main` already shipped. `_require_tag_absent` catches that at start
time (`git tag --list v<next>` non-empty) and refuses before cutting a branch, naming the missing
sync PR. It reads the _local_ tag list: on the machine that ran `*_finalize` the tag is there; on
another clone it is there once that clone has fetched `main` since the release (git auto-follows
tags into fetched history), so a stale clone that skipped fetching can still get past it.

Recovery is re-creating what `*_finalize` did: `git checkout -b sync/<tag> origin/develop`,
`git merge <tag>`, `inv semver.set-next` if the merge left the released version in the file
(`inv semver.verify` says so), push it, open a PR into `develop` (or into the open `release/*`
branch for a hotfix — the redirect rule applies to the retry as much as to the original), merged
with a **merge commit**. There is no task for this on purpose: the merge itself is the PR stage a
team cannot automate. Since 2026-12 `release_start` also refuses outright when `develop` does not
contain `main` (a sync never merged, squashed, or a hotfix that never arrived), so the stale number
is no longer the only symptom.

[DECISION: both guards read state that already exists (`gh`'s PR state, the local tag list) instead
of tracking flow progress in a file. The tool stays stateless — `<support>` is passed explicitly at
every step for the same reason — and a guard that reads reality cannot drift from it the way a
marker file can.]

## `support/*`: long-lived maintenance lines

`support_start(version, base)` is a single `git checkout -b support/<version> <base>` — start only,
**no finish or merge-back** — after checking that `<base>` is on the trunk, which nvie's tool
requires and this package did not check. The same four support tasks are in `trunkflow.*` for a
trunk repository. That matches the scope of nvie's own `git-flow` tool for this branch type, and the
reason is structural: a support branch is a permanently diverging maintenance line for an old
release (`base` is normally an old tag like `v1.4.0`), not a short-lived branch that reconverges.
Merging it back would pull old-line code forward into new development.

Attribution worth keeping straight: `support` branches are **not** in nvie's original article, which
documents only feature/release/hotfix. They are a feature of his companion `git-flow` CLI tool
(`git flow support start <release> <base>`, where the base must be a commit on `master`), which is
itself thin on semantics beyond that.

### Patching a support branch

A support branch ships artifacts to production exactly like `main`, so it needs protecting exactly
like `main` — a direct push/commit does not work any more than it would against a protected `main`.
An early design assumed patching needed "no new machinery," just `version.bump` plus a plain
`git tag`; that was wrong.

`support_hotfix_start` / `support_hotfix_finish` / `support_hotfix_finalize` give it the same
PR-mode-primary, two-step shape as a regular hotfix, reusing `_open_pr`/`_next_steps`. Two real
differences, both because a support line is already permanently diverged:

- **No `develop` merge at all.**
- **No release-branch redirect check** — that redirect keeps an active mainline release in sync,
  which has nothing to do with an isolated support line.

Branch naming is `support-hotfix/<support>/<version>`. The `<support>` segment is load-bearing:
`support_hotfix_finish`/`_finalize` need to know which support branch a patch belongs to without any
persisted state, and this tool is stateless throughout — `<support>` is passed explicitly again at
finish and finalize time rather than being remembered.

## What has and hasn't been exercised for real

**Against real git, every flow:** `tests/integration/test_gitflow_lab.py` (see
[`test-tiers.md`](test-tiers.md)) runs the first and second release in both shapes of `main`, a
candidate cycle with a fix, a squashed release and a squashed sync (and what each costs), a hotfix
alone, during a release and before one, a careless merge of `main` into `develop`, support lines in
both models, and a protected trunk. **Against GitHub itself:** the twin below. The two overlap on
purpose: the lab is fast to change and exact about git, the twin is the only thing that knows what
GitHub does.

Verified across four dry-run rounds against scratch repos, with a local **bare** repo standing in
for `origin`: branch-then-bump ordering, the hotfix redirect (including the expected conflict), tags
landing on the correct commits, `main`/`develop` converging, `*_finalize`'s fetch → ff-only → tag →
push → `sync/<tag>` sequence, and `support_hotfix` in both modes.

Those dry runs stopped at the `gh pr create` calls, since `gh` refuses a bare remote with
`none of the git remotes configured for this repository point
to a known GitHub host`.
`tests/integration/test_gitflow_twin_integration.py` closes that gap against a protected GitHub
repo. It covers:

- feature, release with a candidate, and hotfix, each through `*_finish`, a real `gh pr merge` and
  `*_finalize`;
- the release twice: merge-committed, and squash-merged, which is refused before anything is tagged
  and goes on only with `--allow-squash`;
- the hotfix redirect into an open release branch, whose sync PR is mergeable as opened and leaves
  the candidate on its own version;
- the sync guard, in its real state: a sync PR left unmerged, so develop is behind main;
- a reused feature name resolving to its newer open PR;
- finalize deleting the finished branch locally and on origin, and a hotfix after a finished release
  in the same clone syncing into develop;
- a start refusing a base that is behind origin;
- a draft opened with a candidate, which GitHub refuses to merge, edited and made ready by
  `release-finish`.

All thirteen green 2026-12-22 against the tasks as they stand now (they were first green 2026-09-28,
against the model before the sync was cut from the target). Set
`REPO_TASKS_GITFLOW_TWIN=TheodoreAD/repo-tasks-gitflow-twin` to run it; without that it skips,
because it needs `gh auth` and leaves PRs and tags in a public repo.

The twin is
[`TheodoreAD/repo-tasks-gitflow-twin`](https://github.com/TheodoreAD/repo-tasks-gitflow-twin), a
permanent public repo seeded with a `pyproject.toml` and a `tasks.py` importing `repo_tasks.ns`.
`main` and `develop` carry a ruleset with an **empty bypass list**: changes go through a pull
request, with no required approvals, and deletion and force-push are blocked. A direct push is
therefore rejected even for the owner, unlike classic branch protection, which lets an admin through
with a warning. Tags carry no rule, because `*_finalize` pushes its tag directly.

### Why the twin is shaped this way

[DECISION: **permanent, not created and deleted per run.** Repeated create and delete cycles would
make GitHub's own soft-deletion and rename-cooldown behaviour a second source of failures, and
disposability buys nothing. Leftover state from a failed run, such as a stray branch, an unmerged PR
or an odd conflict, is kept for a human to read rather than cleaned away. Recovering a real messy
repo is how `gitflow.py`'s recovery paths and messages get better.]

[DECISION: **public**, because GitHub Free offers branch protection and rulesets on public repos
only. A private twin would need a paid plan to be protected, and protection is the point: it is the
one thing a bare local remote structurally cannot test. The seed is generic, so nothing sensitive is
exposed.]

[DECISION: **a ruleset with an empty bypass list, not classic branch protection.** The tests run as
the owner, and classic protection lets an admin push straight through with a warning. That is how
the owner's other personal repos behave, and it would let the exact failure the twin exists to
catch, a direct push instead of a PR, succeed silently. **0 required approvals**, because a sole
account cannot approve its own PR.]

[DECISION: **the tests derive their starting state from the twin.** A permanent repo accumulates
tags and branches, so nothing may assume a clean one. Versions are read off `develop`/`main` as they
stand, feature names are unique per run, and each test uses a **fresh clone**, so no test's outcome
depends on which ran first. The fresh clones are also why the tests first missed the one bug a
long-lived clone has: finished release branches left behind, see "Known bad states". A test now
builds that history inside one clone on purpose.]

What the runs showed beyond pass or fail:

- **A squash-merged release is the state a person recovers from, and the recovery works on GitHub.**
  GitHub merges the PR before the task can refuse, so the twin was left with the release on `main`,
  no tag and a `develop` that did not contain it. `release_finalize --allow-squash` from the kept
  branch tagged it, cut the sync from `develop`, merged the tag in without a conflict and settled
  the version to the next development version; the sync PR read `MERGEABLE` and `CLEAN` and merged
  with a merge commit. The same for a squashed hotfix.
- **A failed test leaves the twin dirty, and the next test refuses to start.** A squashed hotfix
  left `main` ahead of `develop`, so every later release start was (rightly) refused: "develop does
  not contain main". The failures after the first of a run are usually that cascade, so read the
  first.
- An earlier finding no longer holds: a squash-merged release's sync PR conflicted-free only while
  develop's version line was untouched, and develop now holds a development version that the sync
  moves.
- `gh pr view <branch>` prefers an **open** PR over an older merged one of the same name. That is
  the safe answer for `_require_merged_pr`, since an old merge cannot let finalize proceed past an
  unmerged new PR.
- Rebase merge was not driven. Nothing in `gitflow.py` depends on the strategy beyond the PR state,
  which held for squash and merge commits alike.

### Rehearsing a release on a throwaway repository

The lab and the twin prove the tasks. A rehearsal proves a **particular repository's** release: its
history, its checks, and what `pr-scribe` and `release-herald` write about it. Do one before a first
release, which is the odd one (no earlier tag, every file new, the whole history in one pull
request), and after changing the tasks or either skill. It needs GitHub, since the checks and the
rulesets are part of what is tested.

**Use one throwaway repository that exists for this, and reset it**, rather than making one per
trial. It is public, because rulesets need that on a free plan, so rehearse only what may be public.
Nothing depends on it and everything in it may be destroyed.

**Reset it to a copy of the real one:**

1. List its releases, tags, branches and rulesets, so that anything left from the last round is
   seen.
2. Delete its rulesets, which refuse the forced push:
   `gh api -X DELETE repos/<owner>/<throwaway>/rulesets/<id>`.
3. Delete its releases, drafts included, then every tag, then every branch but `main` and `develop`,
   which also closes the pull requests that were open.
4. From a clone of the real repository, `git push --force` `main` and `develop` **to the throwaway's
   full URL, never to a remote name**: this is the one command here that destroys something when it
   goes to the wrong place.
5. In a fresh clone of the throwaway, put the protection back with `inv protect.apply`, giving it
   the real repository's model and checks, and confirm it with `inv protect.status`.
6. List everything again and expect two branches, no tag and no release.

**Pin the commit under test.** Run repo-tasks at an exact commit, not at a branch, and write that
commit down beside the result, with the skills' own. Where the project's environment holds
repo-tasks, the pin belongs in the commit that is pushed at the reset, because `release-start`
refuses a dirty tree.

**The happy path**, with both skills installed:

1. `inv gitflow.release-start --bump minor`.
2. `pr_scribe.py describe` for the release branch, then `inv gitflow.release-finish --body-file`.
3. `herald.py collect --proposed` and `herald.py propose` on the release pull request. The throwaway
   has the commits and not the pull requests, so `--pulls-repo` names the real repository, and so
   does pr-scribe's `--repo` in step 2.
4. `pr_scribe.py merge` of the release, then `inv gitflow.release-finalize`.
5. The two commands it prints: the sync's merge, and `herald.py publish --notes-from-pr`.

It passes when a reviewer can read the description (about 500 words, without the one-line-per-member
list), the proposal reads as the release a user will see and is the draft's body, the sync merges
with no hand edit under the subject `Merge v<ver> into develop (#N)`, and `inv semver.verify` passes
on `main` and on `develop`.

**Then each unhappy path once, following what is printed and nothing else.** One that needs a step
the message does not name has failed, even if the release can be saved:

| **Path**                      | **How to cause it**                                                                            | **What it must print, and what following it must give**                                                                                                                              |
| ----------------------------- | ---------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **A sync that conflicts**     | change one line differently on the release branch and on `develop`, then finalize              | refused, checkout clean, steps ending in a second finalize; that opens a sync whose description names the file and the side kept, and `develop` ends on its next development version |
| **A candidate cycle**         | `release-candidate --open-pr`, a fix with `release-push`, a second candidate, `release-finish` | one draft that cannot be merged, whose description and proposal follow every push; ready after the finish; `propose` refuses after the merge                                         |
| **A hotfix during a release** | push the release branch, then ship a hotfix                                                    | the sync targets the release branch and leaves its candidate version alone; the steps say how to bring that branch up to date                                                        |
| **An abandoned release**      | `release-start` twice, once with the branch only local and once after `release-finish`         | refused with both ways on, and nothing deleted; each way works, and the next start goes through                                                                                      |
| **Finalize before the merge** | `release-finalize` with the pull request open                                                  | refused in one message, no tag                                                                                                                                                       |
| **A squash-merged release**   | allow squash on `main` for this, and squash it                                                 | refused, no tag; after the revert, a new pull request from `release-finish` and a merge commit, finalize goes through                                                                |

[PITFALL: **the suite was green while two of these were broken.** An abandoned branch ended in git's
own `fatal: a branch named ... already exists`, and a conflicting sync, resolved exactly as printed,
left `develop` holding the released version while `semver.verify` called the sync branch right. Both
were found 2026-12-22 by following the advice, which no test did. The lab's last section now takes
the commands out of each message and runs them, so a rehearsal is for what only GitHub and the
skills can show.]

### The protected trunk, on GitHub

`tests/integration/test_trunkflow_twin_integration.py`, against a throwaway repository whose `main`
carries a squash-only ruleset with an empty bypass list. Three tests, all green 2026-12-22:

- a direct push to `main` is refused with `GH013`, even for the owner;
- **the host, not the task, refuses a merge commit**
  (`Merge commits are not allowed on this
  repository`), so a protected trunk never reaches
  `--allow-squash`: there is no other method to be refused. The release was then squashed and
  finalized;
- **`finalize` tags the release pull request's own squash commit.** The release was merged first and
  another PR after it, so the trunk's tip held a file the release never reviewed; the tag was on the
  release's commit, lacked that file, and `main` still had it. The first version of this check
  merged the other PR _first_, which made the release's commit the tip and proved nothing: a check
  on "tag is not the tip" has to arrange for the tip to move.

`semver.verify` passed on `main` after both releases: a trunk has no development version, and its
file was never below its tag.

[PITFALL: bump-my-version's rc tags are **annotated**, while `_finalize`'s `git tag` is
**lightweight**. So `git ls-remote origin refs/tags/<tag>` returns a tag object's SHA for one and a
commit's for the other. The twin test's first run failed on exactly that, comparing an rc tag to
`HEAD`. Anything comparing tags to commits has to peel (`<ref>^{}`).]
