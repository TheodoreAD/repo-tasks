---
status: blocked on scaffoldapy absorbing its python-version tier rules plan, the rules' permanent home
updated: 2026-09-26
---

# The shipped canonical configs decide every consumer's Python floor

## Context

The household rule, restated by the user 2026-08-29 and now explicit about both ends:

> **3.11 is the floor** for `repo-tasks`, for libraries, and for anything other people may need to
> run on their own machines — skills and MCP servers included. **Applications start on 3.14.**

An application controls its own runtime, so it may use whatever syntax that runtime supports.
Anything someone else installs into their own project does not, and 3.11 is where that floor sits.

The design question — how a project declares which tier it is in — is owned by a private consumer's
`plans/2026-08-29-python-version-floors.md`, which named `repo-tasks` as the thing to check first:
"it runs the tools; it does not decide what they target. Anything in it that hardcodes a version is
the thing to find first — if it does, that is the actual blocker, because every consumer inherits
it."

It does. This plan is that half.

## What this repo actually ships

`configs.py`'s `_CONFIG_FILES` sync is byte-identical-file-per-consumer by design, and two of those
files carry the floor:

| shipped file                 | as diagnosed               | effect on a consumer                         |
| ---------------------------- | -------------------------- | -------------------------------------------- |
| `configs/ruff.toml`          | `target-version = "py311"` | pinned every consumer to 3.11 syntax — fixed |
| `configs/pyrightconfig.json` | no `pythonVersion`         | checks against whatever interpreter is found |

Measured here 2026-08-29, in a scratch project, both directions:

- **ruff infers the floor from `requires-python` when `target-version` is absent.** A file using
  `def identity[T](value: T) -> T` passes under `requires-python = ">=3.12"` and fails under
  `>=3.11` — same `ruff.toml`, only the pyproject line changed. So the pin is not carrying its
  weight: deleting it makes each consumer's own declared floor the answer, with the file still
  byte-identical everywhere.
- **basedpyright does not.** Same tree, `requires-python = ">=3.11"`, the same PEP 695 file: 0
  errors, 0 warnings. It uses the interpreter it finds. Independently reproduces the disagreement
  that consumer's plan measured.

[PITFALL: the declared floor is enforced today by exactly one of the two tools, by accident. Every
consumer of this package inherits both halves — a ruff pin nobody chose per project, and a type
checker validating against whichever venv happens to be active rather than against what the project
claims to support. The second is the same class of error as testing against a database you do not
deploy, and it is silent: the tool reports success.]

## Recommended direction

Rough; the pyright half is the part with a real trade-off.

1. ~~**Delete `target-version` from the shipped `configs/ruff.toml`.**~~ **Landed 2026-08-29.** One
   byte-identical file serves both tiers, because each consumer's `requires-python` already says
   which tier it is in. The deleted line is replaced by a comment saying why it is absent and what
   the one changed case is, so the next reader does not restore it as an oversight. `configs.pull`
   materialised it into this repo's own `ruff.toml` in the same commit; `ruff check --show-settings`
   here still resolves 3.11, now from `requires-python` rather than from the pin.
2. **Give basedpyright an explicit `pythonVersion`, derived at pull time from the consumer's
   `requires-python`** — route B below, **chosen 2026-08-30**. The tension that made this look
   expensive (per-project value, byte-identical shipped file) dissolves once derivation is
   distinguished from preservation; see the decision block after the routes table.
3. **Leave the tier question itself to `scaffoldapy`**, per the owning plan — a generation-time
   answer that fans out to `requires-python` and CI. Nothing here should grow its own notion of
   which tier a repo is in.

## The three routes for step 2

Measured 2026-08-29 on basedpyright 1.39.10, in the same scratch projects as the ruff probe:

- `basedpyright --pythonversion 3.11 probe.py` reports
  `error: Function type parameter syntax requires Python 3.12 or newer`. The same file with no flag
  is clean — it uses the interpreter it finds, which is 3.14 here. So the CLI flag works and is the
  cheapest lever available.
