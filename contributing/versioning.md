# Versioning

What a version number is in this repo, who is allowed to write one, and how a single logical version
is expressed across a python package, a docker image, and a helm chart. For the branch/PR mechanics
that surround a release, see [`release-flow.md`](release-flow.md).

## Scheme: semver, bumped explicitly

`major.minor.patch`, and the part is **always an explicit argument** — never inferred from commit
messages. That is the load-bearing decision, not an incidental one: automatic inference is what
creates the gitflow problems described under "Tool choice" below, and not depending on it avoids
them entirely rather than working around them.

## What minor and patch mean here — the shipped surface, not breakage

**They do not mean what SemVer's parts mean, and that difference is invisible from the number**, so
it has to be read rather than assumed. `repo-tasks` is `0.x` and stays there until it is fully
developed; under SemVer `0.x` already permits anything to change at any time, so classifying each
change as breaking or not would buy a guarantee nobody is making, at the cost of a judgement call on
every release. The parts are therefore free to carry a more useful signal:

- **minor (`0.X.0`)** — a surface below moved. "Pulling this will change something in your repo."
- **patch (`0.X.Y`)** — none did. "Upgrading is a no-op for you": internals, tests, docs, or a fix
  behind an unchanged surface.

[DECISION: the test is **"would a consumer's repo look different, or would any file they wrote stop
working?"** — a question with a mechanical answer, not an assessment. That is what makes the rule
enforceable later by a task diffing the paths below rather than by whoever remembers.]

The surface, audited 2026-09-04. **Files this package writes into a consumer's repo:** the six
`configs.pull` files (`ruff.toml`, `pyrightconfig.json`, `dprint.json`, `pytest.ini`, `zizmor.yml`,
`.editorconfig`); the `repo-tasks-quality` entries `configs.ensure-deps` splices into their
`pyproject.toml`; `tasks.py`; `bootstrap-repo-tasks.sh`; `.python-version`. (Until 2026-11-25 also
`.claude/settings.json` and the `CLAUDE_ENV_FILE` it named, from the retired
`agents.wire-claude-hook`.) **Contracts they author or name:** the `repo-tasks.toml` schema; the
`repo-tasks-quality` group's contents; `inv` task names; `from repo_tasks import ns`; every task
module being importable, which makes **module names API**; `configure` staying unnested;
`bootstrap.sh`. **Called by other repos:** `.github/workflows/security-reusable.yml`.

[PITFALL: a first pass at this list had four entries and missed nine, all of them in the
writes-into-a-consumer's-repo group. A rule checked against an under-counted surface reports "patch"
for a release that rewrites `.python-version` in every consumer repo — worse than having no rule,
because it would be trusted. When adding a task that writes a file into the calling repo, add it
here in the same commit.]

Because the surface is broad, **minors are common and patch is narrow.** That is the rule working,
not a flaw in it.

**Exercised for real on `v0.3.0`**, 2026-09-08: diffing the enumerated surface over the 125 commits
since `v0.2.0` showed four shipped files moved and three new task modules, so minor, and no
judgement call arose at any point in deciding it. That is the property the rule is for — the answer
came from a diff rather than from an assessment of what the release "felt like".

[DECISION: at 1.0 exactly one rule is added — breaking goes to major — and minor and patch keep the
meanings consumers already learned. Nothing has to be re-explained, which is what makes this
reinterpretation safe to adopt now rather than a debt.]

## Grouping: what bumps together

Versions are per-_group_, not per-repo and not strictly per-project:

- A python project is its own group by default (`group == name`).
- A docker image and the Helm chart that wraps **that specific image** share one `group` and bump
  together, because a chart's `appVersion` is meaningless independent of the image it deploys.
- Anything with no `group` key is its own independent group.

`version.py` bumps and tags one group at a time. An unrelated shared library elsewhere in the repo
keeps its own version, untouched by that release. Group membership is resolved from
`projects.py`/`repo-tasks.toml` at call time.

