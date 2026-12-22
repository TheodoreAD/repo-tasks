---
status: in-progress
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
3. **`release-finish` with a pr-scribe body and with an open pull request**: `seal F` and `check F`
   after the candidate suffix is dropped and before the push, when F starts with `<!-- prs:v`; an
   already open pull request is updated and marked ready. **`release-candidate --open-pr`
   `[--title] [--body-file]`** opens a draft. **Refreshes** (`pr_scribe.py refresh N`,
   `herald.py propose --pr N --refresh`) after a candidate's push and in the new
   **`gitflow.release-push`**; a refresh's 1 or 2 is printed as a next step and never fails the
   task.
4. **The printed recoveries of the unhappy paths**, as far as local repositories can test them: a
   sync that conflicts, a candidate cycle, a hotfix during an open release, an abandoned release
   branch, a finalize before the merge, a squash-merged release.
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
- [DECISION: without release-herald the last step printed is `inv release.create` with `--draft`,
  the task this package already has for it.]

## Found on the way

- [PITFALL: in step 4, a sync resolved by hand from the printed recovery keeps "the later version"
  of the conflicted line, which after a release is the released number and not `develop`'s next
  development version, and `semver.verify` has no rule for `sync/*`, so nothing says so. Let the
  re-run finalize settle the version on a sync branch it finds on origin.]
- [PITFALL: on Windows a lab test takes 20 to 60 seconds, almost all of it process start. The same
  lab runs in 20 seconds in WSL with eight pytest processes over disjoint test ids, so iterate there
  and run the touched tests on Windows.]