- **`[tool.basedpyright]` in `pyproject.toml` is ignored whenever a `pyrightconfig.json` exists.**
  `pythonVersion = "3.11"` in pyproject produced the 3.12 error with the shipped
  `pyrightconfig.json` removed and produced nothing with it present — same pyproject both times.
  This kills the tempting fourth route ("let each consumer declare it in its own pyproject next to
  `requires-python`"): it cannot coexist with the file this package ships.

| route                                   | shipped file stays byte-identical | editor agrees with CI |
| --------------------------------------- | --------------------------------- | --------------------- |
| A — `--pythonversion` from `quality.py` | yes                               | **no**                |
| B — derive `pythonVersion` at pull time | **no**                            | yes                   |
| C — library-tier venv _is_ the floor    | yes (no config change at all)     | yes                   |

- **A. `quality.py` reads `requires-python` and passes `--pythonversion`.** One source of truth, no
  per-repo file, nothing about `configs.py` changes. The cost is the row above: an editor's
  basedpyright LSP reads the config file alone and never sees the flag, so the IDE stays permissive
  while CI is strict. That is the failure mode this whole plan is about — a tool reporting success
  against the wrong version — merely moved from CI to the editor.
- **B. `configs.pull` writes `pythonVersion` into each consumer's `pyrightconfig.json`.** Editor and
  CI agree because the answer is in the file. The cost is that this one file stops being a
  byte-for-byte materialisation, so `configs.diff` has to apply the same derivation before comparing
  or it reports drift forever — and "why does this repo's config differ" gains a second possible
  answer, which is exactly the objection raised against a per-repo append in the now-retired
  `2026-08-29-pytest-ini-anyio-mode.md` (its rationale is in `contributing/test-tiers.md`, the
  `anyio_mode` section). The two questions should be answered the same way.
- **C. A library-tier repo's venv is 3.11.** basedpyright's found-interpreter default is then
  already correct and no config changes at all — the cheapest fix that has no editor/CI split. The
  cost is that dev runs the floor rather than the newest, and `venv.create` has to know which tier
  the repo is in, which is `scaffoldapy`'s question rather than this one. It also only helps the
  type checker: nothing else about the tier follows from it.

## The decision: route B, plus a per-run override

[DECISION: **route B — `configs.pull` derives `pythonVersion` from the consumer's own
`requires-python`.** Taken 2026-08-30. It is the only route where the editor and CI read the same
answer, which is the entire point of the plan; A explicitly fails that column and C buys it only by
making dev run the floor. The two objections that had it deferred both turned out to be weaker than
they read:

- **It is not blocked on `scaffoldapy`.** The tier question fans _out_ to `requires-python`, and
  `requires-python` is exactly what B reads — so B is correct before the tier mechanism lands and
  stays correct after, with nothing to redo. Only C genuinely needs the tier, because only C has to
  decide what a venv is built with. This plan's `depends_on: [scaffoldapy]` was removed on that
  basis.
- **Its cost is not the cost a per-repo append pays**, which is what the now-retired
  `2026-08-29-pytest-ini-anyio-mode.md` assumed when it said the two should be decided together.
  Derivation and preservation are different mechanisms: a derived file is still fully determined by
  the canonical copy plus one declared input, so `configs.diff` applies the same derivation and
  still compares exactly, and "why does this repo's config differ" keeps a single answer — its
  `requires-python` differs. Preservation is the one that gives that question two answers and leaves
  `diff` nothing to check against. Both plans are answered the same way after all, just not with the
  mechanism either of them expected: **pulled configs are derived from declared facts about the
  consumer, never preserved hand-edits.**]

### The matrix case, which is what nearly forced a blunt answer

The objection raised against putting any floor in the config: a repo running a Python matrix in CI
wants static analysis at more than one version, and a config file holds one. Answered — **both tools
take a per-run override that beats the config**, measured 2026-08-30 on basedpyright 1.39.10 and
ruff 0.16.3, over `def identity[T](value: T) -> T`:

| run                                                          | result                                                                |
| ------------------------------------------------------------ | --------------------------------------------------------------------- |
| `pyrightconfig.json` pins `"pythonVersion": "3.11"`, no flag | `error: Function type parameter syntax requires Python 3.12 or newer` |
| same file, `basedpyright --pythonversion 3.12`               | 0 errors, 0 warnings                                                  |
| `requires-python = ">=3.11"`, no `ruff.toml`                 | `invalid-syntax: Cannot use type parameter lists on Python 3.11`      |
| same, `ruff check --target-version py312`                    | All checks passed                                                     |

So the floor lives in the config, where the editor can see it, and a matrix job overrides per entry.
`quality.type-check` and the ruff tasks grow an optional `--python-version` that forwards to each
tool's own flag.

[DECISION: **CI does not wire that flag in by default.** Static analysis checks source against the
_declared floor_, and the floor is one value however many interpreters the tests run on — a second
version only catches a `sys.version_info`-gated branch. Real, but narrow enough that paying for it
everywhere is the wrong default. The flag exists so a repo that wants it can ask; nothing in the
shipped workflow asks on its behalf. Taken 2026-08-30 under an explicit "simplicity first"
instruction.]

[PITFALL: `pyrightconfig.json` is JSONC and this repo's copy is roughly half comments, each one
carrying the rationale for a rule. Deriving a value into it must be a one-line rewrite of a
placeholder the canonical file already carries — parsing and re-dumping the JSON destroys every
comment, which is most of the file's value.]

## Open questions

**Answered 2026-08-29 (ruff 0.16.3), and the answer is "yes, in two directions at once."** Probed in
three scratch projects differing only in `requires-python`, each carrying the shipped `ruff.toml`
with the pin removed, over a file using PEP 695 `def identity[T](value: T) -> T`:

| `requires-python` | `ruff check` on PEP 695 | `linter.unresolved_target_version` | `formatter` / `analyze` |
| ----------------- | ----------------------- | ---------------------------------- | ----------------------- |
| `>=3.11`          | syntax error            | 3.11                               | 3.11                    |
| `>=3.12`          | clean                   | 3.12                               | 3.12                    |
| _field absent_    | clean                   | **none**                           | **3.10**                |

So a consumer with no `requires-python` does not fall back to one default — the linter falls back to
_no version at all_ and accepts the newest syntax, while the formatter and `analyze` fall back to
3.10. With the pin still in place that same consumer got 3.11 for all three (measured by overriding
`--config 'target-version="py311"'` in the same project), so the pin was doing real work in exactly
this one case and nowhere else. Deliberately not fixed by keeping the pin: a package with no
`requires-python` is broken independently of ruff, and the shipped comment now says so.

Two further questions surfaced here and were **rehomed 2026-08-30**, because neither is this repo's
to answer and carrying them here blocked a plan that cannot resolve them:

- **What a 3.11 floor means for skills**, which run as bare `python3` with no resolver in the
  picture — filed for `power-user-linux-setup` as `2026-08-30-python-floor-wording-for-skills.md`,
  whose `2026-08-29-python-floor-rule-in-the-global-agents-md.md` is taking the rule to a permanent
  home in `~/AGENTS.md`. (Filed for that private consumer first, on the grounds that its
  `2026-08-29-python-version-floors.md` owns the tier design; moved the same day, because this is a
  question about the rule's wording rather than its mechanism.) Rehoming it turned up one correction
  worth having: bare `python3` resolves to an active venv's interpreter, not the distro's, so the
  machine-version framing this plan used was only true of the system reading.
- **Whether an application-tier repo gets a single-version CI matrix** or keeps this repo's
  3.11–3.14 range ([`../contributing/quality-gate.md`](../contributing/quality-gate.md)) — filed for
  `scaffoldapy` as `2026-08-30-application-tier-ci-matrix.md`, a template question rather than this
  one. The two answers still have to agree with the floor derived by `configs.pull`.

## Verification

The ruff half is verified **here**: `inv quality.precommit` green on the pulled file (471 tests),
and `ruff check --show-settings` reporting 3.11 from `requires-python` with no pin present. That is
the whole of what this repo can prove on its own.

~~It is **not** verified at a consumer, and cannot be yet~~ — **verified at consumers since
2026-09-05**, below. The ordering hazard that note described is in
[`../contributing/consumer-sweep.md`](../contributing/consumer-sweep.md) now: nothing reaches a
consumer until `inv repo-tasks.update` moves the global tool, and a `configs.diff` run before that
reports "up to date" against the old package.

### What the derived `pythonVersion` found at consumers (moved 2026-09-26)

Moved here from the now-retired `2026-08-25-consumer-transitions.md` when it was retired, because
this plan owns `c514bd9` and the finding is about what that commit does. **It is the only change in
that plan's whole sweep that found a defect rather than a difference**, three consumers out of five:

| repo                     | where the above-floor syntax was                | resolved                           |
| ------------------------ | ----------------------------------------------- | ---------------------------------- |
| `power-user-linux-setup` | two test modules, `from typing import override` | 2026-09-05, `typing_extensions`    |
| a private app            | four modules, **two shipped in the wheel**      | 2026-09-13, floor raised to `3.14` |
| `agent-skills`           | one test module                                 | not yet — filed there              |

All three declared `>=3.11`, developed on a 3.14 venv, and carried no `pythonVersion`. The first
one's `pyproject.toml` even declared `typing-extensions` as a dev dependency with a comment saying
why, and a third module already used the right import; the other two had drifted.

[PITFALL: **the absent guard is the expensive one, and it is invisible by construction.** Nothing in
any of the three was failing. A suite run on 3.14 and a type check run on 3.14 agree perfectly, and
a green gate is exactly what a repo with no floor check looks like. Each occurrence reads as that
repo's own small oversight until they are put side by side.]

The private app answered it the other way round from the expected one — the floor moved up to meet
the code rather than the code down to the floor — and that is a valid answer too. The claim this
derivation makes is that it forces the question to be asked, not which way it is answered. And
raising a floor turns the pulled `ruff.toml`'s `UP` rules on at the new floor, so that sweep's first
red was lint, not the type check; that consequence is recorded in `consumer-sweep.md`.

**The basedpyright half landed 2026-08-30** (`b79b76a`, `c514bd9`, `db5d8d2`), verified here to the
same depth and no further:

- `configs.pull` derives `pythonVersion` from `requires-python`, omitting the key entirely when a
  project declares no floor — the ruff decision's shape, so neither tool imposes a floor nobody
  chose. `_diff_config_files` applies the same derivation, and a unit test pins the invariant that
  makes the whole thing work: a pull under a non-default floor followed by a diff reports up to
  date.
- Pulled into this repo's own root. `inv quality.precommit` green with basedpyright now checking at
  3.11 rather than the 3.14 interpreter it had been finding — 0 errors, 0 warnings, 489 tests — so
  nothing here was leaning on syntax above its own declared floor.
- `configs.promote` grew a guard in the same commit: the derived lines are restored to the package's
  own values before a root file is written back, so this repo's floor cannot become everyone's by
  the promote path. That was a hole the derivation itself opened.

~~[UNVERIFIED: that the editor half actually pays off~~ — **verified 2026-09-26, basedpyright
1.39.10.** The language server picks up the derived `pythonVersion` and flags floor-violating syntax
in an unsaved buffer. Measured by driving `basedpyright-langserver --stdio` the way an editor does:
`initialize` on a workspace root, `didOpen` a buffer that exists nowhere on disk, then read the
`publishDiagnostics` it pushes. The buffer imports `typing.override` and uses a `type` alias and
`def f[T]`, all 3.12+.

| workspace                             | `pythonVersion` | floor errors published                     |
| ------------------------------------- | --------------- | ------------------------------------------ |
| this repo, its real derived config    | 3.11            | 3 — the import, the alias, the type params |
| scratch, config holding only that key | 3.11            | the same 3                                 |
| scratch, config holding only that key | 3.14            | **0**                                      |

The third row is the control, and it is what makes this evidence about the **config** rather than
the interpreter. This venv has been on 3.11 since route C, so errors in the first row alone could
have come from the interpreter. All three runs resolved that same 3.11 interpreter, and the 3.14
config silenced every error, so the value in the file is what the server checks against.
`lsp-floor-probe.py`, attached, is the probe.

Not covered: an editor running a **different** server, such as Pylance in VS Code. It reads
`pyrightconfig.json` by the same rules as upstream pyright, but that was not run here.

## Route C happened anyway, two weeks after being rejected (2026-09-13)

The rule was restated by the user, unprompted, in the same words as 2026-08-29. Checking what
actually enforces it here turned up the one place this repo was not on its floor — and it is the
place none of the three routes was looking at.

**Everything committed was already correct**: `requires-python`, the classifiers, `.python-version`
(`9d4bd01`), the derived `pythonVersion`, ruff inferring 3.11 with no `target-version`, and a CI
unit matrix starting at 3.11. **The `.venv` was on 3.14.5.**

Not this repo's doing. `power-user-linux-setup`'s `[packages.uv-env]` exports `UV_PYTHON="3.14"` in
every shell, and uv ranks an environment variable as an explicit interpreter request **above**
`.python-version` — which `venv.pin`'s own docstring already records as a pitfall, measured on uv
0.11.19. So the pin this repo added was overridden from the day it landed, and nothing said so
except `inv venv.check`, which nothing runs.

[PITFALL: **the pin is not a weak defence here, it is not a defence at all.** A repo with
`.python-version` and a repo without are in the same state while that variable is exported. Measured
across the personal account the same day: seven of nine repos develop above their declared floor,
this repo was one of them, and it is the only one that had a pin. Filed for that repo as
`2026-09-13-uv-python-defeats-every-library-floor.md`, with the table — it cannot be fixed from
here, since the variable and the setting that generates it are both theirs.]

**So route C is now this repo's actual state, by `inv venv.recreate` rather than by decision**, and
it costs nothing it was predicted to cost: the full gate passes on 3.11.15, 691 tests, 0 type
errors. That is worth recording precisely because the route was rejected on a cost — "dev runs the
floor rather than the newest" — which turns out to be the whole of it, and which this repo pays
happily given it type-checks at the floor already. It does not reopen the decision: B is what makes
the _editor_ and CI agree, and a venv is not a config file. C is a per-repo habit that B does not
replace.

[PITFALL: it also does not stay fixed. Nothing here outranks the variable except `venv.recreate`'s
own explicit `--python`, so a bare `uv run` or `uv sync` in this tree rebuilds the venv at 3.14
silently — that is the `uv run` destroying-the-venv finding, and it is the reason the filed plan
argues the machine-level fix comes before the per-repo one.]

**The declared half is now pinned by a test** rather than by six files quietly agreeing:
`test_source_conventions.py`'s
`test_every_declaration_of_the_python_floor_agrees_on_the_library_tier` asserts 3.11 against
`requires-python`, the classifiers, `.python-version` and the CI matrix, as a literal rather than a
consistency check — four files agreeing on 3.12 is the move the rule exists to stop. Verified by
moving the constant and watching all four fail. It cannot see the venv, and says so.

## The tier question is settled, and this plan is no longer where it lives (2026-09-18)

The user settled the whole family's categories. **The rules live in
`scaffoldapy/plans/2026-09-18-python-version-tier-rules.md`** (in the store until that repo absorbs
it), because which tier a project is in is a generation-time answer that fans out to
`requires-python`, `.python-version`, the CI matrix and the first sync. That is the same split this
plan already made on 2026-08-30 — "leave the tier question itself to `scaffoldapy`" — now with the
answer filled in rather than deferred.

[DECISION: **`repo-tasks` is library tier, and the reason is sharper than "consumers pull configs
from it".** Resolved by the user 2026-09-18: it can be reached as a user-wide `uv tool` install
**and** be resolved into a project's own venv, which `invoke-stubs` and `power-user-linux-setup`
both do. A repo that is usually a tool but can be a dependency is a dependency, so the floor has to
hold for the venv case however rarely it is the one in use. That is why this repo is 3.11 while
`scaffoldapy` and `power-user-linux-setup` are 3.14 — nothing resolves either of those into anyone's
environment.]

The one genuinely new category the exercise produced is the one this plan could not have seen, since
it is about artifacts rather than configs: **a repo whose shipped artifacts run on an interpreter it
does not choose develops at those artifacts' floor.** `agent-skills` is that case — its skill
scripts are run by a consumer's ambient `python3` with no resolver anywhere in the path, so its dev
venv being the floor is what makes its ordinary test run the check. Filed there as
`2026-09-18-python-floor-for-shipped-skill-scripts.md`, along with the finding that two of its
twelve scripts already die below 3.11 on an unguarded `import tomllib` and say nothing about why.

[DECISION: **PEP 723 plus `uv run` was considered for those scripts and rejected on the
requirement**, not on the mechanics — skills must work with no uv and no special setup. Recorded
here because the measurement behind it is this repo's kind of finding and would otherwise be lost:
`UV_PYTHON` overrides a script's own `requires-python` exactly as it overrides a project's, so even
that mechanism would not have bound on this machine. uv prints
`warning: The requested interpreter resolved to Python 3.14.5, which is incompatible with the
script's Python requirement`
and proceeds.]

[DEFERRED: retire this plan once the rules file is absorbed into `scaffoldapy` and the
`[UNVERIFIED:]` about the editor half is either checked or dropped. The reasoning about routes A/B/C
is the part worth keeping and has no home yet outside this file; the tier question it kept deferring
is answered elsewhere now, and two files describing one rule is how the rule drifts.]

## Attachments

- `lsp-floor-probe.py` — committed, 3 KB, attached 2026-09-26