**A group's version lives in a python project's `pyproject.toml`.** `_resolve_project` matches a
group name against a discovered python project, so every group needs one — a docker image and chart
grouped under a name no python project answers to cannot resolve `current_version` at all, and
`docker.build`/`helm.push`/`version.bump` all fail on it. `tests/fixtures/sample-service` is the
shape that works: the workspace member, the `[[docker]]` entry, and the `[[helm]]` entry all carry
the same name, so the member's `[project].version` is the group's single source of truth. A
chart-only or image-only group would need a version source this model doesn't have yet.

[PITFALL: `Chart.yaml`'s formatting is load-bearing, and nothing in the repo's own quality gate
protects it. The generated bump config searches for an unquoted `version:` and a quoted
`appVersion:` as literal strings, so a YAML formatter (or an editor set to normalize quotes) that
rewrites either one turns the next group bump into a hard failure. `dprint.json` excludes
`**/templates/*.yaml` because Go templates aren't parseable YAML at all — `Chart.yaml` itself is
still formatted, and was checked to come back byte-identical. `tests/integration/`'s dogfood module
pins both shapes against the real file so a future formatter change fails a test rather than a
release.]

[PITFALL: `helm package` re-serializes `Chart.yaml` through its own YAML marshaller on the way into
the `.tgz` — comments are dropped and `appVersion` comes back unquoted. The archive's copy is
therefore not the file the bump searches; never assert the source formatting against a packaged
chart.]

Tag names follow from the group:

