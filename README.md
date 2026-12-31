# repo-tasks

Shared, reproducible [invoke](https://www.pyinvoke.org/) tasks for personal Python repos — one
module per facility: `quality` (`lint`/`format`/`type_check`/`verify_types`/`shell_check`/
`shell_format`/`workflow_check`/`dockerfile_check`/`js_check`/`js_apply`, and the composite
`fix`/`check`/`precommit` graph), `test` (one target per tier —
`unit`/`integration`/`smoke`/`regression`/`all`, with only the unit tier in the default gate, plus
`untested-modules` and the standalone `coverage` report — plus `workflows`, which runs the repo's
GitHub Actions locally through [act](https://github.com/nektos/act)), `venv`
(`sync`/`create`/`recreate`/`delete`/`pin`/`check`/`install_wheel` — lock-respecting venv lifecycle,
CI/docker-aware, with `pin`/`check`/`recreate` keeping the interpreter matched to
`requires-python`), `deps` (`lock`/`check`/`list`/`tree`/`export`/`audit` — the only tasks that ever
write `uv.lock`, plus an advisory check over the locked set), `dist`
(`clean`/`build`/`publish`/`list_versions` — build a wheel, publish it, and query a package index
for a project's released versions), `version` (`bump`/`set_dev` — one logical version written into
every file the group's projects declare it in, plus a dev-build stamp for the working tree),
`gitflow` (`feature_*`/`release_*`/`hotfix_*`/`support_*` — nvie's branching model, PR mode by
default, with a `*_finalize` step that tags the trunk once GitHub has merged the PR), `trunkflow`
(`cut` — the trunk-based sibling: bump and tag locally, push nothing), `release`
(`push_tag`/`create` — send a local tag and its branch, then publish it as a GitHub Release;
model-agnostic, so either flow feeds it), `docker` (`check`/`build`/`push`/`release`/`login` — image
name/Dockerfile resolved from `repo-tasks.toml` or a zero-config root `Dockerfile`, tagged from the
version-grouping model; `login` names the registry for you and lets docker prompt and store the
credential itself), `helm` (`lint`/`package`/`push`/`login` — charts resolved from
`repo-tasks.toml`'s `[[helm]]` entries, versioned by that same grouping model), `direnv` (`allow` —
idempotent shell auto-activation), `agents` (`install_skills` — installing the repo's own skills
from `skills/` for every agent), `dev_env` (`setup` — the one-time post-clone bootstrap composing
all of the above), `docs` (`clean`/`build`/`serve`, wrapping [zensical](https://zensical.org/), plus
`link_check`, the dependency-free relative-link check that runs in the gate), `ci`
(`status`/`check-actions` — GitHub Actions read through `gh`: the previous push's conclusion, the
warning annotations a green run hides, and which pinned actions are behind their latest release),
`imports` (`report` — the repo's import graph, measured; its rules are the `quality.imports-check`
gate step, run by import-linter), `javascript` (`install` — `npm ci` in each root a repo declares
under `[javascript] roots`; `test` (`node --test` over the declared `test-dirs`, a gate step) and
`coverage`; `lock-check` (a gate step: `package.json` and `package-lock.json` agree, offline);
`audit` (`npm audit` and registry signatures, outside the gate); its `js_check`/`js_apply` gate
steps live in `quality`, and all of them no-op with none declared; `configs.pull` adds
`biome-base.json` only to a repo that declares a root; a root listed under `versioned` has its
`package.json` and lock moved by `version.bump`), `configs`
(`pull`/`diff`/`migrate`/`ensure_deps`/`promote` — materializes this package's canonical configs and
reports what a consumer is behind on. ruff, dprint, Biome and pyrefly are written as bases into
`.repo-tasks/` (`ruff-base.toml`, `dprint-base.json`, `biome-base.json`, `pyrefly-base.toml`) and
the repo's own `ruff.toml`/`dprint.json`/`biome.json`/`pyrefly.toml` extends them and is never
overwritten; `pytest.ini`/`zizmor.yml`/`.editorconfig`, which cannot extend anything, are copied to
the root. `migrate` moves a repo from the old copied shape, explicitly. `configs` also declares the
quality tooling those configs need; `promote` runs the other direction and is for this repo only),
and `repo_tasks` (nested as `repo-tasks.*` on the CLI — `update`/`status`/`version`/`stamp`,
managing this package's own daily-driver global install, decoupled from any consumer's dependency
groups) — extracted from
[power-user-linux-setup](https://github.com/TheodoreAD/power-user-linux-setup)'s own `tasks/`
directory so a fix or improvement lands once and reaches every consumer deliberately (a pinned
dependency bump), instead of being hand-copied and silently drifting per repo. `inv doctor` (bare
too) checks the checkout is set up for all of this and prints the fix beside each problem; it is the
command to run first when a task misbehaves. `inv configure` (bare, unnested) is the one command
anything outside this package should ever need to name directly — `venv`/`direnv`/`agents`/`configs`
are free to be reshuffled later without anything downstream (a
[`scaffoldapy`](https://github.com/TheodoreAD/scaffoldapy) `_tasks` hook, a human) noticing.

## Scope

This is the "anything a repo in this family does _repeatedly_, identically, forever" piece — quality
tooling, venv/dependency lifecycle, canonical tool config, the dev-loop bootstrap. What's generated
once and then hand-maintained per repo (project structure, `AGENTS.md`, `pyproject.toml`) is
[`scaffoldapy`](https://github.com/TheodoreAD/scaffoldapy)'s job instead, not this package's. See
[`contributing/repo-family-architecture.md`](https://github.com/TheodoreAD/power-user-linux-setup/blob/master/contributing/repo-family-architecture.md)
in `power-user-linux-setup` for the full three-repo split and the decision rule behind it. The
reasoning behind this repo's own design — decisions, rejected alternatives, pitfalls — is indexed in
[`CONTRIBUTING.md`](CONTRIBUTING.md).

## Design

No per-repo allowances: every consumer uses the identical `fix`/`check`/`precommit` composite,
unmodified. `precommit` (`fix` then `check`) is the one command an agent always runs — no need to
know or invoke the individual tools. Every task, leaf and composite alike, carries a succinct
one-line docstring — what `inv -l` shows as help text. Every command echoes (`echo=True`) what it
ran, except a step that would involve a secret (none here do). Output is invoke's own by default;
setting `REPO_TASKS_RUN_REPORT` collapses each echoed command to one line
(`pyrefly check | ok | 2.5s | 0 errors, 0 warnings, 0 notes`), folds its output on success, replays
it whole on failure, and ends a gate with a verdict — for agent sessions, which read a summary
better than a scrollback. With it off, a command that fails still ends the run with one line,
`FAIL | <command> | exit=N (output above)`, and the same exit code; everything else is invoke's own.
A consumer whose `tasks.py` builds its own root `Collection` rather than importing `ns` calls
`runner.configure(namespace)` to get that, since the variable alone reaches only this package's own
collection. `shell_check`/`shell_format_*` no-op cleanly on a repo with zero `*.sh` files,
`workflow_check` (actionlint + zizmor) on one with no `.github/workflows`, and `dockerfile_check`
(hadolint) on one with no Dockerfiles, and `js_check`/`js_apply` (Biome, `tsc`), `javascript.test`
and `javascript.lock-check` on one that declares no JavaScript root or test directory, so they're
safe to run unconditionally — no per-repo opt-out needed.

Each tool gets its own dedicated config file (`ruff.toml`, `pyrefly.toml`, `pytest.ini`) — not
consolidated into `pyproject.toml`, and not into a section of `repo-tasks.toml` either. Where a tool
can extend another file (ruff, dprint, Biome, pyrefly) the shipped profile is a base in
`.repo-tasks/` and a repo's own overrides live in that tool's own file in the repo, extending it;
`inv doctor` asks each tool whether it really loaded the base. Where it cannot, the file is a root
copy. See [`contributing/config-layering.md`](contributing/config-layering.md).

## Installing

**Recommended: the global daily-driver tool.** One install serves every repo in the family,
decoupled from any single repo's own dependency groups — the point of the runtime/dev-venv split
(see `power-user-linux-setup`'s
[`contributing/repo-family-architecture.md`](https://github.com/TheodoreAD/power-user-linux-setup/blob/master/contributing/repo-family-architecture.md),
"The runtime/dev-venv split"):

```shell
uv tool install --with-executables-from invoke 'repo-tasks @ git+https://github.com/TheodoreAD/repo-tasks@main'
```

`@main` is the latest release. Name it: the default branch is `develop`, the work after it.

`--with-executables-from invoke` is required, not optional — confirmed hands-on that
`uv tool
install` does not expose a dependency's own console scripts by default (the same limitation
pipx historically had, `--include-deps` was the required opt-in there). Without this flag you'd get
`repo-tasks` installed but no `inv`/`invoke` binary on `PATH` at all. This one install puts
`inv`/`invoke` on `PATH` globally; every consumer repo's own `tasks.py`
(`from repo_tasks import
ns`) then resolves `repo_tasks` from this same install — no per-repo
dependency needed at all. `inv repo-tasks.update` moves this install forward later (to the latest
tagged release); `inv repo-tasks.status`/`.version` inspect what's currently active.

**Alternative: a pinned per-repo dev dependency**, for a repo that wants its own locked version
independent of the shared global install:

```shell
uv add --dev git+https://github.com/TheodoreAD/repo-tasks@main
```

Git-as-artifact-store, no PyPI either way. Under this pinned path, `uv.lock` freezes an exact commit
— a later fix reaches that consumer only via a deliberate `uv lock --upgrade-package
repo-tasks` (or
a pinned `@<tag>` bump) plus a committed lockfile change, not automatically.

### Trying a branch before it is released

Any branch (a feature branch, `develop`, a hotfix) installs as the global tool, from a checkout you
have or from GitHub once the branch is pushed:

```shell
uv tool install --force --with-executables-from invoke <path of a checkout>
uv tool install --force --with-executables-from invoke 'repo-tasks @ git+https://github.com/TheodoreAD/repo-tasks@<branch>'
```

The install replaces the one every repository on the machine uses, so go back when you have
finished: `inv repo-tasks.update` installs the latest release again. A path is copied as it stands
at that moment, so run the command again after a change. `inv repo-tasks.status` says which version
is active.

In another project, a branch build needs no release either: `inv dist.build --dev` (and
`docker.build --dev`, `helm.package --dev`) stamps a version derived from git on any branch without
committing, and `inv venv.install-wheel` puts a built wheel into the project's `.venv`.

## Using

```python
# consumer repo's tasks.py, at the repo root
from repo_tasks import ns
```

That's the entire file — no local override, no `add_collection` boilerplate. `ns` is a ready-made
root `Collection` with every task module this package ships already nested under its own name, so
`inv quality.precommit` is the one command, identical across every consumer repo, and stays that way
automatically as new modules (`helm`, ...) land here — nothing to change on the consumer side when
they do. Every leaf task (`lint_check`, `type_check`, `test`, ...) is also individually invocable
(`inv quality.lint-check`, `inv test.unit`, etc.). A bare `inv` prints the five commands to run
every day and the areas the rest are grouped into, each in a whole sentence from its docstring;
`inv help --all` lists every task and `inv help -t quality.check` describes one. That is
`tasklist.show`, in `ns` and the root's default task, so a consumer that hand-builds its own root
`Collection` lists it beside `configure` and `doctor` to get the same:
`Collection(configure.configure, doctor.doctor, tasklist.show)`. Which command for which job is in
[`contributing/which-command.md`](contributing/which-command.md).

Each module is also importable on its own (`from repo_tasks import quality`) for a consumer that
wants to hand-pick a subset rather than take the full `ns` — see `src/repo_tasks/__init__.py` for
the exact wiring `ns` does, to replicate a narrower version of it.

Every consumer repo with Python needs its own `pyrefly.toml`, which `configs.pull` writes where it
is absent: `check` fails on Python with no type-check config.

`inv dev-env.setup` is the one command to run once after cloning: `venv.create` (syncs `.venv` from
`uv.lock`) + `direnv.allow` + `agents.install-skills` (installing the skills authored in
`skills/<name>/` into `.agents/skills/` for every agent, with a per-skill link in `.claude/skills/`
for Claude Code, through the `skills` CLI; no-ops without `skills/`) — `dev_env.py` itself owns no
logic, it's pure orchestration of those modules. It writes no Claude Code hook into the repo:
`agents.wire-claude-hook` did, until 2026-11-25, with the developer's home path in a committed file.
An agent's per-directory venv is a machine-level concern, which
[power-user-linux-setup](https://github.com/TheodoreAD/power-user-linux-setup) handles with one
user-level hook for every repo.

A repo's own skills follow one layout everywhere: authored in `skills/<name>/` and committed,
installed per clone, and the install targets ignored — `.agents/skills/`, `.claude/skills/` and
`skills-lock.json` go in `.gitignore`. That keeps an installed copy apart from its source, and lets
a developer try another skill in the project with a plain `skills add` without touching anything git
tracks. Re-run `inv agents.install-skills` after editing a skill: the installed copies do not follow
the source. `inv docs.build`/`docs.serve` assume `zensical` is installed — add it as a project
`docs` dependency group, it isn't a dependency of this package.

**A site can be made of folders that live elsewhere in the repo**, such as a skill's references, so
that the documentation has one copy. Name each folder with its place on the site in
`repo-tasks.toml`, and give the site's config `docs_dir = "build/docs"`:

```toml
[docs.pages]
"website" = "."
"skills/my-tool/references" = "guide"
```

`docs.build` puts them together there and rewrites the links between them, so a page links to
another by its path in the repo and works on github.com too. Ignore `build/` and `site/` in git.

### CI in one place

The workflows live here, and a repository says in its `repo-tasks.toml` what it wants from them:

```toml
[ci] # all of it optional
python = ["3.11", "3.14"] # unit tests on these too, on Linux
windows = true # and on Windows
integration = false # leave the integration tier out; it runs by default, where there is one
history = true # fetch every commit and tag, for a task that reads versions
before = ["inv javascript.install"] # commands before the gate
after = ["inv semver.verify"] # and after it; $BRANCH is the branch being tested
```

Its own workflow file is then its triggers and one line:

```yaml
name: CI
on:
  push:
    branches: [main]
  pull_request:
permissions:
  contents: read
jobs:
  check:
    uses: TheodoreAD/repo-tasks/.github/workflows/check-reusable.yml@ci-v1
```

`security-reusable.yml` audits the dependencies, and `site-reusable.yml` builds `inv docs.build` and
puts it on GitHub Pages. The setup follows the script a repository carries for it, or `uv sync`. An
unknown key fails and is named. The reasons are in
[`contributing/shared-ci.md`](contributing/shared-ci.md).

### What a task needs beyond a checkout

Everything in `inv quality.precommit` runs offline, with no daemon and no authenticated CLI — that
is what makes the gate the same command in every consumer. The tasks below are the ones that need
something more, each declaring it at its own definition with `@requires(...)`. A composite declares
nothing and inherits its chain's needs, so `inv configure` appears here on the strength of the two
steps inside it rather than anything written on it.

The table is generated from the declarations by `inv docs.generate`, which runs first in
`quality.fix`; `inv docs.generate-check` fails the gate if it drifts. Do not edit it by hand.

**A consumer repo declares its own generators** in `repo-tasks.toml`, and `docs.generate` runs them
after its own blocks — first in the chain, so the formatters format what was just written instead of
the generator having to match the formatter's output:

```toml
[docs]
generators = ["inv devcontainer.render-docs", "inv screenshot.render-docs"]
```

Commands rather than task names, because a task composed in this package cannot see a consumer's
invoke namespace, so calling one means running `inv` as a subprocess either way. Each must be
deterministic and offline, like every step of the gate. There is no check-half counterpart: a
generator writes, so running it from the read-only half is a category error — assert the rendered
block matches the file in a unit test instead, which `quality.check` already runs and which fails
with a message naming the task.

<!-- BEGIN GENERATED: task-requirements — run `inv docs.generate` -->

| task                                    | needs           |
| --------------------------------------- | --------------- |
| `inv ci.check-actions`                  | gh, network     |
| `inv ci.promote`                        | gh, network     |
| `inv ci.status`                         | gh, network     |
| `inv configure`                         | network         |
| `inv deps.audit`                        | network         |
| `inv deps.check-currency`               | network         |
| `inv deps.lock`                         | network         |
| `inv dev-env.setup`                     | network         |
| `inv dist.check-isolated`               | network         |
| `inv dist.list-versions`                | network         |
| `inv dist.publish`                      | network         |
| `inv docker.build`                      | docker          |
| `inv docker.check`                      | docker          |
| `inv docker.login`                      | docker, network |
| `inv docker.push`                       | docker          |
| `inv docker.release`                    | docker          |
| `inv gitflow.feature-finish`            | gh, network     |
| `inv gitflow.hotfix-finalize`           | gh, network     |
| `inv gitflow.hotfix-finish`             | gh, network     |
| `inv gitflow.hotfix-start`              | network         |
| `inv gitflow.release-candidate`         | gh, network     |
| `inv gitflow.release-finalize`          | gh, network     |
| `inv gitflow.release-finish`            | gh, network     |
| `inv gitflow.release-push`              | gh, network     |
| `inv gitflow.release-start`             | network         |
| `inv gitflow.support-hotfix-finalize`   | gh, network     |
| `inv gitflow.support-hotfix-finish`     | gh, network     |
| `inv gitflow.support-hotfix-start`      | network         |
| `inv helm.login`                        | network         |
| `inv helm.push`                         | network         |
| `inv javascript.audit`                  | network         |
| `inv javascript.install`                | network         |
| `inv protect.apply`                     | gh, network     |
| `inv protect.status`                    | gh, network     |
| `inv release.create`                    | gh, network     |
| `inv release.push-tag`                  | network         |
| `inv repo-tasks.stamp`                  | network         |
| `inv repo-tasks.status`                 | network         |
| `inv repo-tasks.update`                 | network         |
| `inv test.all`                          | docker          |
| `inv test.integration`                  | docker          |
| `inv test.regression`                   | docker          |
| `inv test.smoke`                        | docker          |
| `inv test.workflows`                    | docker          |
| `inv trunkflow.cut`                     | network         |
| `inv trunkflow.finalize`                | gh, network     |
| `inv trunkflow.support-hotfix-finalize` | gh, network     |
| `inv trunkflow.support-hotfix-finish`   | gh, network     |
| `inv trunkflow.support-hotfix-start`    | network         |
| `inv venv.create`                       | network         |
| `inv venv.install-wheel`                | network         |
| `inv venv.recreate`                     | network         |
| `inv venv.sync`                         | network         |

<!-- END GENERATED: task-requirements -->

### imports: what the import graph is doing

```shell
inv imports.report                          # fan-in, cycles, what the tests reach, the largest modules
inv imports.report --write docs/imports.md  # rewrite the marked block of a doc, so growth shows in git
inv quality.imports-check                   # the repo's import-linter contracts; part of quality.check
```

The report needs nothing declared. The check does nothing until the repo writes
[import-linter](https://import-linter.readthedocs.io/) contracts and adds `import-linter` to its dev
group. See [`contributing/imports.md`](contributing/imports.md).

### venv/deps: lock-respecting, CI/docker-aware

`venv.sync` (and `venv.create`, its no-args first-time wrapper) always run `uv sync --locked` — this
fails loudly on a missing or stale `uv.lock` instead of uv's own default of silently rewriting it.
`inv deps.lock` is the _only_ task in this package that ever runs `uv lock`; every other
`deps.*`/`venv.*` task is read-only with respect to the lockfile. The one other write to it is
`version.bump` moving the project's own embedded version (uv's `--locked` rejects a lock whose copy
disagrees with `pyproject.toml`), in the same commit as the bump, verified by `uv lock --check`
before that commit lands — see
[`contributing/versioning.md`](contributing/versioning.md#uvlock-moves-with-the-bump).

One `uv lock` failure a plain re-run never fixes: a workspace member whose directory _moved_.
`uv.lock` still records the old editable path, and both `deps.lock` and `deps.check` fail with
`Distribution not found at: <old path>` until `inv deps.lock --package <member>` re-resolves it —
`deps.lock` recognises that message and prints exactly that command. Renaming a member in place or
removing it needs nothing special.

Two independent flags cover CI/docker, instead of one opaque `ci=` boolean — a CI test job usually
still wants dev deps, while a runtime image wants neither:

```shell
inv venv.sync --no-editable            # CI test job: real (non-editable) install, keep dev deps
inv venv.sync --no-editable --no-dev   # runtime image: neither dev deps nor an editable install
inv venv.sync --no-install-project     # deps-only venv, for a Docker/CI layer cache keyed on
                                        # just pyproject.toml + uv.lock, before any repo code lands
inv venv.sync --no-dev --extra store --extra api   # runtime image needing two of a project's extras
```

`--extra` and `--group` are repeatable and select optional dependencies and dependency groups by
name. There is no `--all-extras`: an image carrying every extra is the fat default the selector
exists to avoid.

Neither `venv.sync` nor `venv.create` says which Python to build against, so uv takes the newest
interpreter satisfying `requires-python` — a repo declaring `>=3.11` develops on 3.14, while
`configs.pull` seeds `pyrefly.toml`'s `python-version` from that same line, which has pyrefly
checking 3.11. `inv
venv.check` reports that split (read-only, nonzero on a mismatch) and
`inv venv.recreate` closes it, rebuilding `.venv` on the declared floor:

```shell
inv venv.check                  # .venv is on Python 3.14, but this project declares 3.11
inv venv.recreate               # rebuild on the declared floor
inv venv.recreate --python 3.13 # ...or on a version you name
```

`recreate` is one `uv sync --python <version>`, not a delete followed by a create: uv resolves the
interpreter before swapping the venv, so a version it cannot obtain leaves the existing one intact
rather than stranding the repo with no `.venv` and no `inv` inside it. Nothing runs it for you.
`venv.create` still lets uv choose, because that is what CI's unit matrix steers through
`setup-uv`'s `python-version` — a floor hardcoded there would collapse four interpreters into four
runs of the same one — and `venv.check` is deliberately not part of `quality.check` for the same
reason: the gate job's own venv is whatever uv picked.

A wheel-based prod image builds on top of that deps-only layer: `inv dist.build` to produce
`dist/*.whl`, then `inv venv.install-wheel` (`uv pip install --no-deps`) to add just the project
package to the same `.venv` — no re-resolution, so the shipped container runs exactly the wheel that
could also go straight to `inv dist.publish`. `tests/fixtures/sample-service/Dockerfile` is that
recipe written out in full, against a real service.

### dist: build, publish, and query a package index

`inv dist.build` builds a wheel (`--sdist` for the sdist+wheel pair PyPI conventionally expects)
into a freshly-cleaned `dist/` — a stale wheel from a previous version can never survive into a
fresh build. `inv dist.publish` always builds fresh first (`pre=[build]`) and runs `uv publish`
(`--index`/`--dry-run` passed through). `inv dist.list-versions` lists a project's published
versions by querying a package index directly — PEP 691 JSON Simple API, falling back to the PEP 503
HTML file listing if the index doesn't serve the JSON media type — since `uv` itself has no
list-remote-versions subcommand. `dist.py` never touches `.venv` or installs anything editable; it's
orthogonal to `venv.py`/`deps.py` by construction. All three take `--project` to name a workspace
member; omitted, they act on the repo's own root project.

### docker: build, push, and release an image

`inv docker.build` builds a docker image (`docker build`, or
`docker buildx build --platform
... --push` when `--platforms` is given — buildx can't `--load` a
multi-platform result locally, so that path pushes as part of `build` itself). `inv docker.push`
pushes the single-arch path. `inv docker.release` builds and pushes an image tagged with its version
group's current version, plus `latest`. Image name/Dockerfile/path always come from
`projects.discover_docker_images(c)` — `repo-tasks.toml`'s `[[docker]]` entries if present, or a
zero-config default: a `Dockerfile` at the repo root becomes one implicit image, named after the
repo's python project (so its version group resolves for free) or the repo directory if there isn't
one. `--project` selects among multiple discovered images; omit it for the common single-image case.

### helm: lint, package, and push a chart

`inv helm.lint` runs `helm lint` against a chart; `inv helm.package` packages it into `dist/helm/`;
`inv helm.push` pushes the packaged `.tgz` to an OCI registry (`helm push`). Chart path, registry,
and version group always come from `projects.discover_helm_charts(c)` — `repo-tasks.toml`'s
`[[helm]]` entries, with no zero-config fallback (unlike docker, a chart has no single canonical
root location, and a pushable chart needs a registry only explicit config can supply); every task
no-ops cleanly in a repo with no entries. The chart's `version`/`appVersion` are written by
`version.py` as part of its group's bump — a chart sharing a `group` with the docker image it wraps
releases in lockstep with it (see [`contributing/versioning.md`](contributing/versioning.md)) — and
the `.tgz` a push targets is named from that group version, so a chart that was never packaged (or
drifted from its group's version) fails loudly instead of pushing the wrong thing. `--project`
selects among multiple discovered charts; omit it for the common single-chart case. `--plain-http`
is there for a registry serving no TLS (a local dev registry): helm has no equivalent of docker's
automatic loopback insecure-registry exemption, so it must be asked for explicitly.

### monorepos: workspace members, version groups, and the sample service

A repo with several projects declares them the way `uv` already does — `[tool.uv.workspace]`'s
`members`/`exclude` globs in the root `pyproject.toml`, no parallel manifest.
`projects.discover_python_projects(c)` resolves the root project first, then each member, and that
ordering is what "the repo's own project" means to every task's no-flag invocation. A single-project
repo needs no workspace table at all and behaves exactly as before.

**If this repo's trunk isn't `main`, say so once** in `repo-tasks.toml` and every branching task
follows:

```toml
[branches]
trunk = "master" # default: main — gitflow, trunkflow, ci.status and release.push-tag all read it
develop = "develop" # default: develop — gitflow only; trunkflow has no such branch
next = "minor" # default: minor — what develop moves on by after a release; "patch" to stay on X.Y.*
```

All three are optional and the defaults are this family's convention, so a repo following it writes
nothing. Without the setting a repo on `master` could not use `inv gitflow.*` at all — its trunk was
~20 string literals with no flag to override — and had to pass `--branch master` on every
`ci.status`, `trunkflow.cut` and `release.push-tag` call.

**If this repo tagged by date before it took semantic versions**, name the old tags, so that
`v2026.09.28` is not read as a release far above `v0.2.0`:

```toml
[tags]
not-versions = ["v20[0-9][0-9].*"] # shell patterns, matched on the whole tag name
```

The tags stay where they are; `semver.*`, `gitflow.*`, `release.push-tag`, `release.create` and
`version.set-dev` pass over them. A pattern that would hide a real version (`v*`, `v0.*`) is
refused. Until the first semantic version is tagged there is no release to derive from, so
`semver.set-next` needs `--version`.

The gitflow tasks use two agent skills when they are installed and need neither: `pr-scribe` writes
the description of the pull request that carries a release back into `develop`, and `release-herald`
drafts the release notes. They are looked for in `.agents/skills/` and `.claude/skills/`, in the
repository and then in the home directory; `REPO_TASKS_PR_SCRIBE` and `REPO_TASKS_RELEASE_HERALD`
name a script to use instead. Without them a task prints one line saying what it left out.

Docker images and Helm charts aren't modelled by `uv`, so they live in `repo-tasks.toml` instead
(`[[docker]]`/`[[helm]]`). An entry's `group` is what ties artifacts into one release unit: a
service's image, the chart that deploys it, and the python project they're built from share one
`group`, so `inv version.bump --group <name>` moves all three in one commit and one tag. See
[`contributing/versioning.md`](contributing/versioning.md) for what may share a group and why.

One version, spelled per artifact: `pyproject.toml` holds PEP 440 (`1.1.0rc2`), `Chart.yaml` and the
docker tag hold SemVer (`1.1.0-rc.2`), and nothing converts one string into another — the parts are
the source of truth. `inv version.bump --part major|minor|patch` lands on `rc1` (`--no-rc` goes
straight to the final), `--part rc` cuts the next candidate, `--part final` drops it; the gitflow
tasks drive that cycle on the release branch (`inv gitflow.release-candidate` tags and pushes a
candidate for staging, and `--open-pr` opens the release's pull request as a draft with the first
one; `inv gitflow.release-push` publishes a fix between candidates). A dev build —
`inv dist.build --dev`, `inv docker.build --dev`, `inv helm.package --dev` — rewrites the working
tree's version from git (`1.0.1.dev3+g1a2b3c` / `1.0.1-dev.3.g1a2b3c`) without committing, refuses a
dirty tree, and never receives `latest` or a PyPI upload.

`tests/fixtures/sample-service/` is this repo's own worked example of all of it — a stdlib-only HTTP
service that is simultaneously a workspace member, the `[[docker]]` image built by a multi-stage
Dockerfile following the venv/deps recipe above, and the `[[helm]]` chart that deploys it, all under
`group = "sample-service"`. It exists to be exercised, not imitated wholesale: the integration tier
builds, pushes, and reads it back on every run of `inv test.integration`.

### repo-tasks: managing the global daily-driver install

`inv repo-tasks.version` prints the currently-active `repo-tasks` version (whatever `inv` process is
running — normally the global daily-driver install from the "Installing" section above).
`inv repo-tasks.update` moves that global install forward to the latest tagged release (falls back
to `main` with a printed warning if nothing's been tagged yet — true of this repo itself
pre-first-release). There's deliberately no version pinning for this day-to-day path: updates are
manual either way, and reproducibility is handled separately, below.

`inv configure` stamps a `bootstrap-repo-tasks.sh` at the repo root, pinning whichever `repo-tasks`
version was active when `configure` last ran. **This script is for CI and reproducibility
archaeology only — never run it as a human on your own machine.** Running it would silently
reinstall the _global_ tool to whatever version _this_ repo happens to be pinned to, yanking it out
from under any other repo you're working on. A human always runs `inv repo-tasks.update` instead; CI
runs the committed, version-pinned script (before `inv` exists), then bare `inv <task>` after.
`inv repo-tasks.status` is the quick drift check. It prints **two** versions, because there are two:
the _active_ one (whatever `inv` process is running, which in a repo carrying its own `repo-tasks`
is that copy rather than the global tool) and the _global_ `uv tool` install, read from uv. It then
compares the active one against what this repo's stamped script expects. Both numbers are named
because printing one under the other's name is exactly how a successful upgrade once read as a
failed one.

## Developing

```shell
./bootstrap.sh          # uv sync + inv venv.create -- the one place a raw uv call is needed
inv dev-env.setup       # direnv + the repo's skills, on top of the venv bootstrap.sh just built
inv quality.precommit
```

`./bootstrap.sh` is also exactly what CI runs (`.github/workflows/ci.yml`) before its own bare
`inv quality.check` — same commands as local dev, no separate CI-only recipe. This repo dogfoods its
own tasks against itself (`tasks.py` is `from repo_tasks import ns` — the same one-liner a consumer
uses).

Tests live in their own `test` namespace, one target per tier: `inv test.unit` (the only one in
`check`/`precommit` — no Docker, no network), `inv test.integration`, `inv test.smoke` and
`inv test.regression` (the `smoke` marker and its inverse), and `inv test.all`. A plain `pytest`
runs the unit tier alone, because `pytest.ini`'s `testpaths` names `tests/unit` and nothing else; in
a simpler repo with a flat `tests/`, pytest's own testpaths warning falls back to searching from the
working directory, so `test.unit` works there unchanged.

`inv test.related` runs only the unit tests a change can affect: the branch against its merge base
plus the working tree and untracked files (or `--staged` for the index, `--base <ref>` for another
base; the base is detected, not assumed to be `main`), mapped to tests by the test file that
changed, the import closure at any depth, and the `test_<module>.py` name. `--explain` prints each
changed file, the tests it selects and why, then what nothing maps to; `--dry-run` prints the pytest
command and runs nothing. A change it cannot attribute — `pyproject.toml`, `uv.lock`, `pytest.ini`,
a `conftest.py`, a deleted module, a file that does not parse, a non-Python file no test mentions —
runs the whole tier, and the line it prints names the file that caused that. `inv quality.related`
is `quality.check` with `test.unit` swapped for that run, for the inner loop; `quality.check` and
`quality.precommit` are unchanged and stay the full gate. The reasoning is in
[`contributing/related-tests.md`](contributing/related-tests.md).

`inv test.related --verify` then runs the rest of the unit tier and names any test outside the
selection that fails, with the changed file that should have selected it. `[test] heavy` in
`repo-tasks.toml` lists expensive test files that a change only reaches by import (`--all-heavy`
runs them; none by default).

**One worker limit for the whole machine**, for several sessions on one box. It is off until the
environment variable `REPO_TASKS_LEDGER=1` is set for the user, which is the one place that turns it
on for every repo. Then `test.unit`, `test.related`, `quality.check`, `precommit` and `related`, and
a `pytest` started by hand, share the machine's workers through `~/.local/state/repo-tasks/ledger`,
and off Windows run at lower priority. A number in that folder's `capacity` file sets how many
workers there are.

**The processor's temperature can move that number**, on a machine that says where to read it, in
`~/.config/repo-tasks/ledger.toml` (under `$XDG_CONFIG_HOME` where set). Without the file, or while
the sensor cannot be read, the number stays fixed.

```toml
[warmth]
url = "http://127.0.0.1:8085/data.json" # LibreHardwareMonitor's web server; without url, a hwmon file
temperature = "/intelcpu/0/temperature/16" # the sensor's SensorId in that JSON, or the file's path
line-c = 70 # default
max-workers = 8 # default
```

It goes up by one after a minute under `line-c` - 5, down by one at `line-c` - 2 (never under half
the fixed number), and at `line-c` nothing new is granted. `inv doctor` shows the reading.

**A run never starts without a slot**: it waits as long as it takes, and says what it waits for.
`[ledger] on-timeout` in `repo-tasks.toml`, or `REPO_TASKS_LEDGER_ON_TIMEOUT`, asks for something
else: `"run"` goes ahead after 1800 s, `"fail"` stops there with exit code 3.

A repo's own heavy task joins with `repo_tasks.ledger.slot`:

```python
from repo_tasks.ledger import slot


@task
@slot("maps.lint", want=1)
def lint_maps(c): ...
```

**One command under a lease of memory.** `lease run` starts a command only when the memory it asks
for is free, holds it to that with a limit of the operating system (a job object on Windows, a
systemd user scope on Linux, no administrator rights), and records what happened:

```shell
lease run --memory 3000 --workers 1-4 --minutes 20 -- inv test.unit
```

- `--memory` is the most the command and everything it starts may hold, in MB. `--minutes` is the
  longest it may run. Both are required.
- `--workers` is a count or a range, 1 where left out. The command finds the granted number in
  `REPO_TASKS_LEASE_WORKERS` and `PYTEST_XDIST_AUTO_NUM_WORKERS`, so `pytest -n auto` obeys.
- A run that does not fit now waits in line, first come first served, for 30 minutes or `--wait`
  minutes. `--wait 0` asks once.
- The command reads nothing from stdin.
- **Over ssh, pass `--client-alive 45`** and send a line at least that often: the run ends when
  stdin is silent for that long or closes.
  `(while echo; do sleep 15; done) | ssh <host> lease run
  --client-alive 45 …` does it by hand.
  Without the flag, a lost connection is only noticed when the server hangs up the session.

| Exit code         | What happened                                                  | The way out                                                                        |
| :---------------- | :------------------------------------------------------------- | :--------------------------------------------------------------------------------- |
| **the command's** | It ran to its own end inside its limits (its 75 or 76 as 1)    | Read the command's output                                                          |
| **75**            | Not run: no lease in time, too large for the machine, no limit | The `[lease] not run:` line says which: wait longer, ask for less, fix the machine |
| **76**            | Ended by its limit of memory or time, or stopped               | The line says which: raise `--memory` or `--minutes`, or run less at a time        |

A machine's own settings are in `~/.config/repo-tasks/lease.toml` (under `$XDG_CONFIG_HOME` where
set), and every one has a default:

```toml
reserve-mb = 8000 # nobody is promised this; default: an eighth of the memory, at least 4096
max-workers = 6 # all leases together; default: 80 percent of the logical cores
max-memory-mb = 16000 # all leases together; default: no limit beside the reserve

[heat] # no heat line unless it is written
line-c = 70 # over this, nothing new starts but one worker on an otherwise free machine
add-below-watts = 40 # a run gets more than its least workers only below this
url = "http://127.0.0.1:8085/data.json" # a LibreHardwareMonitor web server, with its sensor ids
temperature = "/sensor/id" # without `url`, files in millidegrees and microwatts
watts = "/sensor/id"
```

The record is one file of JSON lines per run under `~/.local/state/repo-tasks/runs/<day>/`.

**The lease and the ledger do not know of each other yet.** A lease counts memory and its own
workers; the ledger counts the workers of its slots. Neither waits for the other: a command under a
lease takes no slot, and a `lease run` inside a slot asks for no more workers than the slot has.

`lease` is one file of Python 3.11 that needs only the standard library, so it can be copied to
another machine and started there: `python3 repo_tasks_lease.py run …`.

**Full speed on Windows.** Windows keeps a process without a visible window, which is every run an
agent starts, on the processor's efficiency cores. Where asked, a pytest run of an environment with
repo-tasks, and a `ledger.slot` body, ask it not to, for their own processes only; no setting of
Windows changes, and the worker limit and the lower priority stay. The computer can run warmer
meanwhile, so it is off unless asked for, ledger or not. `REPO_TASKS_FULL_SPEED=1` turns it on for a
person or one command, `full-speed = true` under `[test]` in `repo-tasks.toml` for a repo, `0` in
the variable wins over the file, and `inv doctor` says which holds. A process you start yourself
asks for itself: `ProcessPoolExecutor(workers, initializer=run_at_full_speed)`, from
`repo_tasks_pytest.full_speed`. Linux and macOS have no such question.

**For agents**, [`skills/repo-tasks/`](skills/repo-tasks/SKILL.md) is a skill for running these
tasks, and [`contributing/test-loop.md`](contributing/test-loop.md) says when to run how much.

`--scope` picks how much `test.related` takes, and `inv quality.related --scope` passes it on.
`safe` is the default and is everything above. `merge` is for a branch being merged and `branch` for
the work on one: both are narrower, never run every test, and print what they leave to a later step.
A branch takes the changed, named, coupled and smoke tests and a unit test's direct import, and no
heavy file. A changed test helper reaches, in both, only the tests taking a name the change touched.
`[test] slowest = true` ends every run of 50 tests or more with the ten slowest tests and files. A
repo tunes this in `repo-tasks.toml`, every key empty by default:

```toml
[test]
scope = "merge" # this repo's default, instead of safe
tiers = ["tests/unit", "tests/integration"] # the folders selection picks from
smoke = ["tests/unit/test_smoke.py"] # in every selection
full-run-only = ["src/pkg/config.py"] # merge, branch: its importers wait for the full gate
hub = 12 # branch: a module more unit tests import is left to the merge
wide-cause = 25 # say when one cause picks more test files than this
mentioned = ["docs/**"] # merge, branch: documents whose mention still picks tests
not-ids = ["assets/tiles/**"] # merge, branch: data files whose bare name is an ordinary word

[test.depth] # merge: how many import hops, per tier
"tests/unit" = 3
"tests/integration" = 1

[[test.couplings]] # a link no import shows
changed = "assets/maps/**"
tests = ["tests/integration/test_maps.py"]
why = "maps"
```

A glob's `*` stays in one directory and `**` crosses them.

`inv test.integration` exercises `dist.py`/`docker.py`/`helm.py`/`version.py` — including the whole
`tests/fixtures/sample-service` round trip — against a real local `pypi-server` and a real local
`registry:3` container. It needs a reachable Docker daemon and is never part of `check`/`precommit`.
No extra dependency group to install: everything that isn't a main dependency lives in `dev`. A
missing `pypi-server` skips that half of the tier; a missing or unreachable Docker daemon fails it
outright rather than skipping. Every integration target no-ops cleanly in a repo with no
`tests/integration` directory.
