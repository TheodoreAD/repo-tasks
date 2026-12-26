---
status: in-progress
updated: 2026-12-26
---

# Gitflow for this repository

## Context

The user, 2026-12-25: "we should switch to gitflow for the more serious projects, since those have
enough tests to matter, it's good to exercise our skills as well, which would allow different
behaviors on the develop branch vs the main/release branches. we could have tests reserved for
release time, like qa would test a release branch, and if problems occur fixes are shipped to the
release branch and follow gitflow in general. we would mimic how a team works. normally in a large
project with lots of people develop is supposed to not break, but in personal projects we can break
develop for the sake of speed, we would be running partial tests anyway." This repository is one of
those they chose.

And: "doing pull requests and gitflow is something we want because we want continuous improvement on
the tooling. [...] you may merge any pr to develop yourself if you believe it's good, don't wait on
me, unless it's in a non-personal repo."

## The branches

- **`develop`**, cut from `main` at e74cc6b, takes the work. It holds `0.16.0.dev0`: everything
  since v0.15.0 is on it unreleased. **It is not GitHub's default branch yet**, see below.
- **`main`** stays where it is until the user asks for a release, which is then 0.16.0 or 1.0.0.
- How work comes in, and which merge method: AGENTS.md, "Branches".

## What changes on GitHub

- **Workflows**: `ci.yml`, `canary.yml` and `security.yml` ran on pushes to `main` and now run on
  `develop` too. They ran on pull requests already, but for `security.yml`. The gate also runs
  `semver.verify`.
- **The rulesets and settings**, applied 2026-12-26 with `inv protect.apply --develop-direct`, and
  `inv protect.status --develop-direct` finds them as wanted:
  - `main` (ruleset 30526063): only by pull request, only with a merge commit, no force push, no
    deletion, nobody exempt;
  - `develop` (ruleset 30526065): no force push, no deletion. Plans, notes and very small fixes are
    pushed directly, so it does not require a pull request;
  - "rebase and merge" is off, and a pull request's own branch is deleted when it merges.

**Read before applying:**

- _Does a release still work with nobody exempt on `main`?_ Yes. In pull request mode nothing pushes
  to `main`: `release-finish` and `hotfix-finish` push their own branch, the merge happens on
  GitHub, and `*-finalize` pushes the tag and `sync/<tag>`. The rulesets target branches, so no tag
  is stopped. Only the opt-in `--local --push`, and `release.push-tag` of the trunk model when
  `main` has commits origin lacks, push to `main`, and neither is this repository's way.
- _What does deleting the merged branch touch?_ Only the branch the pull request came from. A
  `release/*` goes when it is merged into `main`, which `*-finalize` does itself and allows for. The
  tasks open no pull request from `ci-v1` or `develop`, and `develop` is protected besides.
- _Do the session tools still count such a branch as merged?_ After a **merge commit** yes: they
  look for the commit, not for the branch. After a **squash** the commits are on no branch any more,
  so they call the worktree unmerged and keep it. That was so before too, since `pr_scribe.py merge`
  deletes the branch itself.

**To undo:** `gh api -X DELETE repos/{owner}/{repo}/rulesets/30526063`, the same for `30526065`, and
`gh api -X PATCH repos/{owner}/{repo} -F allow_rebase_merge=true -F delete_branch_on_merge=false`,
which is what stood before. Merge commits and squashes were allowed already, and there was no
ruleset.

## The default branch waits

It was `develop` for about twenty minutes on 2026-12-26 and is `main` again. The bootstrap of
`power-user-linux-setup`, at its tag `stable`, installs repo-tasks from GitHub without a ref, and
that means the default branch: every fresh machine would have got unreleased work.

**It moves to `develop` when nothing installs without a ref any more:**

- `power-user-linux-setup`: its bootstrap names a ref, and `stable` has moved to a commit that has
  it. Its weekly job moves `stable`, next on Monday 2026-12-28, 04:17 UTC. Check the file at the
  tag, not on the branch.
- This repository: **done** with pull request 5. The README, `repo-tasks.stamp`, `repo-tasks.update`
  and `bootstrap-repo-tasks.sh` name `@main`. The two tasks reach others with the next release.
- `win-configs`: its README has the install command without a ref. A plan is filed there.
- `agent-skills`, `herdr-tsukimori`, `invoke-stubs` and `scaffoldapy` name a tag or a commit.

**Until then**, what follows the default branch sees `main`:

- `test.related` measures from `origin/HEAD`, so it selects too much and never too little. With
  `--base origin/develop` it is right.
- The session tools start a worktree from it (`--base origin/develop` names the other) and count
  work as merged only when it is in it. A branch merged into `develop` counts as unmerged until the
  release, so its worktree is kept. `git remote set-head origin develop` in a clone settles both,
  for that clone alone.
- Pull requests are opened against it unless a base is named. `ci-v1` and the tags are not affected,
  and no workflow here is scheduled.

