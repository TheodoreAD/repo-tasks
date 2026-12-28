---
status: blocked on the user's word to make develop the default branch
updated: 2026-12-28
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

## Where it stands, 2026-12-27

Gitflow is in use. 0.16.0, 0.16.1 and 0.17.0 were released through it, and `develop` holds
`0.18.0.dev0`. How work comes in: AGENTS.md, "Branches". How a release goes:
`contributing/release-flow.md`. What is left is the default branch and the close-out.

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
`power-user-linux-setup`, at its tag `stable`, installed repo-tasks from GitHub without a ref, and
that means the default branch: every fresh machine would have got unreleased work.

**It moves to `develop` when nothing installs without a ref any more.** Checked 2026-12-27:

- `power-user-linux-setup`: **done**. `bootstrap.sh` at the tag `stable`, read from GitHub, names
  `@main`.
- This repository: **done** with pull request 5.
- `win-configs`: **not done**. `README.md` line 279 has the install command without a ref. A plan is
  filed there.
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

## Releases and the repositories that install this

- **How often a release comes**: when a repository needs something that is only on `develop`. Not by
  the calendar. The user asks for each.
- **A change to a shared workflow** reaches its callers only with a release, because
  `inv ci.promote` moves `ci-v1` to `main`. One that cannot wait is a hotfix.
- **Pins, looked up 2026-12-27**: power-user-linux-setup is at `v0.17.0`; agent-skills (commit
  a0517fd) and herdr-tsukimori (commit 0558f68) still pin commits; scaffoldapy and invoke-stubs are
  at `v0.10.0` and need a whole sweep (contributing/consumer-sweep.md). The private projects were
  not looked up again.

## Steps

1. **Done.** `develop`, the workflows, the documents and the version on it.
2. **Done.** Pull requests 2 (the release tasks' two gaps), 3 (the fast cores on Windows), 4
   (`--develop-direct`) and 5 (`@main` where there is no tag).
3. **Done.** The rulesets and settings.
4. The default branch, once `win-configs` names a ref: `gh repo edit --default-branch develop`,
   `git remote set-head origin -a` in every clone, and the sentence in AGENTS.md, "Branches".
5. **Done.** The releases: 0.16.0, 0.16.1, 0.17.0.
6. Close-out: what is still true here goes to contributing/release-flow.md, and this file is
   deleted.
