---
status: landed
updated: 2026-12-22
---

# Release tools in the gitflow tasks

## Context

A gitflow release is carried by three programs: this package's `gitflow.*` tasks, and the scripts of
two agent skills, `pr_scribe.py` (pull request descriptions) and `herald.py` (release notes). This
plan is repo-tasks' part: the tasks call the scripts when they are installed, and do what they did
before when they are not. The owner approved it on 2026-12-22 as one effort across repositories; a
driver session holds the contract (command names, flags, exit codes) and runs the rehearsals on a
throwaway GitHub repository. **Cut no release, tag or version of repo-tasks for it.**

Contract points this repository provides, beyond the pieces below:

- Exit codes: 0 done or nothing to do; 1 a person has to act; 2 (skills only) it could not run. A
  task that refuses exits 1 with the reason and the recovery command, and no traceback.
- Finding a script: `REPO_TASKS_PR_SCRIBE` / `REPO_TASKS_RELEASE_HERALD`, else the repository's
  `.agents/skills/` and `.claude/skills/`, else the same two under the home directory. Run with
  `sys.executable`.
- Existing behaviour without the skills stays the default for every consumer.

## Pieces

1. **The sync pull request described through pr-scribe.** Done: `src/repo_tasks/skillscripts.py`,
   `_open_sync` and `_after_sync` in `src/repo_tasks/gitflow.py`; the reasoning is in
   `contributing/release-flow.md`, "What the sync pull request says".
2. **`--help` and refusals.** Done: `src/repo_tasks/positionals.py`, `src/repo_tasks/refusal.py` and
   `contributing/task-module-conventions.md`. Its own plan is retired.
3. **The release pull request**: a sealed and checked `--body-file`, an already open pull request,
   `release-candidate --open-pr`, the refreshes and `release-push`. Done; the reasoning is in
   `contributing/release-flow.md`, "The release-candidate cycle".
4. **The printed recoveries of the unhappy paths.** Done against local repositories: the last
   section of `tests/integration/test_gitflow_lab.py` runs the commands each refusal prints. What is
   left is what the driver's rehearsal on GitHub finds.
5. **Close-out**: retire this plan once its content has a home, and
   `plans/2026-11-08-gitflow-pr-body-is-a-placeholder.md` if what is left of it is answered.

## Decisions

- [DECISION: a variable that names a missing file switches the skill off instead of falling through
  to an installed copy, and the skipped line says so.]
- [DECISION: without `--title`, a pull request opened from a pr-scribe description takes the title
  that description holds, so the host and the file agree.]
- [DECISION: `release-candidate --open-pr --body-file F` checks F before it cuts the candidate and
  seals it again after, because a failure once the tag exists could not be re-run without cutting
  another.]
- [DECISION: finalize prints `merge N --wait 600`, not a bare `merge N`: right after opening, the
  checks are pending and pr-scribe's merge refuses without a wait.]
- [DECISION: an abandoned release's candidate tags are kept and the next cycle counts on from them,
  so no printed recovery deletes a published tag.]
- [DECISION: after a hotfix goes into an open release, finalize prints one more step between the
  sync's merge and the release notes: bring the release branch up to date with `release-push`.]
- [DECISION: without release-herald the last step printed is `inv release.create` with `--draft`,
  the task this package already has for it.]

## Found on the way

- [PITFALL: on Windows a lab test takes 20 to 60 seconds, almost all of it process start. The same
  lab runs in 20 seconds in WSL with eight pytest processes over disjoint test ids, so iterate there
  and run the touched tests on Windows.]

## Migrated to

- `contributing/release-flow.md`: the optional skills and the described sync ("What the sync pull
  request says"), the draft pull request and its refreshes ("The release-candidate cycle"),
  abandoned candidate tags ("Abandoning a release or hotfix branch"), and "Rehearsing a release on a
  throwaway repository".
- `contributing/git-operations.md`: what each step runs, and every recovery as commands.
- `contributing/task-module-conventions.md`: refusals, exit codes and `--help`.
- `contributing/versioning.md`: the rule for a `sync/*` branch.
- `contributing/test-tiers.md`: how to run the lab quickly.

Not migrated: the contract's text, whose parts that bind this package are in the code and the files
above. `plans/2026-11-08-gitflow-pr-body-is-a-placeholder.md` stays open: whether `feature-finish`
should default to `gh pr create --fill` was not part of this.
