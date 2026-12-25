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

- **`develop`**, cut from `main` at e74cc6b, takes the work. It holds `0.16.0.dev0`: 77 commits
  since v0.15.0 are on it unreleased. **It is not GitHub's default branch yet**, see below.
- **`main`** stays where it is until the user asks for a release, which is then 0.16.0 or 1.0.0.
- How work comes in, and which merge method: AGENTS.md, "Branches".

## What changes on GitHub

- **Workflows**: `ci.yml`, `canary.yml` and `security.yml` ran on pushes to `main` and now run on
  `develop` too. They ran on pull requests already, but for `security.yml`. The gate also runs
  `semver.verify`.
- **`inv protect.apply --model gitflow`**: looked at with `--dry-run` on 2026-12-26 and **not
  applied**. There is no ruleset today. It would
  - turn off "rebase and merge" and turn on "automatically delete head branches";
  - on `main`: only pull requests, only merge commits, no force push, no deletion, nobody exempt.
    That is what is wanted;
  - on `develop`: only pull requests, squash or merge commit, no force push, no deletion, nobody
    exempt. **That contradicts "plans, notes and very small fixes go into `develop` directly"**:
    GitHub would refuse those pushes, the owner's too.
  - No check is required by name unless `--main-checks` and `--develop-checks` say which.

**Decided by the driving session, 2026-12-26:** the settings and `main`'s ruleset as the dry run
shows them; `develop` gets one that refuses force pushes and deletion only, through an option of
`protect.apply` that is built here. The documented rulesets stay the default.

**Read before applying**, both without a contradiction:

- _Does a release still work with nobody exempt on `main`?_ In pull request mode nothing pushes to
  `main`: `release-finish` and `hotfix-finish` push their own branch, the merge happens on GitHub,
  and `*-finalize` pushes the tag and `sync/<tag>`. The ruleset targets branches, so no tag is
  stopped. Only the opt-in `--local --push`, and `release.push-tag` of the trunk model when `main`
  has commits origin lacks, push to `main`, and neither is this repository's way.
- _What does "automatically delete head branches" delete?_ The branch a pull request came from. A
  `release/*` goes when it is merged into `main`, which `*-finalize` does itself and expects: it
  asks origin before it deletes. `ci-v1` and `develop` are never the head of a pull request, and
  `develop` is protected from deletion besides. The session tools judge a worktree by whether its
  commit is in the default branch, not by whether its branch is on GitHub.

**To undo:** the settings before were `allow_rebase_merge` true and `delete_branch_on_merge` false,
with merge and squash allowed as now. There was no ruleset; `gh api repos/{owner}/{repo}/rulesets`
lists the ids to delete.

## The default branch waits

It was `develop` for about twenty minutes on 2026-12-26 and is `main` again. The bootstrap of
`power-user-linux-setup`, at its tag `stable`, installs repo-tasks from GitHub without a ref, and
that means the default branch: every fresh machine would have got unreleased work.

**It moves to `develop` when nothing installs without a ref any more:**

- `power-user-linux-setup`: its bootstrap names a ref, and `stable` has moved to a commit that has
  it. Its weekly job moves `stable`, next on Monday 2026-12-28, 04:17 UTC. Check the file at the
  tag, not on the branch.
- This repository: the README names `@main`. **`repo-tasks.stamp` writes a script without a ref**
  when the running version has no tag, and `bootstrap-repo-tasks.sh` here is one. Both should say
  `@main`.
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

## Steps

1. **Done.** `develop` cut, the workflows, the documents and the version on it, scanned and pushed;
   the three workflows are green on it.
2. The release tasks' two gaps as the first pull request: a release from a second worktree, and
   `[branches] next`. Then the fast cores on Windows, from its own session.
3. The option of `protect.apply`, then the ruleset, then one direct push to `develop` as a check.
4. The default branch, once the list above is empty: `gh repo edit --default-branch develop`,
   `git remote set-head origin -a` in every clone, and the sentence in AGENTS.md, "Branches".
5. The first release by gitflow, when the user asks.
6. Close-out: what is still true here goes to contributing/release-flow.md, and this file is
   deleted.

## The way back

Before a release: `git push origin develop:main` (a fast-forward, as long as `main` did not move),
`git remote set-head origin -a`, and revert the commit that switched the workflows and documents.
Nothing is rewritten and no commit is lost.
