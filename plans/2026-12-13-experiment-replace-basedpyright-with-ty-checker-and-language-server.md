---
status: idea
updated: 2026-12-13
source_repo: personal/ataraxia
source_session: 68a986ad-1e2d-441a-90a7-f274f9225e03.jsonl
source_moment: 2026-12-13T00:20:00Z
source_plan: plans/2026-12-13-ux-pass-on-repo-tasks-the-backbone-of-the-python-repos.md
---

# Experiment: replace basedpyright with ty, the checker and the language server

## Context

The user, 2026-12-13, verbatim: "add an experiment to replace basedpyright with ty, including the
language server, to a repo tasks plan". An experiment, not a decision: repo-tasks ships basedpyright
as the type checker of the whole family (the canonical `pyrightconfig.json`, the `quality` gate's
type step, the editor setting each repo gets), and `ty` is Astral's type checker and language
server, from the makers of `ruff` and `uv`, which the family already uses.

What the current setup costs and does, so the experiment has a baseline (all in this repo's
`contributing/type-checking.md`, `contributing/file-discovery.md` and the python-floor plan):

- The canonical `pyrightconfig.json` is a strict profile ("all"-style, `failOnWarnings`, `reportAny`
  and the rest) plus an `include` list and `executionEnvironments` that treat tests under a looser
  profile. It is **copied, not extended**, because pyright's `extends` drops those two blocks
  (decided 2026-08-30).
- It has no additive exclude, an open upstream request.
- A version floor is carried per environment; the language server was probed with
  `plans/2026-08-29-python-floor-in-the-shipped-configs/lsp-floor-probe.py`, which can be reused.
- A consumer pyright tier and a subtree include are filed separately (2026-09-29).

## Open questions

- [NEEDS CLARIFICATION: what would make ty a win? Stated as measurable criteria before any run, so
  the result is not argued after: (1) it finds what basedpyright's strict profile finds on the same
  code, or what it misses is understood and acceptable; (2) the whole gate's type step is clearly
  faster, which matters most for the editor and for agents that run it many times; (3) the language
  server gives diagnostics, hover, go-to-definition and completion that an agent's LSP tool and an
  editor can use; (4) its configuration can express a per-environment strictness (tests looser than
  source) and an additive exclude, and **merges with a consumer's override** (the pass in
  `plans/2026-12-13-ux-pass-on-repo-tasks-the-backbone-of-the-python-repos.md`); (5) it is stable
  enough for a gate that fails a commit. Recommended: adopt only if 1 to 4 hold and 5 is judged on
  the release's own stability statement.]
- [UNVERIFIED: every statement about ty in this plan is from memory, with no source read. Its
  maturity (beta or stable), its rule set and strictness profiles, whether it has a `strict` mode at
  all, its config keys (a `ty.toml` or a `[tool.ty]` table and any per-path overrides), its
  Python-version and platform handling, its plugin or stub story (pydantic, `invoke-stubs`,
  `pytest`), its language-server feature coverage, and its licence. The first step reads the source,
  per the rule "clone it into the research library and read it".]
- [NEEDS CLARIFICATION: where does the experiment run? Recommended: in a throwaway branch of
  repo-tasks itself first (it type-checks its own `src` and `tests`), then against two consumers of
  different shape: agent-skills (scripts and tests, a small typed surface) and a large one with many
  modules (the game repo, which also relies on the stub package `invoke-stubs`). No change to any
  shipped config until the criteria are met.]
- [NEEDS CLARIFICATION: replace or choose? If ty wins, does repo-tasks switch every consumer, or
  keep both behind a `[type-checker]` setting in `repo-tasks.toml` (which fits the per-consumer
  override work) and let a repo pick? Recommended: a setting during the transition, one default
  after it.]

## Recommended direction

1. **Read first.** Clone ty's repository into the research library (`research-library`) and read its
   docs and its tests for the unverified items above, with the licence from the source (MIT or
   Apache is allowed; anything copyleft is out). Record what is found in
   `contributing/type-checking.md`'s successor, with dates.
