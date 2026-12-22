# Test tiers

Three tiers, with deliberately different prerequisites. The default one must stay runnable anywhere.

| tier         | command                      | needs                                         | runs on every commit? |
| ------------ | ---------------------------- | --------------------------------------------- | --------------------- |
| unit         | `inv test.unit`              | nothing beyond the dev dependency group       | yes                   |
| integration  | `inv test.integration`       | Docker daemon                                 | no — opt-in           |
| clean-OS     | part of the integration tier | Docker daemon                                 | no — opt-in           |
| gitflow twin | part of the integration tier | `gh auth`, network, `REPO_TASKS_GITFLOW_TWIN` | no — skips unless set |
| trunk twin   | part of the integration tier | `gh auth`, network, `REPO_TASKS_TRUNK_TWIN`   | no — skips unless set |
| gitflow lab  | part of the integration tier | `git` and `bump-my-version` only              | no — opt-in, ~10 min  |

The **trunk twin** (`tests/integration/test_trunkflow_twin_integration.py`) is the same idea for a
protected trunk, against any repository set up as `git-operations.md` describes. It is not one
permanent repository: a throwaway with a generated name does, and the test reads its starting
version from it.

The **gitflow lab** (`tests/integration/test_gitflow_lab.py`) is the gitflow twin without GitHub: a
bare repository is `origin`, a second clone plays GitHub (the only thing that merges a pull
request), and the real tasks run against real git, with only the two `gh` calls replaced. It is
where every strategy question was answered (squash or merge commit, develop idle or moved, a hotfix
before or during a release), so the table in the release-flow plan cannot rot. It needs no network,
never skips, and is slow because each scenario runs `bump-my-version` several times; run it with
`pytest tests/integration/test_gitflow_lab.py` after any change to `gitflow.py`, `syncback.py`,
`trunkflow.py` or `semver.py`. On Windows a scenario takes 20 to 60 seconds, almost all of it
starting processes; the whole lab takes about 20 seconds in WSL, on its own disk, split over eight
pytest processes, so iterate there and run the touched scenarios on Windows.

`inv test.all` runs the unit tier then the whole integration tier. `inv test.smoke` and
`inv test.regression` slice the integration tier by the `smoke` marker — the fast happy-path set
versus everything else — and are registered before anything is marked, since `--strict-markers`
rejects an unregistered marker.

