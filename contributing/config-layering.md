# Config layering: a repo's overrides in the tool's own file

Why `configs.pull` writes ruff, dprint, Biome and pyrefly into `.repo-tasks/` as bases and leaves
each tool's own file in the repo to the repo, and why the other four shipped configs stay root
copies. The code is `layering.py` (the table, the stubs, `configs.migrate`), `layering_probes.py`
(what `inv doctor` asks each tool) and `configs.py` (what a pull writes). The evidence is a probe
tree per tool, run on 2026-12-21 against ruff 0.16.3, dprint 0.56.1, Biome 2.6.11, pyrefly 1.5.3,
basedpyright 1.39.10, pytest 9.1.1, zizmor 1.30.1 and shfmt 3.13.1, on Windows only; the raw trees
are local and not committed, and every row below was run and not read off a document.

[DECISION: **one config file per tool, a repo's overrides in the tool's own canonical file in the
repo root, extending a shipped base in `.repo-tasks/`; a small written merge only where a tool
cannot extend.** The user, 2026-12-21: "i want to have one config file per tool, not an overcrowded
toml file for everything. we don't do that for pyproject.toml, and we shouldn't here either, except
where we can't extend something. ideally the project overrides live in the canonical file in the
project root". Before this, every shipped file was copied whole and overwritten by every pull, so a
repo that needed one setting different edited a file the next pull undid, or waited for a change
here.]

## What a repo has

| **Tool**     | **Shipped base, overwritten by a pull**                                                  | **The repo's own file, never overwritten** | **Says**                                        |
| ------------ | ---------------------------------------------------------------------------------------- | ------------------------------------------ | ----------------------------------------------- |
| **ruff**     | `.repo-tasks/ruff-base.toml`                                                             | `ruff.toml`                                | `extend = ".repo-tasks/ruff-base.toml"`         |
| **dprint**   | `.repo-tasks/dprint-base.json`                                                           | `dprint.json`                              | `"extends": ".repo-tasks/dprint-base.json"`     |
| **pyrefly**  | `.repo-tasks/pyrefly-base.toml`                                                          | `pyrefly.toml`                             | `extends = ".repo-tasks/pyrefly-base.toml"`     |
| **Biome**    | `.repo-tasks/biome-base.json`                                                            | `biome.json` in each JavaScript root       | `"extends": ["../.repo-tasks/biome-base.json"]` |
| **the rest** | none: `pyrightconfig.json`, `pytest.ini`, `zizmor.yml`, `.editorconfig` stay root copies |                                            |                                                 |

A pull writes the four bases (Biome's only where `[javascript] roots` is declared, the rule the
JavaScript half was already under), writes each tool's own file as a stub **only where it is
absent**, and never overwrites a root `ruff.toml`, `dprint.json`, `biome.json` or `pyrefly.toml`.
Biome's file is one per declared root because each root is its own project, and its path is spelled
relative to the file that holds it, with a `./` or `../`: a bare `.repo-tasks/biome-base.json`
resolved from the repo root and failed from a subfolder with "invalid package name".

**pyrefly is the exception to the stub.** Having a `pyrefly.toml` is what switches
`quality.type-check` from basedpyright, so a stub from a pull would adopt every repo at once, with
no trees and no Python floor. `typecheck.adopt` writes that file, and writes it extending the base.
`configs.migrate` likewise leaves a repo with no `pyrefly.toml` alone.

## Why four tools and not seven

The test was whether the tool can extend a file in another directory, measured per tool:

| **Tool**         | **Extends a file in `.repo-tasks/`**  | **What merges and what replaces**                                                                               | **A missing base**          |
| ---------------- | ------------------------------------- | --------------------------------------------------------------------------------------------------------------- | --------------------------- |
| **ruff**         | `extend`                              | `ignore` and `extend-*` merge; `select`, `per-file-ignores`, `exclude` and the whole `banned-api` table replace | exit 2, loud                |
| **dprint**       | `extends`                             | `excludes` and `plugins` add; plugin sections deep-merge; a child `!x` does not undo a base exclude             | exit 11, loud               |
| **Biome**        | `extends`, an **array**               | objects deep-merge; `files.includes` concatenates                                                               | exit 1, loud                |
| **pyrefly**      | `extends`                             | `[errors]` merges per key; a child `[[sub-config]]` replaces the base's list                                    | exit 1, loud                |
| **basedpyright** | `extends`                             | rule keys merge; `include` and `executionEnvironments` inherit but resolve against the base                     | **continues on defaults**   |
| **pytest**       | none                                  | nothing merges; `-c` re-roots to the base's directory                                                           | n/a                         |
| **zizmor**       | none (`extends:` is an unknown field) | no merge                                                                                                        | n/a                         |
| **editorconfig** | none (shfmt walks up from the script) | no merge; a partial root loses keys                                                                             | silent: shfmt falls to tabs |

