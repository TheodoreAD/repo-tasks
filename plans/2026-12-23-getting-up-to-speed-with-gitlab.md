---
status: idea
updated: 2026-12-23
---

# GitLab beside GitHub: the same local commands on a second CI host, and macOS tests before a release

## Context

The user, 2026-12-23:

- "see where we could do mac tests. does gitlab provide that? we need to get up to speed with gitlab
  as well at some point."
- "this plan is for repo tasks essentially, which is what should drive/centralize all the ci and
  local scripting. ci should always reuse the local scripting as much as possible to avoid the
  "works on my machine" problem."
- "the queue is not an issue, and the mac tests should be manual, done only before a release, not on
  every pr."

This departs from one recorded position:
[`../contributing/release-flow.md`](../contributing/release-flow.md) says "GitHub only. No
GitLab/Merge Requests support, deliberately." That is about the release flow's pull requests, and
stays as it is: development and releases stay on GitHub, and GitLab only runs CI on a mirror.

## Decided

- [DECISION: **CI runs the commands a developer runs.** A workflow file sets up the machine, calls
  `inv ...`, and holds nothing else worth testing. Said by the user 2026-12-23. A second CI host is
  also the test of it: whatever has to be written twice was in the wrong place.]
- [DECISION: **macOS tests are started by hand, before a release, and never on a push or a pull
  request.** Waiting in a queue is fine there. The `unit-macos` job that ran on every push was
  removed the same day, and no macOS support is claimed until such a run exists.]
- [DECISION: honest mirrors only: each project's description names the GitHub repo and says
  development is there.]
- [DECISION: no email to GitLab for now.]

## Where our CI is not our local scripting yet

Read from the workflow files of repo-tasks, agent-skills and invoke-stubs:

- **Already right**: `inv quality.check`, `inv test.unit`, `inv test.integration`,
  `inv dist.publish`, `inv docker.release`.
- **Setting up differs by repo**: `bootstrap.sh`, `ci-bootstrap.sh`, `bootstrap-repo-tasks.sh`, and
  on Windows a bare `uv sync --locked --all-groups`, since the scripts are shell. One command that
  works on every platform is the piece that a second host needs first.
- **Runs something a developer does not**: agent-skills' Windows job calls `pytest` directly.
- **Kept on purpose**: `security-reusable.yml` runs `uv audit --locked`, exactly what
  `inv deps.audit` runs, to avoid installing anything (quality-gate.md).

## GitLab's open source program, read 2026-12-23

- **Asked for**: a group on GitLab.com (not a personal namespace) that is public, every project in
  it under an OSI licence, at most one private project, and no profit sought from the project
  ("selling services or higher tiers"). For GitLab.com the check is automatic. Renewed yearly.
- **Given**: Ultimate, 50,000 compute minutes a month, macOS machines (beta, long queues possible),
  and pull mirroring, a Premium feature: every 30 minutes or by webhook, with pipelines on mirrored
  pushes and on GitHub pull requests.
- **Mirrors are not mentioned** in the requirements, the application workflow or the agreement.

### Others in this situation

- **NHNK** (`github.com/Bali0531-RC/NHNK`, 8 stars, MIT) is developed on GitHub. Its GitLab project
  was made on 2026-12-10, says "mirror of https://github.com/..." in its description, and is alone
  in its group. Its pull request 23 of that same day calls it "GitLab for Open Source / Ultimate"
  and "GitLab pulls from GitHub". Checked on GitLab's API: the group has a Premium feature on, and
  pipelines ran on mirrored pushes until 2026-12-15.
- **hubverse** (`hubverse-org/hubverse-actions` issue 103, 2026-12-17, open): will apply for exactly
  this, developing on GitHub and testing on GitLab against a mirror. No outcome yet; worth reading
  again.
- **civctp2** (issue 397) was accepted in 2023 in spite of a doubtful licence, about twelve weeks
  after applying, before the check was automatic. The benefits are bound to a group, which would
  have changed its address: start with a group.
- **BizHawk** (issue 3426) mirrored without the program and lost pull mirroring when GitLab began
  enforcing it as a paid feature.
- No refusal of a mirror was found, and no statement by GitLab allowing one.

## Recommended direction

1. One setup command for every platform, and every workflow reduced to setup plus `inv ...` (worth
   doing without GitLab).
2. invoke-stubs first, being the smallest: the user makes the account and the group, the project is
   imported and the application sent. A `.gitlab-ci.yml` that calls the same commands lives in the
   GitHub repo, since a mirror overwrites what is committed on GitLab.
3. Then repo-tasks and agent-skills. A macOS job there with `when: manual`, named in the release
   steps.
4. Only if GitLab does not work out: the same job on GitHub with `workflow_dispatch`. GitHub cancels
   a macOS job that gets no machine in 15 minutes, so there it needs restarting by hand.

**Which repos**: repo-tasks, agent-skills, invoke-stubs. Perhaps later herdr-tsukimori, and
scaffoldapy once its description is no longer about one personal family of repos. **Not yet**:
power-user-linux-setup, which may be renamed first (the user: "we might do that on gitlab as a first
try, maybe, since we could start with that name"). Not: small personal tools, machine settings,
trials.

## Open questions

[NEEDS CLARIFICATION: does a macOS job on GitLab's beta machines get a machine at all? Only a trial
tells.]

Sources:
[requirements](https://handbook.gitlab.com/handbook/marketing/developer-relations/programs/open-source-program),
[application](https://handbook.gitlab.com/handbook/marketing/developer-relations/programs/open-source-program/oss-program-workflows),
[agreement](https://handbook.gitlab.com/handbook/legal/opensource-agreement/),
[pull mirroring](https://docs.gitlab.com/user/project/repository/mirror/pull/),
[CI for a GitHub repo](https://docs.gitlab.com/ci/ci_cd_for_external_repos/),
[compute minutes](https://docs.gitlab.com/ci/pipelines/compute_minutes/).
