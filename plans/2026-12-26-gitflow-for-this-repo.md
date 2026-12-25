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

- **`develop`**, cut from `main` at e74cc6b, takes the work and is GitHub's default branch. It holds
  `0.16.0.dev0`: 77 commits since v0.15.0 are on it unreleased.
- **`main`** stays where it is until the user asks for a release, which is then 0.16.0 or 1.0.0.
- How work comes in, and which merge method: AGENTS.md, "Branches".

## What changes on GitHub

- **Workflows**: `ci.yml`, `canary.yml` and `security.yml` ran on pushes to `main` and now run on
  `develop` too. They ran on pull requests already, but for `security.yml`. The gate also runs
  `semver.verify`.
- **The default branch** is `develop`. An install without a ref follows it, so the README's two
  install commands name `@main`.
- **`inv protect.apply --model gitflow`**: looked at with `--dry-run` on 2026-12-26 and **not
  applied**. There is no ruleset today. It would
  - turn off "rebase and merge" and turn on "automatically delete head branches";
  - on `main`: only pull requests, only merge commits, no force push, no deletion, nobody exempt.
    That is what is wanted;
  - on `develop`: only pull requests, squash or merge commit, no force push, no deletion, nobody
    exempt. **That contradicts "plans, notes and very small fixes go into `develop` directly"**:
    GitHub would refuse those pushes, the owner's too.
  - No check is required by name unless `--main-checks` and `--develop-checks` say which.

[NEEDS CLARIFICATION: the ruleset on `develop`. Recommended: apply the settings and `main`'s
ruleset, and give `develop` one that refuses force pushes and deletion only. The tool cannot do that
yet; it would be an option of `protect.apply`, built here.]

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

1. `develop` cut, the workflows, the documents and the version on it, scanned and pushed. The
   default branch changed, `git remote set-head origin -a`.
2. The release tasks' two gaps as the first pull request: a release from a second worktree, and
   `[branches] next`. Then the fast cores on Windows, from its own session.
3. The ruleset, after the open question above.
4. The first release by gitflow, when the user asks.
5. Close-out: what is still true here goes to contributing/release-flow.md, and this file is
   deleted.

## The way back

Before a release: `gh repo edit --default-branch main`, `git push origin develop:main` (a
fast-forward, as long as `main` did not move), `git remote set-head origin -a`, and revert the
commit that switched the workflows and documents. Nothing is rewritten and no commit is lost.