So four tools layer and three cannot, which is the user's rule applied: where a tool cannot extend,
the file stays a root copy and a repo's change comes from the small merge that already exists
(`[pyright] extra-include`, the derived `anyio_mode`). basedpyright is no longer the shipped type
checker, so its `include` problem left the design with it.

[DECISION: **an extension replaces by default, so the stub says so.** Every replace-by-default key
in the table has an additive twin (`extend-select`, `extend-per-file-ignores`, `extend-exclude`),
and the ruff stub names the ones that do not. A repo that sets `select` or the `banned-api` table
restates the whole thing, which is a trap the stub's comment is the only warning of.]

**The bases keep ruff and dprint out of `.claude/worktrees`**, the other checkouts of the same repo
that agent sessions work in: a format run in the main checkout once rewrote 25 files of another
session's. Probed on 2026-12-26 with no global git ignore: ruff and dprint walked in, pyrefly did
not, and the shell, Dockerfile and workflow linters are handed git's file list, which never holds a
nested checkout's files. Ruff's entry is `../**/.claude/worktrees`, out of the base's own folder;
`**/` alone looked right on Windows and did nothing on Linux. **Biome walks in where a JavaScript
root is the repo root**, and stops on the nested `biome.json` it finds there. That exclude cannot
ship in `biome-base.json`: a base carries no `files.includes`, since Biome concatenates the lists
and a base's `**` would widen a repo that narrows its own. Such a repo adds
`"!**/.claude/worktrees"` to its own `biome.json`.

## Why a base is written for its own directory, and named `*-base.*`

[DECISION: **every path inside a base is relative to `.repo-tasks/`.** A tests tier is
`../tests/**`, never `tests/**`, and a base carries no `project-includes`, `files.includes` or
`python-version`, which are the repo's to say.] The tools do not agree on what a path in an extended
file is relative to, and the wrong answer is silent:

| **Tool**    | **A path in the base is relative to** | **Written the old way**                                                       |
| ----------- | ------------------------------------- | ----------------------------------------------------------------------------- |
| **ruff**    | the base's directory                  | `per-file-ignores "tests/*"`, `src` and a slash-bearing `exclude` never match |
| **dprint**  | the repo root                         | works as written                                                              |
| **Biome**   | the repo root                         | `files.includes "../src/**"` matched nothing                                  |
| **pyrefly** | the base's directory                  | `[[sub-config]] matches "tests/**"` applied to nothing; `../tests/**` works   |

`tests/unit/test_layering.py` fails on a root-relative path in any base and on an include list in
one, and `test_pyrefly_profile.py` pins pyrefly's tests tier by running pyrefly against it, in both
spellings. The shipped ruff base has no path-bearing key today; a new one is probed with
`ruff check --show-settings` before it ships.

[DECISION: **the base is named for what it is, never for the tool.** dprint finds a `dprint.json` in
a subdirectory as a nested project config, and the root's `includes` then stopped restricting that
directory; ruff treats a `ruff.toml` inside a directory as that subtree's own config, so a
`select = ["B"]` child still reported `F401` there. `dprint-base.json` and `ruff-base.toml` avoid
both, and `test_a_base_is_never_named_for_the_tool_it_extends` keeps it so.]

`.repo-tasks/` is not hidden from the tools that matter: ruff, dprint and Biome do not skip it and
format or lint what is in it, which is correct, since the bases are files this repo ships. pytest,
basedpyright and pyrefly skip dot directories, which is also correct. git lists it normally, but a
`.gitignore` line such as `.*` hides **new** files there from
`git ls-files --others
--exclude-standard`, so `inv doctor` and `configs.migrate` say so and name
the line to add.

## The three silent passes, and what `inv doctor` asks for each

Each of these exited 0 with a wrong answer. A check that cannot fail looks the same as one that
passes, so `inv doctor` does not look at files: it asks each tool for the settings it **resolved**
and looks for ones only the base can have supplied.

1. **A child holding only `extends` analysed zero files** (basedpyright: `0 errors`, exit 0,
   `filesAnalyzed=0`). pyrefly's equivalent is a hard error, `No Python files matched pattern`, and
   `pyrefly dump-config --full` surfaces it without checking anything. The probe runs that and reads
   the resolved `preset`.
2. **A Biome base `files.includes` written for its own directory matched nothing**, so `biome check`
   said `Checked 1 file` (its own `biome.json`), exited 0, and a broken `src/f.js` went unseen. The
   shipped base has no `includes`; the probe also names one source file of the root to
   `biome check`, which answers `Checked 0 files` when it is ignored, and reads
   `biome rage
   --formatter` for the base's line width, indent style and quote style. `biome rage`
   exits 0 on `Status: Failed to load`, so its status line is what is parsed.
3. **A path in a base written for the repo root.** ruff's `tests/*` and pyrefly's `tests/**` load
   fine and apply to nothing. The ruff probe reads `ruff check --show-settings` for the base's
   `line-length`, isort section order and `banned-api` table (a base that was not read leaves
   `line_length` at 88); the pyrefly probe reads where the resolved tests tier points, which is
   `<repo>\tests\**\*` when right and `<repo>\.repo-tasks\tests\**\*` when not.

A setting the repo's own file also sets is skipped, since the report could not tell whose it is; if
every one is skipped the exit code alone said the base was found, and the line says so. dprint's
probe is `dprint output-resolved-config`, which resolves remote plugins: it runs with a proxy
nothing listens on, so a warm cache answers without the network and a cold one fails in under a
second, reported as "not verified" and not as broken. Doctor stays read-only and offline.

A fourth shape is caught without a tool: a root file that **does not extend its base**. It is the
whole failure mode of an unmigrated repo, a base that is current and a tool reading something else,
and `configs.pull`, `configs.diff`, `consumers.diff` and `inv doctor` all report
`layering inactive
for <tool>: <file> does not extend .repo-tasks/<base>`.

## Moving a repo: `configs.migrate`, never a pull

[DECISION: **one layout, entered through an explicit task**, revised the same day from a switch on
whether `.repo-tasks/` exists. A switch meant two shipped sets of base files, one root-relative and
one directory-relative, kept in step for as long as any consumer stayed on the old one. Every
consumer is pinned by tag and the six are the user's own, so a single layout and a loud signal is
simpler and safer than a transition mode.]

A pull never rewrites a file the repo owns, an unedited old copy included
(`test_pull_never_runs_the_migration`). `inv configs.migrate`:

- a root `ruff.toml` or `dprint.json` equal to the **previous shipped copy** becomes the stub, and
  an absent one is written as the stub;
- a `pyrefly.toml` or a JavaScript root's `biome.json` that extended the old root-level base is
  pointed at `.repo-tasks/`, nothing else in it changes, and the old root `pyrefly-base.toml` or
  `biome-base.json` is deleted if it is still the shipped copy;
- a file with **local edits is left untouched**, the settings that differ from the base are listed
  (key by key, list entries added or dropped, a key the base has that the file lacks), and the task
  exits 1 so a sweep notices;
- it prints a diff before it writes, says "nothing to change" on a second run, needs the bases
  already pulled, and never touches `.gitignore`.

The previous shipped copies are `src/repo_tasks/configs/legacy/*.txt`, the single place that knows
them; `.txt` so dprint and ruff leave the bytes alone. They recognise only the **immediately
previous** text: a consumer several releases behind sees more differences than it made.

## What was rejected

- **A section per tool in `repo-tasks.toml`** (`[ruff]`, `[dprint]`, `[pytest]`, ...), merged into
  the written file by a pull. The overcrowded file the user ruled out, and a second spelling of
  every setting the tool already has a name for; reading ruff's rules would then mean reading two
  files. It is still the shape for a tool that cannot extend, and `[pyright] extra-include` is its
  one instance.
- **An `overrides/` folder of fragments** per tool. It needs a merger that understands each tool's
  replace and add semantics, which is exactly what `extend` already is; the probes found the
  semantics differ per key, so a merger would be a second, worse copy of each tool's own.
- **`extends` for basedpyright.** `include` and `executionEnvironments` inherit but resolve against
  the base, so a consumer that checks nothing passes (`filesAnalyzed=0`), and a missing base
  continues on defaults. `contributing/file-discovery.md` has the spike. pyrefly replaced it.
- **A switch on whether `.repo-tasks/` exists**, above.
- **Running the migration from `configs.pull`.** A pull is what a bump runs, and it would rewrite
  files the repo owns without being asked.
- **A stub for every tool from every pull**, pyrefly included, above.

## Not covered

`[tool.ruff] extend` inside `pyproject.toml`, which a repo with a `ruff.toml` ignores anyway
(`configs.pull` already says so), and anything on Linux, WSL or macOS: every probe ran on Windows.