- `vX.Y.Z` when the group is the repo's sole implicit project.
- `<group>-vX.Y.Z` once multiple groups exist, matching commitizen's documented monorepo tag-format
  precedent (confirmed working via bump-my-version's own `tag_name` templating, not just
  commitizen's).

## One version, three spellings

A single logical version is **not one string** across the three artifact kinds this repo releases.
The parts are the source of truth — `version.py`'s `Version`: `major.minor.patch`, an optional `rc`
number, and for dev builds only a `dev` distance and `commit` — and each kind renders them its own
way:

| artifact     | spelling                                                                                       | written by                              |
| ------------ | ---------------------------------------------------------------------------------------------- | --------------------------------------- |
| python       | PEP 440 in `pyproject.toml`/`uv.lock`: `1.1.0`, `1.1.0rc2`, `1.0.1.dev3+g1a2b3c`               | `version.py`                            |
| helm chart   | SemVer 2 in `Chart.yaml`'s `version` **and** `appVersion`: `1.1.0-rc.2`, `1.0.1-dev.3.g1a2b3c` | `version.py`, as part of the group bump |
| docker image | the SemVer spelling as the tag: `1.1.0-rc.2`, `1.0.1-dev.3.g1a2b3c`                            | `docker.py`, from `Version.semver()`    |

Nothing translates one string into another. `pyproject.toml`'s PEP 440 form is what
`current_version` returns; `docker.py`/`helm.py` parse it back to parts and ask for `semver()`, and
`dist.py` uses it as-is. The three spellings are the lossless subset of PEP 440 ↔ SemVer (one
pre-release segment, one dev segment) — `post`, epochs, and alpha/beta are rejected by
`Version.parse` by name, because no file in a repo on these tasks should ever hold one.

Three constraints shaped the spellings, all verified 2026-08-25:

- A Docker tag is `[\w][\w.-]{0,127}` — no `+`, so SemVer build metadata cannot round-trip into an
  image tag. The commit hash of a dev build therefore rides _inside_ the pre-release identifiers
  (`-dev.3.g1a2b3c`), and the chart uses the same spelling so `appVersion` equals the image tag.
- PyPI rejects local versions (`+g1a2b3c`) outright, while a private index generally accepts them —
  exactly the split a dev build wants. `dist.publish` refuses a dev build without a named index.
- Ordering agrees where it matters: `dev.N < rc.N < final` in both schemes.

Pre-releases are opt-in for every consumer by each ecosystem's own rules — pip/uv skip them unless
asked, `helm install` skips them without `--devel`, and `docker.release` never tags an rc or dev
build `latest`.

[DECISION: **no moving `stable` tag here**, ruled out by the user 2026-09-10 — a fourth spelling for
a question nothing in this repo asks. A `stable` tag answers "what should I install", which is the
convention `power-user-linux-setup` uses; version tags answer "what am I pinned to", and that is the
only question this repo's consumers put. They pin `security-reusable.yml` at a SHA,
`ci.check-actions` reads GitHub Releases rather than tags, and `bootstrap-repo-tasks.sh` pins a
version tag once a consumer sweep has stamped it. The two mechanisms are complementary rather than
alternatives, so adopting one would not simplify the other.

That last clause changed on 2026-09-26, when pinning was decided — the script used to install from
the default branch unpinned, and this decision had said it would reopen if that ever changed. It did
not reopen: a stamp pins the exact version that repo's gate passed on, which is "what am I pinned
to" again, not "what should I install". The pin decision itself is in
[`consumer-sweep.md`](consumer-sweep.md).]

### The rc cycle

`release_start` bumps to `X.Y.0rc1`; `gitflow.release-candidate` bumps `rcN` → `rcN+1` and tags
`vX.Y.0rcN+1` on the release branch; `release_finish` drops the rc (`X.Y.0`) before the branch
merges. The branch is named after the final version throughout, and that is the tag `main` receives.
A hotfix goes straight to its final version by default (`--rc` opts into the cycle); a support patch
always does. See [`release-flow.md`](release-flow.md#the-release-candidate-cycle).

In bump-my-version terms the scheme is two extra parts, `pre_l` (`rc` | `final`, `final` optional so
it serializes to nothing) and `pre_n` (first value `1`), with `serialize` overridden per
`Chart.yaml` file entry to the SemVer form — the generated config carries all of it.

[PITFALL: with `pre_l` in the scheme, _every_ `major`/`minor`/`patch` bump lands on `rc1` —
`bump patch` from `1.1.0` gives `1.1.1rc1`, never `1.1.1` (confirmed against bump-my-version 1.5.1).
The straight-to-final path (`bump --no-rc`, what a hotfix uses) states the version outright with
`--new-version` instead of relying on the part arithmetic; two bumps (`patch` then `pre_l`) would
make two commits.]

### The development line: a committed `X.Y.Z.devN`

A branch that holds unreleased work should not carry a released number, and one that does is a
careless merge away from shipping the wrong one. So a version file may hold `X.Y.Z.dev0`, which says
"the next release is at least `X.Y.Z`" and is never a released number. It is a floor and not a
promise: the part of a release is still chosen when it starts.

- **Spelled** `1.4.0.dev0` in PEP 440 and `1.4.0-dev.0` in SemVer 2 (`Chart.yaml`, docker tags). A
  dev _build_ (`1.4.0.dev3+g1a2b3c`, written by `version.set-dev`, never committed) is a different
  thing and keeps its commit.
- **Ordered** by `Version.key()`: by base, and for one base `dev < rc < final`. It was checked pair
  by pair against `packaging`'s PEP 440 order, so the two schemes agree and a hand-written key
  cannot drift from the specification. `version.later(a, b)` is how a version conflict is settled:
  the later one wins, so a merge can never take a branch to an earlier number.
- **Stated outright, never bumped.** Part arithmetic on a dev version is wrong (`minor` from
  `1.4.0.dev0` gave `1.5.0rc1.dev0`, measured on bump-my-version 1.5.1), so every transition that
  touches one goes through `version.set_version`, which passes `--new-version`. The scheme's `dev_l`
  part has `final` as its first value precisely so that ordinary bumps from a final version reset it
  to nothing and the arithmetic above is unchanged; `test_version_integration.py` pins both.
- **`version.next_development("1.2.3")` is `1.3.0.dev0`**: the next minor, for after a release. With
  `[branches] next = "patch"` in `repo-tasks.toml` it is `1.2.4.dev0`.

[PITFALL: `dev_l` with `["dev", "final"]` and `optional_value = "final"` looks equivalent and is
not. Every major/minor/patch bump resets a part to its first value, so a `dev` first value appended
`.dev0` to every ordinary bump and broke the rc cycle. The first value has to be the omitted one.]

### What each branch may hold, and the rules that keep it so

`semver.check` is this table as code; `inv semver.verify` runs it for the branch you are on, reading
the tags and the version file, and fails naming each violation and its fix. Run it in CI on every
pull request.

| **Branch**           | **Holds**                                      | **Means**                                                     |
| -------------------- | ---------------------------------------------- | ------------------------------------------------------------- |
| **`develop`**        | `X.Y.0.dev0`, above every tag                  | the next release is at least `X.Y.0`; never a released number |
| **`release/X.Y.0`**  | `X.Y.0rcN`, then `X.Y.0`                       | a candidate of exactly the version the branch is named for    |
| **`main`**           | a final version, never below a tag it contains | what shipped                                                  |
| **`hotfix/X.Y.Z`**   | `X.Y.Z` (or `rcN` with `--rc`)                 | the latest tag on `main`, plus a patch                        |
| **`support/<line>`** | a final version, never below a tag it contains | shipped patches only, a line that never reconverges           |
| **`sync/vX.Y.Z`**    | a version above `X.Y.Z`                        | what the branch it goes into holds: a sync never lowers it    |
| **a topic branch**   | not a number a tag already names               | (not applied in a repository with no `develop`)               |

1. **A final version is tagged once and never reused.** The tag-exists guard stays.
2. **Order is numeric by base, and for one base `dev < rc < final`**, the same in PEP 440 and
   SemVer 2. `Version.key()` is that order, checked pair by pair against `packaging`, and
   `later(a, b)` is how every version conflict is settled.
3. **After a release, `develop` is `X.(Y+1).0.dev0`**, written in the sync pull request, never below
   the development base it already held. In a repository that goes on by patches it is
   `X.Y.(Z+1).dev0`, see below.
4. **A release is refused below `develop`'s development base**: a patch cannot be cut from a
   `develop` that promises a minor. Patches ship as hotfixes from the trunk.
5. **A release is refused below the impact recorded since the last tag**, read from `Impact:`
   trailers (`none`, `patch`, `minor`, `major`). A repository without them has no floor. Under `0.x`
   a recorded major needs a minor; from `1.0` it needs a major.
6. **A sync settles a version conflict by the later version**, mechanically, and stops at any other
   conflict, putting the checkout back and printing the recovery.
7. **`semver.verify` checks the table above**, and **`semver.set-next`** repairs `develop`.
8. **A dev build of a tree holding `X.Y.0.dev0` is `X.Y.0.devN+gHASH`**, so the artifact agrees with
   the file.

#### Tags that are not versions

A tag is a release when it is `v` and a final version, so `v2026.09.28` is one, above every `v0.x`.
A repository that tagged by date keeps those tags (somebody may have pinned one) and names them in
`repo-tasks.toml`'s `[tags] not-versions`.

[DECISION: a declared list, not a rule that guesses that a four-digit major is a date. A repository
that releases by date on purpose would lose its releases without a word.]

Three readers honor it: `tags.released_versions`, `git describe` in `release.py` and dunamai in
`version.set-dev`. A new reader of release tags takes `projects.not_version_tags` too.

A hidden release is a number used twice, so a pattern that matches a version below major 20 is
refused before any tag is read, and hiding a tagged version below major 1000 is refused when it is
read. Above that a number is taken for a year.

#### A repository that goes on by patches

`[branches] next = "patch"` is for a project that means to stay on one minor for many releases.
`develop` then moves from `0.0.2` to `0.0.3.dev0`, so `release-start --bump patch` is allowed and
`--bump minor` still ships 0.1.0 when asked. Three things follow:

- **A hotfix has the number `develop` holds**, since both are the patch after the last release. Its
  sync moves `develop` one further, and a start is refused while a release or a hotfix of the same
  number is open: the second to finish would find the tag published and take it for its own.
- **On 0.0.x there is no `Impact:` floor.** A recorded minor would refuse every release the setting
  exists to allow. From 0.1.0 on rule 5 holds again.
- **A value other than `minor` or `patch` is refused**, before a finalize publishes its tag.

[DECISION: a setting, not derived from the version. A repository at 0.0.x may well mean to go to
0.1.0 next, which is what happens without it. (2026-12-25)]

A **trunk-based** repository gets no committed development version: a trunk is always shippable, its
file names the last release, and `set-dev` stamps whatever is built after it.

[DECISION: **no release candidates for a trunk repository. 2026-12-27.** What would be staged is
tested by building and installing it locally, from a feature branch or any other branch.]

### Dev builds

`version.set-dev` (behind `dist.build --dev`, `docker.build --dev`, `helm.package --dev`) writes a
git-derived version into the working tree — `pyproject.toml`, `uv.lock`, every chart in the group —
and never commits: the next patch of the nearest final tag (or the next candidate of a nearest rc
tag), then the commit distance and short hash. It refuses a dirty tree, so the undo is always the
`git restore` it prints; a CI checkout is clean by construction.

[DECISION: a working-tree write, not dynamic versioning (`hatch-vcs`/`uv-dynamic-versioning`). The
build backend deriving the version at build time would take the field away from `version.py`'s
single-writer ownership, cannot write `Chart.yaml`, and would leave `uv.lock` embedding a value the
backend no longer owns. (2026-08-25)]

[DECISION: [dunamai](https://github.com/mtkennerly/dunamai) computes the git-derived parts (`base`,
`stage`, `revision`, `distance`, `commit`) rather than a hand-rolled `git describe` parser; the
serializers are ours. dunamai's own SemVer style spells the bumped stage `-pre.N`, not `-dev.N`, and
its metadata has no `g` prefix — and a static `--format` cannot express "stage present or absent"
(`{base}-{stage}.{revision}.dev.{distance}` renders `1.0.1-..dev.2` when there is none). So the
API's parts feed `Version`, never a dunamai format string. (2026-08-25)]

[PITFALL: a dev version has no bump-my-version spelling — its `parse` would reject the `.devN+g…`
tail — so `set_dev` applies the same search/replace pairs the generated config is built from
directly, in Python. The file entries are kept as data (`_FileEntry`) for exactly that reason: one
file set, rendered two ways, so a chart or lock entry can never drift between the two paths.]

## Single writer

`version.py` is the only module that writes a version field anywhere. `dist.py` reads whatever is
already in `pyproject.toml` and never writes it; `docker.py` reads it via
`current_version(c, group=image.group)` to resolve a tag, and `helm.py` does the same to name the
packaged `.tgz` it pushes. Two modules racing to touch the same value is the failure this avoids —
the same single-writer posture `deps.lock` has over `uv.lock`
([`task-module-conventions.md`](task-module-conventions.md#single-writer-rules)).

## Tool choice: bump-my-version

All three candidates were installed and driven against a throwaway repo simulating the docker+helm
group-bump case (a `pyproject.toml` version plus a paired `chart/Chart.yaml`'s `version`/
`appVersion`) — not compared from documentation.

**`bump-my-version` — chosen.** Config-driven, no conventional-commit requirement, no inference: the
caller states the bump. Closest fit to classic gitflow, where a release manager _decides_ the bump
at `release start` time rather than deriving it after the fact.

**`commitizen` — close second, a legitimate fallback.** It also satisfied every hard requirement
(explicit bump, multi-file group bump in one commit+tag, configurable tag template,
independent-group isolation). This was not a blowout. bump-my-version wins on two counts: it has no
commit-message-inference code path _at all_, so it is structurally impossible to regress into a
surprise inferred bump; and its 9-package dependency footprint doesn't drag in changelog/
conventional-commit machinery this repo has deliberately deferred. Worth revisiting if CHANGELOG
generation is ever added — its default substring-replace bumped both `Chart.yaml` keys with zero
per-file regex, genuinely simpler there.

**`python-semantic-release` — rejected, on hands-on evidence rather than the abstract "fights
gitflow" argument.** It does have real explicit-override flags (`--major`/`--minor`/`--patch`), so
the common "it only infers" criticism is imprecise. The actual blockers:

1. `semantic-release version --minor --no-push --no-vcs-release` fails outright with
   `error: No such remote 'origin'` on a repo with no configured remote — directly conflicts with
   this repo's local-only-by-default finish tasks.
2. `--minor` on a fresh repo with no prior release tag **silently no-ops** — prints
   `The next version is: 0.1.0!` (unchanged) and tags `v0.1.0` with no bump and no commit. Only a
   second run, after a prior tag existed, bumped correctly.

The override flags force the bump _type_ but don't bypass the release-history parsing engine, and
the very first release is a silent-no-op trap. Its open gitflow issues
([#789](https://github.com/python-semantic-release/python-semantic-release/issues/789),
[#1215](https://github.com/python-semantic-release/python-semantic-release/issues/1215)) point the
same way.

## The config is generated per bump, never static

`version.py` writes a **temporary `.bumpversion.toml` at call time** (`--config-file <tmp>`), built
from that call's resolved group members, and deletes it afterward. Two reasons, the first confirmed
by hitting it:

[PITFALL: bump-my-version's pure-CLI mode (`--no-configured-files` + positional file args + one
global `--search`/`--replace`) **cannot express different search/replace templates per file in one
call**. Confirmed by `Did not find 'version = "0.2.0"' in file: 'chart/Chart.yaml'` when a
TOML-style pattern was applied to the YAML file.]

A static hand-authored `.bumpversion.toml` doesn't work either: a group's file set — which projects
and charts belong to it — isn't fixed, only resolved at call time.

The tag name is set inside the generated config (`tag_name`), not via a CLI flag. `tag = true`
becomes conditional on the `tag` keyword argument, because `gitflow.py`'s `release_start`/
`hotfix_start` pass `tag=False` — the tag belongs on `main` at finish time, not on the branch at
bump time.

### Why `next_version` is hand-rolled

`next_version(current, part, rc=True)` is plain arithmetic with no subprocess, rather than shelling
out to `bump-my-version show --increment`. `gitflow.py` needs it to name a release/hotfix branch
_before_ the bump commit exists. The generated config does customize `parse`/`serialize` (the rc
scheme above), so the arithmetic is not safe by construction the way it was for bare `X.Y.Z` — it is
safe because `tests/integration/test_version_integration.py` drives every transition
(`major`/`minor`/`patch` → `rc1`, `rc` → `rc+1`, `final`) through
`bump-my-version show new_version --increment <part>` on the very config `version.py` generates and
asserts equality before each real bump. A scheme divergence fails a test, not a release. The actual
file-writing and committing stays 100% owned by bump-my-version.

[DECISION: keep the hand-rolled copy and pin it, rather than shell out from `gitflow.py`. The pin is
what makes it safe; a subprocess at branch-naming time would add one more `c.run` to mock in every
gitflow test for no correctness gain once the pin exists. (2026-08-25)]

## `uv.lock` moves with the bump

`uv.lock` embeds the project's own version, and
[astral-sh/uv#15643](https://github.com/astral-sh/uv/issues/15643) means `uv sync --locked` fails
when only that version changed. A bump that left the lock alone would commit a stale one, surfacing
later as a confusing `venv.sync` failure on a tree that looks clean — and `venv.py` passes
`--locked` everywhere precisely so staleness fails loudly, so the discipline that keeps the repo
safe is what turns this into a first-release-day trap.

[DECISION: the generated bump config carries a `uv.lock` file entry, so bump-my-version rewrites the
version there in the same commit it already owns. The obvious alternative — run `deps.lock` after
the bump — lands the lock in a _second_ commit, because bump-my-version makes the commit itself
(`commit = true`); taking commit construction away from it (`commit = false`, `version.py` doing the
`git add`/`git commit`) was rejected as undoing a deliberate part of the tool choice. Only the
workspace root's `uv.lock` is touched: a member has no lock of its own, its version sits in the root
one. A repo with no `uv.lock` gets no entry and no hook.]

[PITFALL: `uv.lock` spells the project's own version exactly like every dependency's — a bare
`version = "X"` inside a `[[package]]` block — so a bare search would also hit any dependency pinned
at the same number. The entry is anchored on the `name = "<project>"` line uv writes immediately
before `version`, which is unique per package. That is a multi-line search, so the generated TOML
spells it as a basic (double-quoted) string — a single-quoted TOML string is literal and would hand
bump-my-version a backslash and an `n`.]

The generated config also sets `pre_commit_hooks = ["uv lock --check"]`, so the rewrite is verified
by uv itself before anything is committed: if the anchored search ever misfires, the bump fails
instead of shipping a stale lock. Measured: a text-rewritten version passes both `uv lock --check`
and `uv sync --locked`, and `tests/integration/test_version_integration.py` pins that against a real
`uv lock` for a single project and for a workspace member. This is not a second writer of
`uv.lock`'s resolution — `deps.lock` still owns every dependency in the file — see
[`task-module-conventions.md`](task-module-conventions.md#single-writer-rules).