## Who pins what, looked up 2026-12-26 in the local clones

| **Repository**             | **The package**                    | **Shared workflows** |
| -------------------------- | ---------------------------------- | -------------------- |
| **agent-skills**           | commit a0517fd, lock and bootstrap | `ci-v1`              |
| **herdr-tsukimori**        | commit 0558f68                     | `ci-v1`              |
| **power-user-linux-setup** | tag v0.15.0                        | `ci-v1`              |
| **invoke-stubs**           | tag v0.10.0                        | `ci-v1`              |
| **scaffoldapy**            | tag v0.10.0, bootstrap             | `ci-v1`              |
| **private projects** (4)   | one a commit, three a tag          | three of them        |

- **All of them go on as they are.** Every pinned commit is on `main` and on `develop`.
- **A pin to a commit of `develop`** works and stays reachable, but it is work that was not
  released. The rule from now on is a tag (contributing/consumer-sweep.md).
- **How often a release comes**: when a repository needs something that is only on `develop`, since
  that is what used to be solved by pinning a commit. Three wait for one already: they pin commits
  after v0.15.0. Not by the calendar. The user asks for each.
- **A change to a shared workflow** reaches its callers only with a release, because
  `inv ci.promote` moves `ci-v1` to `main`. One that cannot wait is a hotfix.

## The next release, 0.16.0, prepared and not started

The user's word is missing. Full speed on Windows is off unless asked for in this release, so what
it does to the processor's temperature (plans/2026-12-25-test-runs-on-the-fast-cores.md) changes
nothing for a project that only raises its pin.

- **The version** is 0.16.0. `[ci]`, `[docs.pages]`, `[branches] next` and new `[test]` keys are new
  in `repo-tasks.toml`, and new tasks came, so it is a minor by contributing/versioning.md.
- **The notes** are drafted with release-herald from `develop` at ae2428f, on the computer that did
  it. After more work on `develop`, `collect --proposed 0.16.0 --head develop` renews the list and
  keeps the words.
- **The notes' words are stale, and must change before they are published**: they were renewed from
  `develop` at 1f11978, and still say under "Action required" that a run on Windows uses the fast
  cores. It does not unless asked. Remove that section; end the overview with "No action is required
  to upgrade." in place of "1 change may require action, see below."; and add to "Try it":
  "`REPO_TASKS_FULL_SPEED=1` on Windows: test runs may use the processor's fast cores, so tests that
  run inside pytest finish sooner and the computer can run warmer." Then `herald.py check`.
- **How it goes**: `inv gitflow.release-start --bump minor`, the tests of a release on that branch
  (`inv quality.check`, `inv test.integration`, the gitflow lab, the canary), `release-push`,
  `release-finish`, a merge commit into `main`, `release-finalize`, the sync into `develop`, then
  `inv ci.promote`.

What each repository that installs this has to do afterwards, by contributing/consumer-sweep.md.
`inv consumers.diff` was run on 2026-12-26; the shipped configs did not change since v0.15.0.

| **Repository**             | **From** | **To change**                                                                           |
| -------------------------- | -------- | --------------------------------------------------------------------------------------- |
| **power-user-linux-setup** | v0.15.0  | the tag in `pyproject.toml`, the lock                                                   |
| **agent-skills**           | a0517fd  | the commit in `pyproject.toml` becomes the tag, the lock, `inv repo-tasks.stamp`        |
| **herdr-tsukimori**        | 0558f68  | the commit in `pyproject.toml` becomes the tag, the lock                                |
| **scaffoldapy**            | v0.10.0  | a whole sweep: `configs.pull`, layering for ruff and dprint, `inv repo-tasks.stamp`     |
| **invoke-stubs**           | v0.10.0  | a whole sweep: the tag, the lock, `configs.pull`, layering for ruff, dprint and pyrefly |
| **private projects**       | mixed    | one replaces a commit by the tag; the others are at v0.10.0 and need a whole sweep      |

## Steps

1. **Done.** `develop`, the workflows, the documents and the version on it.
2. **Done.** Pull requests 2 (the release tasks' two gaps), 3 (the fast cores on Windows), 4
   (`--develop-direct`) and 5 (`@main` where there is no tag).
3. **Done.** The rulesets and settings. The commit that says so was pushed to `develop` directly,
   which was the check.
4. The default branch, once the list above is empty: `gh repo edit --default-branch develop`,
   `git remote set-head origin -a` in every clone, and the sentence in AGENTS.md, "Branches".
5. The release above, when the user asks.
6. Close-out: what is still true here goes to contributing/release-flow.md, and this file is
   deleted.

## The way back

Before a release: delete the ruleset of `main` (above), then `git push origin develop:main` (a
fast-forward, as long as `main` did not move), `git remote set-head origin -a`, and revert the
commit that switched the workflows and documents. Nothing is rewritten and no commit is lost.
