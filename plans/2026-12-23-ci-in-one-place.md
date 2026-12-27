---
status: in-progress
updated: 2026-12-23
source_repo: personal/herdr-tsukimori
source_session: d347580a-439a-4516-a33f-b567891699c1.jsonl
source_moment: 2026-12-23T16:17:00Z
source_plan: # the filing repo's plan that owns this decision, or blank if it reports a fact
---

# CI in one place: what is left

The model is built and in use. How it works, why, and what was learned from others is in
`contributing/shared-ci.md` of repo-tasks (`0558f68`, `e74cc6b`). This plan holds only the rest.

## Done, 2026-12-23

- `check-reusable.yml`, `security-reusable.yml` and `site-reusable.yml`, the `[ci]` table, `ci-v1`
  and `inv ci.promote`. repo-tasks runs its own copy.
- **Callers, green on GitHub**: herdr-tsukimori, agent-skills, scaffoldapy (and its template),
  invoke-stubs. power-user-linux-setup is moved too (`061e55e`).
- **Callers that are started by hand, not run on GitHub**: two private projects (security), a third
  (both). Their triggers did not change.
- `inv test.workflows` runs the shared workflows with act, in WSL. The owner: "see if act can be
  used to test all these things offline".

## Left

1. **The two other site builds.** scaffoldapy's template `docs.yml` and power-user-linux-setup's
   `publish_on_push.yml` still push to a `gh-pages` branch. Move them to `site-reusable.yml`, which
   deployed herdr-tsukimori's site on 2026-12-23: each needs its Pages source set to GitHub Actions,
   and a generated repository has to be told so.
2. **agent-skills' `tests-windows.yml`** could be `windows = true` in `[ci]`, except for its last
   step, which runs `harvest.py sweep` on a real Windows. Decide whether that becomes a test.
3. **A private game repo's `quality.yml`** (switched off on GitHub) fetches fonts and ink first:
   `before` in `[ci]` covers that. Left alone because other sessions had work there.
4. **Two private projects' `ci.yml`** (switched off) still have their own steps. Change them only
   when they are switched on again.
5. **The comment on `self-repository` in the shared `zizmor.yml`** says that `$/` cannot be used.
   The shared workflows use it now, with an exception for actionlint and a copy for act.

**It is done when** 1 and 5 are, and 2 has an answer. Then retire this plan.