`inv test.workflows` is not a tier: it runs the repo's own GitHub Actions workflows locally through
[act](https://github.com/nektos/act) (Docker containers standing in for the hosted runners), which
re-runs the gate the way CI would. That is only worth doing when a workflow file itself changed —
the static half, `inv quality.workflow-check` (actionlint + zizmor), is what runs on every commit.
`inv docker.check` sits on the same line for images: BuildKit's own checks need a daemon, so
`inv quality.dockerfile-check` (hadolint) is the half in the gate and `docker.check` is exercised
from the integration tier. act's runner-image map lives in `~/.config/act/actrc`, deployed by
`power-user-linux-setup`'s `[packages.act]`; without it act's first run is an interactive prompt,
fatal under a task.

## Why the split is enforced structurally

`test.unit`/`check`/`precommit` must never start silently requiring Docker. Enforced by
`pytest.ini`'s `testpaths = tests/unit`: the default run reaches the unit tier and nothing else,
because that is the only directory it names.

[DECISION: an include, not an exclude. This was `--ignore=tests/integration` in `addopts`, which is
the brittle shape — a _new_ directory under `tests/` joins the default run the moment somebody adds
one, and nobody remembers to update an exclude. With `testpaths`, a new tier is invisible until it
is named. Same rule of thumb as [`file-discovery.md`](file-discovery.md).]

[PITFALL: `testpaths` must list `tests/unit` **alone**. Listing `tests/unit tests` looks like a
tidier fallback for a repo without the split, but measured, with both directories present it
collects the integration tier into the default run — exactly what this is meant to prevent.]

The fallback for a simple repo with a flat `tests/` comes from pytest itself, not from task code:
with `testpaths` naming a directory that does not exist, pytest warns
(`No files were found in testpaths ... Searching recursively from the current directory instead`)
and finds the tests anyway. That is why `test.unit` runs a bare `pytest` and names no path — naming
one would defeat it, since an explicit path that does not exist is a hard exit-4 usage error rather
than a warning. The other targets do name a path, so each checks the directory exists first and
prints-and-returns when it does not.

A flat `tests/` is a **supported layout, not a lesser one**. The split is what this repo and every
generated project get by default, because two tiers with different prerequisites is the shape that
needs enforcing; a project with one tier and no Docker is not doing anything wrong, and nothing in
the shipped config may punish it.

[PITFALL: `filterwarnings = error` broke exactly that, for a day, in every consumer. The fallback's
own notice is a `PytestConfigWarning`, so promoting warnings to errors turned the documented
graceful path into a hard exit-1 crash — a repo with a plain `tests/` could not run `pytest` at all.
The shipped `pytest.ini` now carries one narrow `ignore` for that single message, and
`tests/integration/test_written_files_integration.py` runs a real `pytest` subprocess over both
halves: a flat tree passes, and any _other_ warning still fails. A config that documents a fallback
must not promote that fallback's own notice.]

`test.integration` is deliberately _not_ in `check`/`precommit`'s `pre=[...]`; only `test.unit` is.

### The three promises, all three enforced

`test.unit`'s docstring promises "no Docker, no network, nothing outside tmp_path". Each of the
three is enforced by something, rather than by whoever writes the next test remembering:

| promise             | enforced by                                        |
| ------------------- | -------------------------------------------------- |
| no Docker           | `pytest.ini`'s `testpaths = tests/unit` (above)    |
| nothing outside tmp | the autouse `tmp_cwd` / `isolated_home` fixtures   |
| no network          | the autouse `no_network` fixture (`pytest-socket`) |

The network half was the one enforced by nothing until 2026-08-27. `no_network` calls
`disable_socket(allow_unix_socket=True)`, so any `socket.socket()` in a unit test raises
`SocketBlockedError` naming the call. Unix sockets stay allowed — local IPC is never the coupling
this guards against.

[DECISION: an autouse fixture, not `--disable-socket` in `pytest.ini`'s `addopts`. The plugin is
shipped, but the restriction must not be: `addopts` reaches every consumer through `configs.pull`,
including the flat-`tests/` single-tier ones, and the guard is a promise the _unit tier_ makes, not
one the shipped config gets to impose on a layout that never claimed it. A fixture is opt-in by
existing, in a file this package does not ship — which is exactly the seam wanted.]

[DECISION: `pytest-socket` and `pytest-cov` are both in the exported `repo-tasks-quality` manifest,
per the user 2026-08-27. The earlier decision kept `pytest-socket` in this repo's own `dev` group,
reasoning that shipping a plugin to consumers with no fixture using it was pure weight. Measured,
that weight is an **8.7 KB pure-python wheel** whose only dependency is pytest — and both plugins
are inert until something asks for them (`--cov`, `disable_socket()`). Standardising them costs
nothing and removes a dependency edit from the path of any repo that later wants either. What stays
per-repo is whether a test tree uses them.]

[DECISION: `pytest-timeout` joined them 2026-08-30, and is the only plugin the family-wide survey
adopted. It is inert on the same terms — nothing without `--timeout`, a `timeout` ini key or the
marker — and it answers the one concern the survey found nothing covering: a hung test in the
integration tier, which drives real subprocesses, Docker and a package index. Without it such a hang
ends as a CI job killed at `timeout-minutes` with nothing naming the test that stopped. Nothing sets
a timeout by default; a tier that wants one opts in, the same seam as the socket guard.]

[PITFALL: `pytest_socket` raises `SocketBlockedError` **and** emits a `UserWarning` carrying the
same message. Under this repo's `filterwarnings = error` a test written to prove the guard works
fails on the promoted warning rather than passing on the exception, unless it filters the warning
too. Measured 2026-08-30 while checking the guard against HTTP-mocking plugins.]

[DECISION: verified compatible with the `db-defaults` skill's picks before adopting, since that
skill's whole point is real local backing services rather than mocks. Every default there is
in-process or file-backed — `sqlite3`, `sqlalchemy`, `duckdb`, `tinydb`, `diskcache`, FTS5, `huey`,
`apscheduler`, `blinker` — and opens no socket. `qdrant-client` is the one that can go either way,
and it splits exactly along the intended line: embedded mode (`path=`/`:memory:`) passes,
`QdrantClient(url=…)` is blocked. That is the guard enforcing the stated goal, not fighting it.]

## Conftest layout

Three files, which is most of the reason the directories are split at all:

- `tests/conftest.py` — what both tiers share: `repo_root`, and `sample_chart_dir`, which resolves
  the dogfood chart's location out of `repo-tasks.toml` rather than as a literal path. Both tiers
  read that chart, and a literal in either is a trap — moving the fixture tree leaves it pointing at
  nothing, surfacing as a confusing mid-test read error rather than at collection.
- `tests/unit/conftest.py` — `c` (the `MockContext` nearly every unit test wants) and `tmp_cwd` (an
  empty directory that is also the working directory). A test needing a _specific_ run result still
  builds its own `MockContext(run=Result(exited=...))`; that is the intended split, not an
  oversight, and about 30 tests legitimately do it.

  [PITFALL: `tmp_cwd` exists because most task modules resolve inputs relative to the working
  directory — `projects.py` reads `pyproject.toml` and `repo-tasks.toml`, `dist.clean` _removes_
  `dist/`, `selfinstall` reads its stamp file. A test that forgets `monkeypatch.chdir` reads, or
  deletes, this repo's own files. Taking the fixture makes that impossible to forget.]

  It also holds the two other autouse fixtures. `isolated_home` points `HOME` at a fresh temp
  directory for every unit test; `no_network` disables sockets (`pytest-socket`'s `disable_socket`,
  Unix sockets still allowed) so the tier's third promise is enforced rather than merely stated —
  see "The three promises" above. [PITFALL: `tmp_path` sandboxes the working tree, not the user.
  `agents.wire_claude_hook` (retired 2026-11-25) wrote an env-cache file under
  `Path.home()/.cache/claude-code`, and before the fixture existed each unit run left one stale
  `tmp-pytest-of-*` file per test in the developer's real cache — ~400 accumulated before anyone
  noticed, because nothing failed. The fixture is autouse for the same reason `tmp_cwd` exists, and
  stays for any task that reaches `Path.home()`; resolve such a path at call time rather than as an
  import-time constant, or the override never lands.]
- `tests/integration/conftest.py` — the container and index fixtures, which no unit test should be
  able to reach by accident.

[PITFALL: **a `conftest.py` holds fixtures only, and nothing imports it by module name.** With a
tier-local `conftest.py` present, a bare `from conftest import X` resolves to a _different file per
tier_ — the root one from the unit tier, the tier-local one from the integration tier, where it
raises `ImportError`. Silent and direction-dependent. `scaffoldapy` hit it the day it took the
two-tier split, 2026-08-25. Shared parametrize inputs cannot be fixtures, so they go in a
distinctly-named module — `tests/support.py` there, importable as `tests.support` now that `tests/`
is a package. The packaging removes the ambiguity of the bare name, not the rule: a shared helper
module is what the packaging was adopted for (see "`tests/` is a package" below), and a
`conftest.py` imported by name is a helper module wearing a fixture file's name. This repo's tiers
consume fixtures by injection only — no test module imports a conftest by name, checked 2026-09-05.]

It is exemplary by being read, not distributed: this package ships tool config and the quality
dependency manifest, never project structure or tests. That is `scaffoldapy`'s half of the split.

The `package_index` fixture **skips gracefully** (`pytest.skip`, never a hard failure) when
`pypi-server` isn't on PATH. That is belt-and-braces rather than the main path — pypiserver lives in
`dev` like everything else, so a plain `inv venv.sync` installs it — but it keeps a half-synced
environment from looking like a real regression. A missing Docker daemon deliberately fails loudly
instead.

### `tests/` is a package, so test module basenames need not be unique

`tests/`, `tests/unit/` and `tests/integration/` each carry an `__init__.py`. That is the layout
pytest "highly recommends" for the `prepend` import mode this family uses — the documented shape for
the mode, not a workaround — and it is what the shipped `pyrightconfig.json`'s `extraPaths: ["."]`
exists to support. Adopted 2026-09-04; see [`type-checking.md`](type-checking.md), "Why `tests/` is
a package", for the guard that pays for it.

What this bought, stated as the thing it replaced: an unpackaged tree requires every test module
basename to be unique across the whole tree, because pytest imports each by bare module name and two
same-named modules collide. That was a **collection error**, exit 2, not a failing assertion —
verified 2026-09-04 by removing the `__init__.py` files and putting a `test_dupe.py` in two tiers:
`which is not the same as the test file we want to collect ... use a unique basename`. With the
packaging in place the same two files collect and pass.

[DECISION: **the `_integration` suffix stays**, though it is no longer load-bearing. It was the
convention keeping basenames unique, and it now describes rather than protects — which is a better
reason to keep a naming convention than the one it had. Nothing is renamed: a rename would churn
every integration module to buy nothing, and the suffix still tells a reader which tier a file is in
when it appears alone in a traceback or a `pytest` argument.]

`--import-mode=importlib` also removes the basename requirement and was rejected: pytest documents
that it makes testing utility modules under `tests/` not importable at all, which forecloses the
shared-helper case the packaging is for. The full three-way comparison, and what comparable projects
do, is in [`type-checking.md`](type-checking.md), "The three options, side by side".

## Unit tier: mocked `c.run`

Every task module has a `tests/unit/test_<module>.py` following `tests/unit/test_quality.py`'s
`MockContext`/`Result` pattern, asserting exact command-string construction. This is the whole tier
— fast, hermetic, no external anything.

Its blind spot is real and worth stating: mocked fixtures only exercise the payloads someone thought
to write. Two genuine `dist.py` parsing bugs survived full unit coverage and were caught immediately
by the integration tier the first time it ran against a real index (see below).

[PITFALL: **the same blind spot hides a test's own dependence on mutable repo state, and only doing
the real thing finds it.** A number of unit tests asserted version strings derived from this repo's
real `pyproject.toml` — a branch named `release/0.2.0`, a `--new-version` argument, a tag that must
not already exist — and they were correct only while the version never moved. Cutting the first real
release moved it, `next_version(...)` started returning `0.3.0`, and 11 tests went red on a commit
that a release tag would have pointed at. Nothing could have caught it earlier: the gate was green,
the release tasks are unit-tested against `MockContext`, and a mock never runs `bump-my-version` and
never rereads `pyproject.toml`. That is an argument for cutting a release early rather than late.
`tests/unit/conftest.py`'s autouse `pinned_version` fixture is the fix, and its docstring carries
why it is autouse and why it is scoped to this repo's own version rather than to every resolution.]

[DECISION: **the fixture is the whole answer, and the rule is a convention rather than a
mechanism.** Decided 2026-09-05, retiring `plans/2026-09-04-tests-asserting-mutable-repo-state.md`.
The same shape is open to any test that resolves the real project and asserts a literal about it —
the repo's own name, the `requires-python` floor, the dependency groups — but one observed instance
is not a class, and a detector would have to know where an expected value came from, which is a
data-flow question a test cannot ask about itself. So the rule is stated here and enforced by
review: a value read from this repo's own `pyproject.toml` is pinned by a fixture, never asserted
literally, and `pinned_version` grows to cover the next such value when a test first reaches for it,
not in advance.]

[DECISION: **an assertion names the part of the command it is about, never the whole string.**
Decided 2026-09-08, retiring `plans/2026-09-05-trunkflow-cut-test-matches-rc-in-a-temp-path.md`.
`test_cut_bumps_and_tags_straight_to_a_final_version` meant "this bump landed on a final version,
not a candidate" and spelled it `assert "rc" not in bump` — against the whole command, which also
carries a `NamedTemporaryFile` path. Two adjacent letters out of `tempfile`'s random alphabet were
enough to fail it. The fix is `assert bump.endswith("--new-version 0.2.0")`, which asserts strictly
more (it names the version rather than only ruling out a candidate) and puts the generated path
outside the assertion's reach. Not fixed by pinning the temp filename: the randomness is
`tempfile`'s job and is correct, and narrowing the assertion fixes the class rather than the
instance.

The reusable form is about the needle, not the file it was found in: **a short literal searched for
in a string that embeds a generated path is the shape to refuse at review.** Swept 2026-09-08 — `rc`
was the only one in the suite; every other substring-absence assertion either reads a haystack with
no generated path in it or searches for something long enough that a random name cannot produce it
(`--new-version`, `--cov-fail-under`, `dependency-groups.dev`).]

[PITFALL: **estimate a flake's rate and you will overstate it, because you only notice the
clusters.** That plan recorded "roughly one run in twenty" from having hit it twice in one session.
Measured over 200,000 generated names it is **1 in 198**, which the arithmetic agrees with — seven
adjacent pairs in an eight-character name over a 37-character alphabet is 7/37². The correction
matters in the direction that is easy to get backwards: the rarer rate makes the bug _worse_, not
more tolerable, because at one in twenty somebody eventually sees the pattern, and at one in two
hundred every occurrence is attributed to whatever else changed that day. Measure the rate before
pricing a flake — it is usually one cheap loop over the generator involved.]

That blind spot is exactly why the two coverage questions land on opposite sides of the gate.
`inv test.untested-modules` — does every module under `src/` have a `tests/unit/test_<module>.py`? —
is in `quality.check`: the question has a true answer regardless of how the tier is written. A
module with no code in it is skipped, which in practice means a docstring-only `__init__.py`; the
only test such a file could have is a placeholder. [PITFALL: the skip was missing at first and
`scaffoldapy`'s e2e tier is what found it — all ten rendered combinations failed the generated
repo's own gate, because the template's `__init__.py` is exactly one docstring. An `__init__.py`
that re-exports still needs its test: an `__all__` is a contract, and `repo_tasks/__init__.py`'s
collection wiring is one.] `inv test.coverage` is a standalone report with no `--cov-fail-under`,
because a line-coverage number over a tier of command-string assertions mostly measures how much
mocking got written, and the two `dist.py` bugs above are what a threshold on it would have called
covered.

## Integration tier: real services, locally

### Package index: a real server for the HTML branch, a stub for the JSON one

`dist.list_versions` asks a PEP 691 JSON index first and falls back to the PEP 503 HTML listing.
Those two branches are covered by two different fixtures, because no one lightweight server does
both — and the split is per-test rather than per-tier for exactly that reason.

**`package_index` — pypiserver, real.** `uv publish` uploads the freshly built wheel to it and the
HTML branch is parsed off its real response, `#sha256=` fragments and all.

[DECISION: pypiserver over devpi, reversing the original pick, 2026-08-30. devpi did serve both
branches, which is why it was chosen — but measured, it cost **61 resolved packages against
pypiserver's 4**, and `devpi-server`'s `setuptools<=81` (with its `pyramid` dependency's `<82`) held
this repo's lock on a `setuptools` with two live advisories that nothing here could fix. That in
turn blocked the push-triggered `deps.audit` step, which would have been red from its first run.
Dropping devpi took the lock from 98 packages to 63, removed `setuptools` from it entirely, and took
`inv deps.audit` to zero vulnerabilities.]

[PITFALL: pypiserver rejects a re-upload of a filename it already holds with a **409**, where devpi
tolerated it. The index fixture is module-scoped while each test publishes the repo's own wheel —
the same filename every time — so the fixture passes `--overwrite`. The alternative, hoisting the
upload into the fixture, would cost each test its own end-to-end round trip, which is the point of
the tier.]

**`json_index` — a stub, deliberately.** pypiserver serves no PEP 691 at all: measured 2026-08-30,
it answers `text/html` whatever the `Accept` header says, which is the reason it was originally
passed over. Nothing lightweight replaces it there — `simple-repository-server` does implement PEP
691, but pulls `fastapi` + `uvicorn[standard]` + `httpx` and accepts no uploads at all, so it cannot
cover `dist.publish` either.

[DECISION: a stub covers _more_ than any real server could here, which is why this is not a
downgrade. `_json_versions` has three sub-paths — a top-level `versions` key, a per-file `version`
key, and deriving the version from the filename — and no real index emits all three. Measured
2026-08-30: PyPI takes the first and omits the per-file key entirely; devpi took the third;
**nothing produces the second**, so it was mock-only for as long as devpi was the fixture. The stub
serves all three, and asserts on `seen_accept` that `dist.list_versions` genuinely put the JSON
media type on the wire — which a mocked `_get` cannot show and a real server cannot be made to
report.]

The stub is still a real socket round trip through `urllib`, so it exercises `_get`'s actual request
construction and response handling. It is a stub in the sense that the _body_ is canned, not in the
sense that the HTTP is faked.

### Docker registry: `registry:3` via `testcontainers`

`registry:3` is Docker's own [Distribution](https://github.com/distribution/distribution) registry
(Apache-2.0) — the same engine behind Docker Hub, GHCR, GitLab Registry, and Harbor. It runs
open/insecure by default with no auth or TLS, which Docker's own deploy docs call "only appropriate
for testing." That is exactly this use case.

`testcontainers` provides the fixture shape rather than hand-rolling against the `docker` SDK: its
`ryuk`-based auto-cleanup means no leaked containers even on a crashed run, which is real
boilerplate (port allocation, readiness polling, teardown-on-failure) a hand-rolled fixture would
reimplement.

[PITFALL: push and pull against `127.0.0.1:{port}/...` explicitly, never `localhost`. Docker's
`127.0.0.0/8` auto-insecure-registry exemption reliably covers the literal `127.0.0.1`, but Docker's
own docs warn against relying on it long-term, and it is not guaranteed to extend to the `localhost`
hostname identically on every platform — Docker Desktop on macOS/Windows can differ from Linux
`dockerd`. A machine that doesn't get the automatic exemption needs
`{"insecure-registries": ["127.0.0.1:<port>"]}` in `daemon.json`.]

### What this tier caught

Two real `dist.py` bugs, immediately, on first run — neither reachable through the mocked unit
fixtures, whose JSON/HTML payloads happened not to hit either gap. Both were found against devpi,
which served the index at the time:

- Its JSON file entries omit the (PEP 691-optional) `"version"` key entirely.
- Its HTML hrefs carry a `#sha256=...` fragment that broke `_html_versions`' regex.

Both fixed, with unit-level regressions pinning them:
`test_versions_derives_from_json_filename_when_version_key_absent` and
`test_versions_html_fallback_strips_sha256_fragment` in `tests/unit/test_dist.py`.

Worth keeping in view when weighing a real server against a stub: the discovery above is what a real
implementation buys, and it is a one-time payoff already banked — both shapes are now pinned by
tests, and the second still runs against a real index (pypiserver's HTML carries the same fragment).
What replaced devpi covers strictly more of `_json_versions` than devpi did, so the trade was not
coverage for weight.

### The dogfood sample: `tests/fixtures/sample-service`

`tests/integration/test_dogfood_sample_service.py` runs `docker.release` against the real
multi-stage Dockerfile and `helm.lint`/`package`/`push` against the real chart, both landing in the
same `registry:3` container, then reads them back through the registry's own API. Its siblings prove
the tasks work _at all_ (a synthetic `FROM scratch` image); this proves they work on the artifacts a
consumer would actually write, including that the container really runs the wheel `dist.build`
produced and that the chart renders the exact tag `docker.release` pushed.

Only the image _ref_ is redirected at the local registry; Dockerfile, build context, chart path, and
version group all come from the committed `repo-tasks.toml`, so the test cannot pass against a
configuration nobody ships.

[PITFALL: `helm push` needs `--plain-http` against a TLS-less registry. Unlike docker, helm has no
automatic `127.0.0.0/8` insecure-registry exemption — it speaks HTTPS to a loopback registry like
any other and fails with `server gave HTTP response to HTTPS client`.]

### Real group bump: no Docker, no index

`tests/integration/test_version_integration.py` runs `bump-my-version` for real against a throwaway
git repo holding a `pyproject.toml` and a `Chart.yaml` read from the dogfood chart. It needs neither
of this tier's services — `bump-my-version` is a runtime dependency, so the module never skips — and
lives here only because it shells out for real (git commits, git tags, a subprocess), which is
exactly what the unit tier promises not to do.

It closed a standing [UNVERIFIED]: `tests/unit/test_version.py` pins the _generated config_, but
whether bump-my-version actually finds those search strings in a real `Chart.yaml` had never been
executed.

This module used to be uncollectable in practice: `tests/integration/conftest.py` imports
`testcontainers` at module scope, and `testcontainers` lived in a separate opt-in dependency group,
so the whole directory failed to import without it — including this module, which needs nothing from
it. Folding every group into `dev` removed the cause rather than working around it.

### A fixture's stand-in version has to be a real version

Two fixtures hand a version string to code that then validates it — `clean_os_container` in
`tests/integration/conftest.py`, and `test_build_and_push_round_trip` in
`test_docker_integration.py`, both monkeypatching `current_version`. `version.py` rejects anything
that is not `X.Y.Z`, `X.Y.ZrcN`, or a dev build, so a literal `"test"` takes down eight tests at
fixture setup.

[PITFALL: `"0.0.0.dev0+gtest"` is not a valid stand-in either. `_PEP440`'s commit group is
`[0-9a-f]+`, and `test` is not hex — a dev build needs a real hex placeholder such as `+gdeadbee`.]

[PITFALL: the two fixtures cannot take the same value. `clean_os_container` starts its container
from `:latest`, and `docker.release` deliberately skips the `latest` tag for a pre-release, so a dev
build there produces an image that is never tagged and a fixture that fails one step later. It takes
the final `"0.0.0"`. Only `test_build_and_push_round_trip`, which calls `build`/`push` directly,
takes the dev build — and there it earns its keep, since asserting the pushed tag is
`0.0.0-dev.0.gdeadbee` is what proves the PEP 440 `+` local segment never reaches a registry.]

[PITFALL: an opt-in tier lets one failure hide another indefinitely. The tier sat red on this for
long enough that `pytest.ini`'s `filterwarnings = error` was adopted on a "baseline is zero across
both tiers" claim that was only true of the unit tier — the integration tier's cost (invoke's
unclosed subprocess pipes, now the `ignore:unclosed file:ResourceWarning` line there) was invisible
behind a fixture erroring at setup. Nobody's commit runs this tier by design, and it earns no
periodic run either — see [`quality-gate.md`](quality-gate.md), "Nothing here runs on a schedule".
Running it is a deliberate act, and the staleness that follows is accepted.]

## Clean-OS tier: testing user-wide effects

Several tasks mutate a real `$HOME`, not just the consumer repo — `selfinstall.py`
(`uv tool
install`), `agents.py` (writes `~/.claude/settings.json`, `~/.cache/claude-code/*`),
`direnv.py` (`direnv allow`), and the `configs.py`/`configure.py` distribution machinery. Testing
those against the dev machine's real `$HOME` risks clobbering real files and isn't reproducible in
CI.

`tests/integration/clean-os.Dockerfile` is a deliberately minimal `debian:bookworm-slim` plus
`ca-certificates`/`curl`/`git`/`direnv`, with one **non-root** `tester` user and `uv` installed
under that user's own `~/.local/bin`. Non-root is the point: these tasks are all meant to stay
user-scoped, and running as root would silently let one get away with writing somewhere a real user
never could.

It lives under `tests/integration/`, deliberately not at the repo root —
`projects.discover_docker_images(c)` treats a root-level `Dockerfile` as the repo's own implicit
shippable image, and this one is test infrastructure.

The fixture builds and pushes it through `repo_tasks.docker`'s own real `build`/`push`/`release`
tasks rather than hand-rolled build code, which dogfoods those tasks against a real Dockerfile —
until then they had only ever run against a synthetic `FROM scratch` image or mocked `c.run`.

[PITFALL: docker-py's `images.build()` eagerly resolves credentials for **every** registry listed in
`~/.docker/config.json` before building anything, so a single stale entry fails a build that never
touches that registry. Found live: a stale `gcr.io` → `docker-credential-gcloud` entry tied to a
deleted account failed the whole build. `docker.py`'s tasks always shell out to the plain `docker`
CLI, never the Python SDK, so they are immune — a corollary of dogfooding them, not a workaround.]

### What the tier covers

`tests/integration/test_clean_os_integration.py` smoke-tests the fixture itself (non-root, clean
`$HOME`, source copied in). `tests/integration/test_clean_os_user_effects.py` holds the real
mutating tests — what only this tier can cover, since the unit tests already exercise the pure
filesystem/JSON logic against `tmp_path`:

- `selfinstall.py`'s real install command produces a working global `inv` under the non-root user's
  own `~/.local/bin` on a machine with no Python at all — the `--with-executables-from invoke` claim
  its module docstring calls load-bearing — pointed at the container's local source copy instead of
  the GitHub URL, so no dependency on the real remote's tags or network.
- That installed `inv` resolves a consumer repo's `from repo_tasks import ns` tasks.py with no
  project venv existing yet — the daily-driver model, end to end.
- `direnv.allow` flips a really-blocked `.envrc` to allowed, proven behaviorally via `direnv export`
  failing before and succeeding after.

`tests/integration/test_clean_os_gate_integration.py` covers the gate itself, in its own container:
`uv sync --group dev` on a machine with none of the gate binaries, then every binary-dependent
`quality.*` step green with `.venv/bin` on PATH. ~60s.

[PITFALL: **the dev machine can pass the gate for reasons a consumer does not have, and until
2026-09-06 nothing anywhere noticed.** Measured that day with the project venv taken off PATH, four
of the eight gate binaries — `dprint`, `shellcheck`, `shfmt`, `actionlint` — still resolved from
`~/.local/bin`, installed there machine-wide by a sibling repo. So `configs.require_tool`, the
preflight written for exactly the drift where a consumer's `dependency-groups.dev` falls behind the
manifest, **cannot fire for those four on the machine where the code is written** — and `actionlint`
is the tool whose missing entry caused the incident it was written for. The absence check in this
module's `synced_repo` fixture is the load-bearing half for that reason: without it the gate run
would pass just as happily on a machine that had the tools all along, which is the state being
guarded against. `require_tool` now also warns when a binary resolves from outside the project, so
the state is at least visible where it is created — see [`quality-gate.md`](quality-gate.md).]

It is also the only place dprint's plugin fetch runs cold. Those five plugins are remote `.wasm`
URLs cached under `~/.cache/dprint`, and the dev machine's cache predates the gate that uses them —
so this container, whose cache starts empty, is what would notice a bad `@<sha256>` in the shipped
`dprint.json`.

### Fixture scope: one container per module, disjoint mutations within one

`clean_os_container` is module-scoped, which means one fresh container _per test module_ — the
smoke-test module can never observe the mutating module's writes. Within the mutating module, tests
deliberately share the container under one rule: every mutation lands on a disjoint path (the tool
install under `~/.local`, direnv's allow database, a scratch project dir plus
`~/.cache/claude-code`), and shared prerequisites (the tool install) are fixtures, never test
file-order. A future test that can't keep the disjoint-paths property gets a function-scoped
container of its own instead of joining that module — the isolation cost is paid only when a test
actually needs it, since a per-test container would repeat the `uv tool install` (a real Python +
dependency download) for every test.

## Adding a tier or a fixture

The bar this repo applies, following the `db-defaults` skill's philosophy: permissively licensed,
actively maintained, low-boilerplate, and testable inside a plain `pytest` run with no cloud
account. The one deliberate departure from that skill's usual "no Docker" criterion is here — when
the subject under test _is_ Docker, a local daemon is unavoidable. That is still "local," just not
"no Docker."

Check whether a candidate actually exercises the code paths you care about before adopting it. The
`pypiserver`/`devpi-server` decision turned entirely on that question and would have gone the other
way on maintenance and popularity alone — and then reversed six days later, because "exercises every
code path" stopped being worth 61 packages and a pinned transitive once the paths it uniquely
reached were pinned by tests and an advisory landed on that pin. Re-ask the question when the cost
changes, not only when the candidates do.

### Pytest plugins: what ships, what is recommended, what was rejected

The family-wide plugin survey ran 2026-08-30 over twenty-four candidates, and its conclusion was
narrow: the family was missing exactly one plugin, `pytest-timeout`, adopted above. The rest of its
result is here so the question is not surveyed a third time. Its plan,
`plans/2026-08-27-pytest-plugin-survey.md`, retired 2026-09-26 with nothing left open: plugins
chosen per generated interface (async, snapshots) are `scaffoldapy`'s to decide, and filed there.

**The criterion is inertness.** A plugin ships in the `repo-tasks-quality` manifest only if it does
nothing until something asks for it — `--cov`, `disable_socket()`, `--timeout`. That is what made
shipping `pytest-cov` and `pytest-socket` to every consumer cost nothing, and it disqualifies a
whole class outright: a plugin that changes behaviour on install (reordering, rerunning) alters
every consumer's suite the moment `configs.ensure-deps` runs, with no opt-in; one that changes
output on install (progress bars, diff prettifiers) does the same to a gate whose output agents read
as well as humans; one that needs a network, a daemon or a service cannot sit in a manifest whose
point is that `quality.check` runs offline anywhere. Weight is the weaker constraint —
`pytest-socket` is an 8.7 KB wheel and `hadolint-py`'s 12 MB was accepted on its merits — so judge
it, but do not lead with it.

Inertness was **measured, not reasoned**: this repo's unit tier run once as a baseline and once per
candidate with nothing changed but `uv run --with <candidate>`, the outputs compared after
normalising away ANSI escapes, uv's resolver chatter, the `plugins:` banner and every duration. A
candidate is inert when that diff is empty. Every one of the twenty-four passed the full tier with
the plugin merely installed — nothing broke `--strict-config`, `--strict-markers` or
`filterwarnings = error`, which was the failure most likely to disqualify one cheaply.

[PITFALL: **the inertness run must go through a pty, or the measurement is wrong in the exact
direction that matters.** Piped to a file, `pytest-sugar` produced output byte-identical to the
baseline and was scored inert; the same run under `script -qec` replaced the reporter wholesale —
193 KB of progress bar and per-test checkmarks against the baseline's 7.5 KB. Output plugins check
for a terminal, so the cheap way to run the experiment is precisely the way that cannot detect them.
The piped measurement was believed first.]

[DECISION: **the inert/not-inert line falls in a different place than assumed.** `pytest-randomly`
is the archetypal non-inert plugin, as predicted — but rerunning and reordering plugins had been
grouped with it, and `pytest-rerunfailures`, `pytest-xdist`, `pytest-order`, `pytest-repeat` and
`pytest-testmon` are all measurably inert: each does nothing without its flag or marker. The
criterion acquits most of the class it was expected to convict, so the rejections below stand on the
concern each plugin serves, not on the mechanics.]

The survey swept concerns the tiers actually have rather than filtering a popularity list:

| concern                                 | answered by                                         | gap?                         |
| --------------------------------------- | --------------------------------------------------- | ---------------------------- |
| line coverage                           | `pytest-cov` (shipped)                              | no                           |
| no network in the unit tier             | `pytest-socket` (shipped) + `no_network` autouse    | no                           |
| nothing written to the real `$HOME`     | `isolated_home` autouse fixture                     | no — and no plugin does this |
| nothing written outside `tmp_path`      | `tmp_cwd` fixture                                   | no                           |
| asserting the command a task builds     | invoke's own `MockContext` (14 unit modules use it) | no                           |
| async test collection                   | `anyio`, already present and configured             | no                           |
| **a hung test in the integration tier** | `pytest-timeout`, since 2026-08-30                  | closed                       |

[DECISION: **the honest answer to "which plugins is the family missing entirely" is: one.** The
concerns that looked plugin-shaped are answered by three autouse fixtures in
`tests/unit/conftest.py` and by a class invoke itself ships, and those answers are better than a
plugin would be — opt-in per tier rather than imposed through a config every consumer inherits, the
reasoning that conftest already states for the socket guard. The `$HOME`/cwd fixtures in particular
cover a hazard `~/.agents/AGENTS.md` documents as recurring and for which no maintained plugin
exists at all.]

**Recommended, not shipped.** Each is inert and would cost nothing in the manifest, but covers a
concern only some repos have — so it is a named recommendation a repo adds when it needs it. PyPI
metadata read from each project's own JSON on 2026-08-30; size is the largest wheel for the release
then current.

| candidate                              | as of 2026-08-30                   | the concern, and who has it                                                                                                                                                                                                                                                                               |
| -------------------------------------- | ---------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `hypothesis`                           | 6.167.0, 2026-08-30, 1.4 MB        | Property-based testing. Real shapes here (version arithmetic, parsers), but a testing _style_ a repo opts into, and 1.4 MB with a near-daily release cadence is weight every consumer would carry for a style most will not use.                                                                          |
| `syrupy`                               | 6.0.0, 2026-08-22, 57 KB           | Snapshot assertions — `scaffoldapy` renders templates and asserts on them by hand. That repo decides it.                                                                                                                                                                                                  |
| `pytest-httpx`, `respx`                | 0.36.2 / 0.23.1, 2026-04, 20/25 KB | HTTP fixtures, for the repos that use httpx. Both **measured to coexist with the socket guard**: under the unit tier's `disable_socket(allow_unix_socket=True)`, with a control test proving the guard live, each served its mocked response — they intercept at the transport layer, so no socket opens. |
| `time-machine`                         | 3.5.0, 2026-08-25, 70 KB           | Time control, next to the `python-conventions` skill's dates/times topic. Compiled (64 wheels), actively released.                                                                                                                                                                                        |
| `pytest-subprocess`                    | 1.6.0, 2026-05-10, 23 KB           | Mocking real subprocess calls — relevant to the integration tier, where `MockContext` deliberately does not reach.                                                                                                                                                                                        |
| `pytest-datadir`, `pytest-regressions` | 1.8.0 / 2.11.0, 6/25 KB            | Fixture-file management, for a repo whose tests grow fixture-heavy.                                                                                                                                                                                                                                       |
| `pytest-recording`                     | 0.13.4, 2025-05-08, 13 KB          | VCR-style record/replay. Recording needs network, so it belongs to the integration tier only, never near the offline gate.                                                                                                                                                                                |
| `pytest-mock`                          | 3.15.1, 2025-09-16, 10 KB          | The most-installed pytest plugin there is, and it covers no concern this family has: tests use `monkeypatch` and `MockContext` already. Popularity is a tiebreaker, not a reason.                                                                                                                         |

**Rejected, with the reason**, so a later session does not re-litigate a settled no:

| candidate              | reason                                                                                                                                                                                                                                                        |
| ---------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `pytest-sugar`         | **Not inert.** Replaces the terminal reporter entirely under a pty — 193 KB of output where the baseline prints 7.5 KB. The gate's output is read by agents as well as humans.                                                                                |
| `pytest-randomly`      | **Not inert.** Reorders every run on install. Shipping it disabled by the canonical `pytest.ini` (`-p no:randomly`) was considered and declined 2026-09-26: it would make inertness a property of a config every consumer inherits rather than of the plugin. |
| `pytest-asyncio`       | The slot is taken. `anyio` is already resolved family-wide and `pytest.ini` already derives `anyio_mode` per consumer; two async plugins in one environment is a conflict, not a choice.                                                                      |
| `pytest-rerunfailures` | Inert, so this is a values rejection rather than a mechanical one: a retry converts a real defect into a slower green run. This family already treats an xpass as a failure and every warning as an error; a rerun flag contradicts both.                     |
| `pytest-env`           | `monkeypatch.setenv` covers it, per-test rather than per-session, which is strictly better isolation. No uncovered concern.                                                                                                                                   |
| `pyfakefs`             | The concern (filesystem isolation) is already structural via `tmp_path`, `tmp_cwd` and `isolated_home`. 236 KB to re-answer a solved question.                                                                                                                |
| `pytest-check`         | Soft assertions let a test continue past a failed check, which produces tests that report several failures for one cause. No concern behind it here.                                                                                                          |
| `pytest-benchmark`     | Adds a banner line, and performance is not a concern any repo in the family has stated. Nothing to measure yet.                                                                                                                                               |
| `pytest-order`         | Inert, but explicit inter-test ordering is a dependency between tests — the thing to remove, not to declare.                                                                                                                                                  |
| `pytest-repeat`        | Inert, but the flake-hunting it serves is an occasional ad-hoc need, met by `--count` on a one-off install.                                                                                                                                                   |
| `pytest-testmon`       | Inert, but it selects tests from a local DB keyed to a working tree. The unit tier is about a second; there is nothing to save and a stale-DB failure mode to acquire.                                                                                        |
| `pytest-freezer`       | 8 releases, last 2024-12-12 — effectively parked. `time-machine` covers the same concern.                                                                                                                                                                     |
| `pytest-clarity`       | 5 releases, last 2021-06-11, **no wheel at all** (sdist only). Unmaintained.                                                                                                                                                                                  |

`pytest-asyncio` and `pytest-benchmark` are the two "banner only" cases: one configuration header
line each, no behaviour change — a weaker violation than a progress bar, and neither is rejected on
that ground alone.

### `pytest-xdist`: the unit tier runs in parallel where a repo asks

[DECISION: **opt-in, by developing with the plugin** (the user, 2026-11-29: opt-in). `test.unit`
adds `-n auto --dist worksteal` when `projects.locked_dev_packages` holds `pytest-xdist`; a repo
that does not declare it runs serially, as before. The plugin is not in `repo-tasks-quality`, which
would make every consumer parallel. Only the unit tier: the others share a cluster, a registry or a
daemon, and a bare `pytest` stays serial for one test or readable output. Rejected: `addopts` in the
shipped `pytest.ini`, which would reach every tier.]

The evidence that was being waited for, from one consumer on a 20-core machine: its gate took 390 to
530 s serially on Windows and 94 s under xdist, the cost being process start-up; the same suite ran
in 25 s serially on Linux. `--dist worksteal` took 81 s where `loadfile` took 307 s, one very large
test file landing on one worker.

### `anyio_mode`: the one line the shipped `pytest.ini` derives per consumer

A consumer with async tests needs `anyio_mode = auto`, and `pytest.ini` is the only place it can go:
pytest reads one config file, and `pytest.ini` wins over `pyproject.toml` whenever it exists. The
line is **fatal where AnyIO is absent** — its pytest plugin is what defines the key, and the shipped
`--strict-config` turns an unknown key into `ERROR: Unknown config option`, exit 4, no test run
(measured 2026-08-29, pytest 9.1.1). Whether a consumer has AnyIO is not something it chose: it
arrives through `bump-my-version -> httpx2 -> anyio`, so it is in the lock wherever repo-tasks is a
project dependency and absent where it is a global `uv tool`.

[DECISION: **derived, not shipped to everyone and not preserved as a per-repo append.** Settled
2026-08-30. `configs.pull` emits the line only when the consumer's lock installs AnyIO for
development (`projects.locked_dev_packages`: not merely resolves it behind an unsynced extra), and
`configs.diff` applies the same derivation before comparing. That keeps a pulled file fully
determined by the canonical copy plus declared facts about the consumer, so "why does this repo's
config differ" keeps one answer. The distinction the append framing missed is **derivation**
(computed from something declared) against **preservation** (arbitrary hand-edits kept across a
pull); only the second has the two-answers problem. `pythonVersion` in `pyrightconfig.json` is
derived by the same rule. Rejected: shipping AnyIO in `repo-tasks-quality` so the line could ship
unconditionally — the plugins there are justified as inert dependencies, and AnyIO would be added
only to make one key parse, making an accidental coupling permanent and putting an async framework
in every consumer's dev environment.]

[DECISION: **the predicate is the consumer's `uv.lock`**, not a probe of its `.venv`. The lock is
readable before any venv exists — `configs.pull` runs during bootstrap — needs no interpreter, and
is what `venv.sync` installs from. It also self-heals: if AnyIO leaves a lock, the next pull drops a
key that would otherwise have become fatal. A hand-installed AnyIO missing from the lock is out of
scope, as an environment disagreeing with its lock is broken independently of this.]

[PITFALL: **"is AnyIO installed" must not be answered in the process running the task.**
`importlib.util.find_spec("anyio")` inside `configs.pull` reads whichever interpreter runs
`repo_tasks`, and for a global-tool consumer that is the tool's own venv, which carries AnyIO
through the same transitive chain — measured 2026-08-30. It answers "yes" for every consumer and
writes the fatal line into exactly the repo the derivation protects. `_project_resolves_anyio` in
`src/repo_tasks/configs.py` carries the same warning. The measuring side of this has its own trap:
`uv run --with` layers over an active venv, so an absence probe must strip the environment first.]

Verified on both sides of the predicate: `power-user-linux-setup`'s 2026-09-05 sweep emitted the
line from a lock with AnyIO, and `agent-skills`' 2026-09-29 sweep omitted it from a lock without,
with its 1,306 tests and CI green on the pulled file.
