---
status: in-progress
updated: 2026-12-31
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
`contributing/release-flow.md`. What is left is the close-out.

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

## The default branch is `develop`

Since 2026-12-31, the user's answer: "yes, make develop default". It waited until nothing installed
without a ref, since that means the default branch and so unreleased work. Checked that day in the
published files of the user's repositories: every install names `@main`, a tag or a commit, and the
global tool installs on the Windows machine and its WSL distro name a tag. Not looked at: other
machines, where an install made without a ref would follow `develop` on `uv tool upgrade`.

**To undo:** `gh repo edit --default-branch main`, `git remote set-head origin -a` in every clone,
and the sentences in AGENTS.md, "Branches", and README.md, "Install".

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
4. **Done.** The default branch.
5. **Done.** The releases: 0.16.0, 0.16.1, 0.17.0.
6. Close-out: what is still true here goes to contributing/release-flow.md, and this file is
   deleted.