2. **Run both, side by side, on the same code.** In a scratch branch, the same files under
   basedpyright (the canonical profile) and under ty at its strictest. Compare the diagnostics as
   sets: what only basedpyright reports, what only ty reports, and a sample of each read by a person
   to say which are real. Time both, cold and warm, on one and on a large tree.
3. **Probe the language server** with the existing LSP probe, adapted: initialize, open a file with
   a known error, wait for diagnostics, ask hover and definition on a symbol, and measure latency.
   Also try it through the editor and the agent's LSP tool, since "including the language server" is
   the user's condition.
4. **Check configuration against the repo-tasks model:** per-environment strictness, an additive
   exclude, the version floor, a merge with `repo-tasks.toml`, and what `configs.pull` would write.
5. **Decide against the criteria**, write the verdict and the numbers into this plan, and if it
   passes, plan the migration (the canonical config, the gate step, the editor settings, every
   consumer's suppressions, `# pyright: ignore` comments, which would need a ty equivalent) as its
   own plan. If it fails, record why, so nobody repeats it without a reason to.

Cost and reversibility: the experiment is read-only against the family until step 5, and
basedpyright stays the default throughout.

## Research library and sources (2026-12-13)

Clones, in `$RESEARCH_HOME/repos/` (grep these, not pages): `github.com--DetachHead--basedpyright`
(refreshed 2026-12-13, npm 1.40.2), `github.com--astral-sh--ruff` (**ty's source is here**, under
`crates/ty*`, with `ty_python_semantic` as the checker core and `ty_server` as the language server)
and `github.com--astral-sh--ty` (the thin distribution repo: `pyproject.toml`, docs, the issue
tracker). Saved pages in `$RESEARCH_HOME/pages/`: the basedpyright maintainer's post and Posit's
Positron comparison.

- **Verified from the clone:** ty is at 1.4.0 and classified
  `Development Status :: 5 - Production/Stable` in `github.com--astral-sh--ty/pyproject.toml`. That
  answers the maturity half of the unverified item below for its own claim; the stability of the
  rules is still unread.
- **basedpyright's maintainer put it in maintenance mode**, 2026-11-24, on
  <https://detachhead.codeberg.page/workproperly/blog/2026/11/24/the-state-of-python-type-checking-and-the-future-of-basedpyright/>:
  no new features, upstream pyright merges for the foreseeable future, simple bug fixes only. Their
  recommendation is **pyrefly, not ty**, because more of basedpyright's rules are covered by
  pyrefly, and ty lacks features they need; they disclose they are in contact with the pyrefly team.
  This is a first-party source and three weeks old, and it changes the question: the baseline is not
  moving.
- **Posit's "How we chose Positron's Python type checker"**, 2026-03-31
  (<https://opensource.posit.co/blog/2026-03-31_python-type-checkers/>): a credible but
  nine-month-old evaluation, and ty was pre-1.0 then. Treat it as history, not as the current
  comparison.
- Aggregator pages found (pydevtools, faun.dev, a personal blog, libhunt) were not saved: no
  identifiable author or method, so not credible enough to cite. Search for a dated, authored
  comparison again after ty 1.4 before the verdict.

## Added open questions

- [NEEDS CLARIFICATION: does pyrefly join the comparison? The basedpyright maintainer recommends it
  over ty, and basedpyright being in maintenance mode makes "which successor" the real question, not
  only "ty or stay". Recommended: yes, as a third column in step 2, cloned into the library first.
  Not cloned yet, since the request named two tools.]
- [DEFERRED: a pin on basedpyright's pyright base version and its merge cadence. Maintenance mode
  makes a stall plausible; check the commit log of the clone for the last upstream merge before the
  verdict.]

## Progress

- 2026-12-13: filed with the user's words and the baseline. Nothing run; nothing about ty read yet.
- 2026-12-13: cloned the sources into the research library and found the maintenance-mode
  announcement (above). Step 1 of the direction is half done: the repos are in, the reading is not.
