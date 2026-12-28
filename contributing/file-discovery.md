# File discovery and `.gitignore`

Which of the tools `quality.py` wraps skip gitignored content on their own, which are blind to it,
and why the shipped configs are include-shaped rather than carrying exclude lists. Extracted from
the now-retired `plans/2026-08-19-gitignore-tool-alignment.md`. The one question it left open,
whether an unchecked tree can be noticed, was answered and built 2026-09-26; see the end of the next
section.

The guiding principle: **`.gitignore` absorbs as much of this as it can** — one declaration,
respected automatically by every tool that supports it — and a tool's own exclude list is reserved
for what that tool will not skip via `.gitignore` no matter what.

## The rule: includes, not excludes

[DECISION: excludes do not belong in tool configs outside `.gitignore`, as a default posture. An
exclude list is brittle in a way an include list is not — it goes wrong the moment somebody adds a
directory and nobody remembers to update it, whereas a new directory simply is not picked up by an
include-shaped config until someone opts it in. Stated 2026-08-23.]

`contributing/test-tiers.md` applies the same rule to `pytest.ini`'s `testpaths`, and
`pyrefly.toml`'s `project-includes` is the rule's other main instance.

**An include list has the mirror of an exclude list's cost: a new tree is silently unchecked.** So
`project-includes` is the repo's own list, and the gap is reportable: `inv configs.check-include`
reports tracked `.py` files covered by neither it nor `repo-tasks.toml`'s `[typecheck] unchecked`,
which names a tree left out on purpose, with the line that fixes it. Settled 2026-09-26, over
deriving the list from every tracked tree, which would give a deliberately untyped tree no way out.
That case appeared on the check's first run here: `plans/` holds a plan's probe script.

## Three ways a tool gets gitignore-awareness

Measured per tool against probe trees, not read off documentation since the docs alone have been
wrong about this before.

| tool                                  | respects `.gitignore`                           | additive exclude                                   | additive include   |
| ------------------------------------- | ----------------------------------------------- | -------------------------------------------------- | ------------------ |
| ruff                                  | **yes**, `respect-gitignore` on by default      | `extend-exclude`                                   | `extend-include`   |
| dprint                                | **yes**, plus `.git/info/exclude`               | `excludes` is already additive on top of gitignore | —                  |
| shellcheck, shfmt, actionlint, zizmor | **by construction** — see below                 | n/a                                                | n/a                |
| pytest                                | **no**                                          | `norecursedirs` **replaces** its default list      | `testpaths`        |
| pyrefly                               | **yes**, `use-ignore-files` in the shipped base | `project-excludes`                                 | `project-includes` |

### 1. The tool does it itself

**ruff** respects `.gitignore` natively with no config. Confirmed against `power-user-linux-setup`:
`ruff check .` surfaces 0 hits from its gitignored `reference/` tree, while `ruff check reference/`
— bypassing normal file discovery — surfaces 143. Confirmed again locally against ruff 0.16.3: a
gitignored `generated/` directory produced zero findings with no `exclude` of any kind, while the
tracked `src/` file was flagged. An `extend-exclude` naming a directory that does not exist is not
an error.

**dprint** respects `.gitignore` and `.git/info/exclude` by default (`--no-gitignore` opts out); a
gitignored file can be un-excluded with a negated glob. Git's _global_ excludes file is deliberately
**not** respected unless `DPRINT_GLOBAL_GITIGNORE=1`, because it is machine-specific and would make
CI disagree with a developer's machine. So `dprint.json`'s `excludes` only ever needs entries for
**tracked** files that must not be formatted — `uv.lock` and the helm `templates/*.yaml` entries are
exactly that, and neither could be expressed via `.gitignore`.

### 2. This package hands the tool its file list

`projects.py`'s `tracked_files()` runs `git ls-files --cached --others --exclude-standard` and every
file-gated step feeds on it: `quality.py`'s `_sh_files` (shellcheck, shfmt) and `_workflow_files`
(actionlint, zizmor), and `docs.py`'s listing. `--exclude-standard` is git's own ignore handling, so
gitignore-awareness here is a property of **this package**, not of any of those four tools — none of
them needs configuring for it, and a tool added to a file-gated step inherits it for free.

The same call also picks up untracked-but-not-ignored files, which is what lets a step see a file
written a moment ago and never `git add`ed.

[PITFALL: an earlier version of this audit described `_sh_files` as calling `fd -e sh .`. It did
not, and had not for some time. The conclusion happened to be the same — gitignore-aware for free —
but for the wrong reason. Read the code before describing what a discovery step does.]

### 3. The tool is blind, and the include list does the work

**pytest** has no git integration. `norecursedirs` has a default list (`.*`, `build`, `dist`, `CVS`,
`_darcs`, `{arch}`, `*.egg`, `venv`) and **setting it replaces that default** — `testpaths` is the
include-shaped lever and the one to reach for; see `contributing/test-tiers.md`.

**pyrefly** reads ignore files, and checks only what the repo's `project-includes` names. The
entries are spelled `src*`, `tests*`, `tasks*`: a literal path that does not exist is a config
error, and a glob that matches nothing is not.

## `.gitignore` itself is not this package's file

[DECISION: `scaffoldapy` owns `.gitignore` outright — source of truth and updates both, not split
(resolved 2026-08-19). `repo_tasks` does **not** distribute or own it in any form; it is absent from
`configs.py`'s `_CONFIG_FILES` and from the package's `configs/` directory. A split "one repo seeds
it, another keeps it current" ownership is the same divided-responsibility failure that let this
repo's own config files stall at their initial-commit snapshot.]

[DECISION: the content is seeded from [`github/gitignore`](https://github.com/github/gitignore)'s
`Python.gitignore`, not authored by hand — the same upstream PyCharm's own bundled `.ignore` plugin
([JetBrains/idea-gitignore](https://github.com/JetBrains/idea-gitignore)) generates from, per its
own README. Reuse actively-maintained upstream work rather than rolling our own. Confirmed
2026-08-19, from the plugin's README rather than inferred.]

The consequence for this package looked like a dependency it cannot see: the shipped configs assume
certain paths are gitignored — that assumption is the entire basis of "ruff needs zero manual
excludes" — so a consumer whose `.gitignore` is missing one of them would break that assumption
invisibly, with no connection back to the cause. The one path this package's own behaviour depends
on is `.venv`, and the assumption turns out to hold there by construction.

[DECISION: **no `git check-ignore` gate step for `.venv`, because the venv ignores itself.**
Measured 2026-09-05: `uv venv` writes `.venv/.gitignore` containing `*`, and so does Python 3.14's
stdlib `venv`. In a scratch repo with no root `.gitignore` at all, `git check-ignore .venv/` and
`.venv/pyvenv.cfg` both report ignored via that nested file, and
`git ls-files --others --exclude-standard` lists nothing from the venv — so `tracked_files()`, ruff
and dprint never see it whatever the root file says. `venv.create` only ever uses uv. A gate step
checking the root entry would therefore pass in every consumer for a reason unrelated to their
`.gitignore`: nearly inert, which is the worse answer for the same decision — the same shape
[`quality-gate.md`](quality-gate.md) records for the bandit subprocess rules, which cannot see the
`c.run` calls this package shells out through. A venv created by a tool that does not self-ignore is
the only case left, and none of this family's tooling can produce one.]

The wider question — is a repo's `.gitignore` complete, does it match upstream `github/gitignore`,
should a new community entry be adopted — is agent judgement rather than code: fuzzy, infrequent,
and better served by reading the actual diff than by a hard-coded rule. It belongs with
`scaffoldapy`, which owns the file.
