# What the gate checks, and why each tool is in it or beside it

`inv quality.check` runs ruff (lint + format), dprint, pyrefly, shellcheck, shfmt, actionlint,
zizmor, hadolint, `deps.check`, `docs.link-check`, `test.untested-modules`, and the unit tier.
`inv quality.precommit` runs `fix`'s steps, then those, with `docs.build` ahead of the tests. How
each of those is _configured_ is a separate question, answered in
[`type-checking.md`](type-checking.md), [`test-tiers.md`](test-tiers.md), and
`power-user-linux-setup`'s
[`contributing/quality-tooling.md`](https://github.com/TheodoreAD/power-user-linux-setup/blob/master/contributing/quality-tooling.md).
This file answers the other one: **which classes of problem does the gate look for, which are
deliberately checked from outside it, and which are not checked at all.**

The two rules that decide in-or-out are in
[`task-module-conventions.md`](task-module-conventions.md#declare-what-a-task-needs-beyond-a-checkout)
— the chain stays deterministic and offline, and anything outside it declares what it needs. What
follows is how each tool falls out of them.

[PITFALL: **"offline" has exactly one exception, and it is invisible on a machine that has already
run `dprint`.** `dprint.json`'s five formatting plugins are remote `.wasm` URLs, fetched once into
`~/.cache/dprint` and read from there ever after — so the first run on any machine needs the
network, and every run after it does not. **CI is a fresh machine every run, so CI is always the
cold case**: measured 2026-09-06, a cold `DPRINT_CACHE_DIR` pulls 14 MB from `plugins.dprint.dev`
before the gate can format anything. This went unnoticed here because this machine's dprint cache
predates the gate itself, so the cold path had never once been exercised where the code is written.
Two consequences worth stating rather than rediscovering: a `plugins.dprint.dev` outage turns every
consumer's CI red on a step documented as offline, and whatever that host serves is what formats
every consumer's code — which is why the URLs carry `@<sha256>` (see below).]

[DECISION: pin each plugin with dprint's own `@<sha256>` suffix rather than vendoring the `.wasm`
files into this package. Vendoring would make the step genuinely offline, and costs 14 MB in a wheel
every consumer installs plus a manual re-vendor on every plugin bump — too much for a step that
needs the network once per machine. The checksum buys the half that actually matters: what arrives
is pinned even though it arrives over the wire. It is enforced, not decorative — verified 2026-09-06
that a wrong checksum fails with "Invalid checksum specified in configuration file" and exit 12
rather than being ignored. Recompute with `curl -sL <url> | sha256sum` when bumping a plugin.]

Everything in `check` ships to every consumer through `repo-tasks-quality`, so each addition is a
dependency added to `power-user-linux-setup`, `scaffoldapy`, and every generated repo — see
[`consumer-sweep.md`](consumer-sweep.md).

## What the gate prints

**By default, exactly what invoke prints**: each command echoed, its output streamed, and
`UnexpectedExit` on a failure. That is what a human at a terminal and a CI runner both get, and this
package configures nothing at all to achieve it.

**Under `REPO_TASKS_RUN_REPORT`**, every command run with `echo=True` collapses to one delimited
line, its output folded on success and replayed whole on failure, with the gate's verdict last:

```
ruff check . | ok | 0.0s | All checks passed!
ruff format . | ok | 0.0s | 1 file reformatted
pyrefly check | ok | 2.5s | 0 errors, 0 warnings, 0 notes
uv lock --check | ok | 0.0s | Resolved 64 packages in 1ms
pytest | ok | 1.4s | 592 passed in 1.27s
quality.precommit | PASS | 15 steps | 4.4s
```

```
ruff check . | FAIL | exit=1 | 0.0s
F401 [*] `os` imported but unused
 --> bad.py:1:8
...
Found 2 errors.
FAIL | ruff check . | exit=1 (output above)
```

`runner.py` owns the shape and carries the short form of every decision below.

### Turning it on in a consumer

**The variable is not the whole switch.** A consumer whose `tasks.py` is `from repo_tasks import ns`
needs nothing — that collection is configured at import. **A consumer that hand-builds its own root
`Collection`** — which is what `scaffoldapy`'s template generates — has to say so on that object:

```python
from repo_tasks import runner

runner.configure(namespace)  # report mode if REPO_TASKS_RUN_REPORT is set, else the failure note
```

Without it the export does nothing there, and **nothing says so**: the variable is set,
`runner.enabled()` is true, and the gate prints stock invoke output with no warning, no probe, and
no way to tell "unset" from "set and unreachable" by looking at it. Add the call in the same sweep
that bumps the pin ([`consumer-sweep.md`](consumer-sweep.md)).

[DECISION: **stock invoke is the default; report mode is opt-in through the environment** — the
user's call, 2026-09-05, on the rule of least surprise, replacing a fold-by-default design landed
hours earlier the same day. That design changed what every consumer saw on upgrade having asked for
nothing; it reached eleven of ~90 `c.run` call sites, so `deps.check` reported a line while
`deps.lock` streamed; and it turned `UnexpectedExit` into `Exit` for everyone.

The measurement behind the old default survives the flip intact, and that is the whole argument.
Over the seven days to 2026-09-05, across every consumer (60 sessions, 14,611 Bash calls), 812 of
1,396 `inv quality.*` runs — 58% — were piped through `head`/`tail`, 466 asking for the last few
lines of a ~50-line success. **All of them were agent sessions**, and that population already runs
under a `CLAUDECODE`-guarded `zshenv` snippet in `power-user-linux-setup` that sets `PIPE_FAIL` for
exactly the same reason. Setting the variable there means the session that would never reach for a
flag does not have to: agents get the report, humans and CI get stock invoke. The old design
conflated "the default" with "what agents get" because it had no mechanism to separate them.]

[DECISION: **with report mode off, a failed gate still ends with a line naming the failing command**
(the user, 2026-12-21, choosing "keep opt-in, add a failure line" over report mode on when output is
not a terminal, and over on everywhere). Walking six consumers that day, a gate that failed in plain
mode ended in the failing tool's own output, a pytest traceback, and exited non-zero with nothing
naming the step: invoke prints no "bad command exit code" block when the output was streamed, so the
traceback is the last thing read and it looks as though another step failed. `FailureNoteLocal` is
installed by `runner.configure` when the variable is unset, streams exactly as today, and on a
failing `echo=True` command with no `hide` and no `warn` prints
`FAIL | <command> | exit=N (output above)` and exits with the command's own code. The command is the
next step: copyable, and the one to re-run.

It raises the `UnexpectedExit` stock invoke would, with the same `.result`, and not `Exit`. The
first version of this raised `Exit`, which reintroduced one of the two things the fold-by-default
design was reverted for on 2026-09-05 (a different exception type for everyone), and the cost was
not needed: invoke's `Program` prints an excerpt for `UnexpectedExit` only when its result was
hidden (`e.result.hide`), and this output is streamed, so the line stays last either way. Report
mode does raise `Exit`, because there the output is hidden and the excerpt would follow the replay.
The other reason for the revert, reaching only some call sites, does not apply: the runner is
swapped at invoke's `runners.local`, so it reaches all of them.]

[DECISION: a `Local` subclass swapped in through `config.runners.local`, not a wrapper at each call
site and not a monkeypatch. `Context.run` builds its runner from that key and the stock config
already holds `Local` there, so it is invoke's own extension point. One line reaches all ~90 call
sites, which is what makes the output uniform where the previous design's eleven hand-wrapped steps
were not.]

[DECISION: the trigger is `echo=True`, so the report line **replaces** the echo line. That flag is
already this package's marker for "a command with an effect the caller should see"
([`task-module-conventions.md`](task-module-conventions.md)), while internal queries pass
`hide=True` and stay silent. No list to maintain, and a new task gets reporting by following the
convention it would follow anyway.]

[DECISION: a call site opts out by **mentioning `hide` itself** — `test.coverage` and the
integration tiers pass `hide=False`. An added kwarg was not available: invoke's
`_unify_kwargs_with_config` raises `TypeError` on any unknown `run` kwarg, so a call site carrying
one would break under stock invoke, which is the behaviour this whole design protects. `hide=False`
is invoke's own interface and a semantic no-op when the mode is off.]

[PITFALL: which makes `hide=False` read as redundant, and a later reader will delete it — silently
folding away the coverage report that is the task's entire purpose. `test_testing.py` asserts it on
every such call for that reason.]

[DECISION: the fourth column is the **last non-empty line of the tool's own output**, generic across
every command rather than parsed per tool. This replaces the pytest-specific count parser and the
former decision that pytest's `N passed` was the only number read out of a tool's output. Measured
over this gate 2026-09-05: five of nine commands print exactly one line on success and it _is_ their
summary (`All checks passed!`, `96 files already formatted`, `0 errors, 0 warnings, 0 notes`,
`Resolved 64 packages in 1ms`, `1 file reformatted`), three print nothing at all, and only pytest
prints more — nine of its ten lines being progress noise. So "does folding hide the output" answers
"only where the output was noise", and a generic rule reads no tool's format, so nothing breaks when
one of them changes its wording.]

[DECISION: on a `warn=True` call the line reports `exit=N` with **no `FAIL` token**, and does not
raise. `warn=True` already means the caller owns the exit code — pytest's exit 5 ("no tests
collected") is a pass in a repo with no tests yet, and calling it a failure would describe something
that never happened. The output is still replayed, because `deps.lock` scrapes stderr for uv's
moved-member hint and needs the failure visible above its own message.]

[DECISION: the line a failing command prints names the **command**: `FAIL | ruff check . | exit=1`
is what to re-run. `verdict` is gated on the ledger rather than on the environment, so there is one
switch and not two that can disagree. The list at the end of a red gate names the task first, see "A
red step does not end the gate".]

[DECISION: the command comes **first** on the line, against the `FAIL | exit=1 | …` shape the user
first proposed and then chose against, 2026-09-05. Command-first is pre-printable — the runner
writes `pyrefly check |` before starting and completes the line after — so a hung or killed step
names itself. Status-first cannot, and a silent hang is exactly what cost this package five days on
`docker login` ([`task-module-conventions.md`](task-module-conventions.md)). Greps stay clean either
way: `rg '\| FAIL \|'`.]

[DECISION: `precommit` takes `fix`'s and `check`'s steps into one list rather than calling either.
Called, each would print its own verdict in the middle of the run, and the whole property is that
the verdict is the last line.]

[PITFALL: the replay writes stdout to stdout and stderr to stderr, flushed at each hand-off. Under
`2>&1 | tail` a block-buffered stdout and an unbuffered stderr otherwise arrive out of order, and
the verdict has to be last. Everything else on the failure path is flushed as it is printed, for the
same reason.]

[PITFALL: `Exit` rather than a re-raised `UnexpectedExit`, but only in report mode.
`UnexpectedExit.__str__` prints just the last ten lines of hidden output inside an "Encountered a
bad command exit code!" template, so letting it through would append a lossy duplicate after the
full replay. Under stock invoke it propagates untouched.]

[PITFALL: a swapped runner is invisible at the call site. Someone asking where their output went
finds nothing in `quality.py` — the answer is an env var set in a shell profile in another repo.
That is the price of the zero-call-site-churn property, and it is not fully mitigable.]

[PITFALL: a consumer that hand-builds its own `Collection` from individual modules instead of
`from repo_tasks import ns` never receives the `ns.configure` call, so report mode does nothing for
it, with no error — see "Turning it on in a consumer" above. Reaching those consumers without their
cooperation would mean patching `Config.global_defaults`, which is the unsupported monkeypatch this
design avoids, so `runner.configure` gives the line a name rather than closing the gap.]

[DECISION: `runner.configure(namespace)` rather than a documented `{"runners": {"local": ...}}`
one-liner, chosen 2026-09-06 after a consumer was found silently on stock invoke with the variable
exported. One call owns both the `enabled()` check and the config key, so no consumer re-derives
either and a later change to the mechanism does not need every consumer edited. Rejected alongside
it: printing a warning when the variable is set and the runner is unconfigured — a detectable state,
but a warning on every gate run of every repo that has not opted in is worse than the silence. It
stays available as an addition to an existing diagnostic if the silence bites twice.]

[PITFALL: the naive spelling can fail a consumer's own type check, which is a second reason the call
exists. `power-user-linux-setup` imports `repo_tasks` through an optional-import helper returning
Nones-or-modules; that return widens to `Any` under the type checker, so reading `runner.enabled`
and `runner.ReportingLocal` off it fails that repo's gate. A single `configure(namespace)` imported
directly is the shape that type-checks.]

[PITFALL: `pipefail` in the agent shell (landed the same day, in `power-user-linux-setup`) is what
makes `inv quality.check 2>&1 | tail -3` exit 1 on a red run; report mode is what makes those three
lines say why. Neither substitutes for the other. Verified together 2026-09-05 — the tailed red run
showed `FAIL | ruff check . | exit=1 (output above)` and the Bash tool reported exit 1.]

[DECISION: the switch is **an environment variable read at import, and nothing at all is configured
when it is unset**. An `invoke.yaml` opt-in was the obvious alternative and was rejected on what it
costs to state: the config file is not loaded at the point `__init__.py` imports, so honouring it
would mean installing `ReportingLocal` unconditionally and deciding per run. "Without the variable,
invoke behaves exactly as documented" then stops being provable by reading five lines and becomes an
argument about a runtime branch — and that claim is the whole product here. Add the file-based
opt-in only if a repo genuinely wants report mode permanently; nobody has asked.]

[DECISION: the variable is `REPO_TASKS_RUN_REPORT`, and an `INVOKE_`-prefixed name was rejected
precisely because it would read as native. Invoke maps `INVOKE_<KEY>` onto its own declared config
keys, so that prefix claims an ownership this package does not have, and a reader would reasonably
look for the variable in invoke's documentation.]

[PITFALL: `Context.sudo` resolves through the same `config.runners.local` key, so it is reported
too. Harmless in this package, which shells out through `sudo` nowhere — but a consumer that does
will find its sudo calls collapsed to report lines, and that is worth knowing before it is
discovered during a failure.]

[DECISION: a tolerated exit code is **correctness and belongs at the call site**, never in whatever
is doing the display. pytest's exit 5 is a pass for a repo with no tests, and the superseded
fold-by-default design had absorbed that into its step wrapper as `ok=frozenset({0, 5})` — which
made a correctness rule conditional on a display mode being on. It moved back to `testing.py`, where
`warn=True` says it at the call site and it holds in both modes. Worth stating as a rule rather than
as a fix, because the pull toward the wrapper is real: the wrapper is the thing that sees the exit
code.]

## A red step does not end the gate

`check`, `precommit`, `related` and `fix` run every step and end by naming the red ones, the same in
plain and report mode (the user, 2026-12-27):

```
FAIL | quality.lint-check | exit=1 | ruff check .
FAIL | quality.type-check | exit=1 | pyrefly check
not run | test.unit | waits for the steps above
quality.check | FAIL | 2 red, 1 not run, 13 ok | 6.1s
```

The exit code is the first red step's, which is what a run gave when the gate stopped there, so CI,
pr-scribe's `gate run` and scripts see no change. 3 stays "no worker slot" and Ctrl-C gives 130. A
step of several commands (`format-check`, `format-apply`, `workflow-check`, `js-check`) runs all of
them.

It stopped at the first red step before, because the steps were invoke pre-tasks. From 30 session
transcripts, 2026-12-27: of 33 gate runs red on a cheap step, the next run was red on another step 7
times, ruff and the type checker hiding each other more often than either hid a test.

[DECISION: **the tests wait while a cheap step is red** (the user, 2026-12-27). Fixing the finding
changes the tree, so a full run follows whatever the tests said: running them then never saves test
time, and under load it holds workers other sessions wait for. The cost is that a red test is heard
of one round later. Look again if a gate can one day carry a pass over a fix.]

[DECISION: a check whose fixer was red in the same `precommit` is not run, it would print the same
finding twice. `js-check` still runs after a red `js-apply`: it also runs `tsc`, which the fixer
does not.]

[DECISION: `docs.build` runs before the tests in `precommit`. It is one of the cheap steps, about
1.5 s, and a red one holds the tests back like any other.]

[DECISION: the steps run in the gate's **body**, from a table in `quality.py`. Rejected: an
`Executor` subclass, because `inv` is invoke's own program and takes none from a `tasks.py`; and
wrapping each pre-task in one that swallows its failure, because every wrapper is a second task
object that the namespace, the docs table and the tests would all have to see through.
`requirements.composes` registers the table, or `requirements.effective` would read a gate as
needing nothing.]

[PITFALL: **Ctrl-C does not reach the gate on its own.** invoke catches the `KeyboardInterrupt` and
writes it to the child, so the step only looks red, and pytest answers 2, which says nothing.
`runner._Ordered.send_interrupt` notes it. A consumer that never calls `runner.configure` has no
such runner, and there the gate stops only on an exit of 130 or Windows' 0xC000013A.]

[PITFALL: calling a task runs its body and not its `pre`, so a gate takes `fix`'s steps, not `fix`.]

## In the gate

**`deps.check` (`uv lock --check`)** — a `pyproject.toml` edit without a re-lock used to pass
`precommit` locally and fail in CI, where `bootstrap.sh`'s `uv sync --locked` catches it by
accident. It is offline, deterministic, and needs no `.venv`, so the gate is where it belongs and
the local/CI divergence closes.

**zizmor, folded into `workflow_check` rather than given its own task.** actionlint covers workflow
correctness and nothing covered workflow security, which matters here because `publish.yml` carries
`id-token: write` against PyPI Trusted Publishing. zizmor's online audits are opt-in behind a token,
so the offline default qualifies.

[DECISION: one task per question the developer asks ("are my workflows OK?"), not one per binary.
The precedent is `format_check`, which runs ruff and dprint under one name. Both tools file-gate on
the same `.github/workflows/*.yml` list, so the no-op-cleanly contract is unchanged.]

[PITFALL: `--offline` is passed explicitly even though it is already the default. zizmor enables its
online audits whenever `GH_TOKEN`/`GITHUB_TOKEN` is in the environment, which is the normal state
inside CI — without the flag the gate's rule set differs between a laptop and a runner.]

**hadolint (`quality.dockerfile_check`)**, file-gated on tracked `Dockerfile`/`*.Dockerfile` paths,
with `require_tool("hadolint")` inside the branch exactly as `shell_check` does.

[DECISION: hadolint and `docker build --check` are not substitutes, and both are adopted at
different tiers. Measured: Docker's built-in checks are 21 rules, almost entirely build semantics
and casing (`StageNameCasing`, `FromAsCasing`, `LegacyKeyValueFormat`, `UndefinedVar`,
`CopyIgnoredFile`, `SecretsUsedInArgOrEnv`). hadolint is ~100 `DL####` rules plus embedded
ShellCheck over every `RUN` body — apt pinning, `apt-get update` layer merging,
`--no-install-recommends`, `ADD` vs `COPY`, `latest` base tags, root user. For a
`debian:bookworm-slim` + apt + non-root-user image, hadolint's slice is the one with findings in it;
Docker's slice is real but needs a daemon, so it lands in the integration tier instead.]

No `.hadolint.yaml` until a suppression is actually needed, matching the `.shellcheckrc` posture: an
exclusion lands in the file with an inline reason, following kubernetes' precedent, rather than as a
flag on the call. The accepted cost is ~12 MB in every consumer's venv, including consumers with no
Dockerfile — the same dependency-weight concern that eventually cost devpi its place in the
integration tier ([`test-tiers.md`](test-tiers.md), "Package index").

**`docs.link_check`, hand-rolled.** Extracts markdown links, resolves the relative ones against the
containing file, asserts each target exists and that any `#fragment` names a heading that is still
there. Relative links only — not external URLs, not HTML. It earns a gate slot because the
`plan-docs` retirement procedure requires the finishing grep to return no live pointers and nothing
enforced it: the first revision of the plan that proposed this task shipped two dangling citations
to a plan retired in the same session.

It checks **anchors** as well as files, which is the half a rename breaks: `file.md#heading` used to
verify the file and never the heading.

[DECISION: an anchor resolves against the **union** of two sluggers, and a link passes if either
matches. The same markdown has two renderers in this family — a docs site through python-markdown's
`toc` extension, and `plans/`, `contributing/`, `AGENTS.md` and every README read on github.com —
and they agree on the common case while differing on punctuation and space runs. Requiring either
alone reports correct links in the other renderer as broken. Duplicate headings are suffixed both
ways too: python-markdown appends `_1`, github.com appends `-1`.]

[DECISION: this stays in `link_check` rather than being left to `docs.build`, even though
`zensical build --strict` also catches a dangling anchor. They are not substitutes and neither
subsumes the other — and they are not even in the same half, since the anchor check is offline and
read-only where the build writes a site, so only this one is in `check`. The strict build sees only
a repo that _has_ a docs site, and only the pages inside it; `link_check` sees every tracked
markdown file, which for most consumers — `repo-tasks` included — is all of them, and is where
`plans/` and `contributing/` cross-references live. The strict build catches things anchors cannot,
such as an unresolved nav entry, so both earn their place.]

[PITFALL: three slugger bugs, all of them found by measurement rather than by reading. `_` is an
identifier in these docs and not emphasis — stripping it turns `config_files` into `configfiles`, an
anchor no renderer emits. github.com does **not** collapse runs of spaces, so
`## Bash & the CLI allowlist` drops the ampersand and keeps both surrounding spaces, leaving a
double hyphen. And a single duplicate counter shared between the two sluggers counts every heading
twice, numbering a repeated `## Notes` as `notes_2`/`notes-3`. The first two reported correct links
as broken; the third was caught by the test written for duplicate handling. All three ship as
regression tests.]

[DECISION: hand-rolled rather than lychee, against the usual "prefer the maintained external
project" default, on two measured facts. `lychee-bin` — the only maintained PyPI wrapper — is a 78.1
MB manylinux x86_64 wheel, 6.5× hadolint's, shipped to every consumer for link checking. And it has
exactly one release ever (0.24.2, seventeen minutes after upstream's own `lychee-v0.24.2`): current
with upstream today, but a single data point is not a version-tracking record. The lighter prior art
is dead — `pytest-check-links` last released 2024-04, `linkcheckmd` 2021-02. The need is narrow
enough that ~40 lines covers it.]

**`docs.build` (`zensical build --strict`)**, file-gated on `zensical.toml` or `mkdocs.yml` — **in
`precommit`, not in `check`.** It is what a repo with a published site gets beyond `link_check`:
everything the renderer itself objects to, an unresolved nav entry included.

[DECISION: taken 2026-09-04, after a dangling anchor shipped a red Pages deploy twice in one
consumer. A heading rename changed an anchor while another page kept linking to the old one; `CI`
passed green on both commits while `Deploy docs to GitHub Pages` failed on both, so the branch moved
twice with the published site serving the last good build. At the time this was the only check in
the family that could see it — `link_check` stripped the fragment by design and exited 0 on that
exact input. Measured cost on a 41-page site: ~1.5 s, about +23% on a 6.8 s gate.]

[DECISION: **`precommit`, because `check` must not mutate** — the user's call, 2026-09-04, _"check
shouldn't mutate"_ and then _"i agree with docs build in precommit"_. `check` is the read-only,
CI-style half by construction: safe run concurrently, safe on a read-only checkout, and twice with
the same answer. Building a site into the working tree from a task documented as "no changes
written" is a category error whatever `.gitignore` thinks of the output. Zensical cannot avoid the
write either, probed at 0.0.44 rather than assumed: `zensical build` takes only `--config-file`,
`--clean` and `--strict`, with no output directory at all, and an out-of-tree `site_dir` in an
alternate config passes validation and then panics. So the achievable property is "leaves no net
change", never "writes nothing". The separate validate-mode the community ships — Zola's
`zola check`, Sphinx's `-b dummy`, Hugo's `--renderToMemory` — has no zensical equivalent.]

[PITFALL: the argument this beat is stronger than it looks and will be re-derived. Only `check` runs
in CI, so `check` is the cheap way to make a docs failure fail the run people already watch — and a
consumer with a docs site and no docs CI job of its own now needs one, which is a real cost this
placement imposes and the other did not. `power-user-linux-setup` paid it, giving `ci.yml` its own
`docs` job on push and pull_request. The trade was taken because a gate half that quietly stopped
being read-only is worse for every consumer, including the majority that have no docs site and gain
nothing from the build either way.]

[PITFALL: this landed in `check` first, on 2026-09-04, and was moved the same day. The plan that
specified `check` was filed from the consumer repo, revised **there** hours before the
implementation, and nothing carries a correction to a filed plan that has already been absorbed — so
the implementation was faithful to an artefact that had been withdrawn. Worth knowing as a property
of the filing mechanism rather than as a one-off: a filed plan is a snapshot, and the repo that
filed it can move on without the copy knowing.]

[PITFALL: **the anchor case is now covered twice, and that is not redundancy to tidy up.**
`link_check` gained anchor resolution later the same day, so the deploy failure above would today be
caught by either. They cover different surfaces: this one sees only a repo that has a docs site and
only the pages inside it, while `link_check` sees every tracked markdown file. Removing either
leaves a real gap — dropping this loses nav entries and everything else the renderer checks;
dropping the anchor half of `link_check` leaves `plans/` and `contributing/` cross-references
unchecked in every consumer, most of which have no docs site at all.]

[DECISION: in `check`, not in `precommit`. `precommit` takes every step of `check`, so `check`
reaches both — and only `check` reaches CI, which is what turns a Pages failure into a failure of
the run people already watch.]

[DECISION: the no-op is keyed on the site's config file, not on whether zensical is installed.
Keying on the tool would make "this consumer's docs group is not synced" indistinguishable from
"this repo has no docs site", which is the silent pass the whole step exists to remove. Most
consumers have no docs site at all and none of them declares zensical on repo-tasks' behalf, so the
config file is what makes the step safe to run unconditionally.]

[PITFALL: this one step does **not** use `configs.require_tool`, and that is deliberate rather than
an oversight to tidy up. That helper's message names the `repo-tasks-quality` manifest and
`dependency-groups.dev`, which is right for every other gate binary and wrong for this one —
zensical is in the consumer's own `docs` group, so a consumer following that remediation would sync
the wrong group and see nothing change. `docs.py` carries its own preflight naming
`uv sync --group docs`.]

[DECISION: **which preflight a tool gets follows from what installs it, and the question is worth
asking at every new call site.** A binary the `repo-tasks-quality` manifest ships gets
`configs.require_tool`, which names the entry to add and the three commands that add it —
`_GATE_TOOL_DISTRIBUTIONS` is the map, and `act` is in it even though `test.workflows` is not a gate
step, because the manifest is still what installs it. A binary no dependency group can supply gets
its own preflight naming the real installer: `docs._require_zensical` for the consumer's `docs`
group, `ci._require_gh` for the GitHub CLI. Both of those were found the same way, one of them
2026-09-07 — `ci.status` was routing `gh` through `require_tool`, so a machine without `gh` was told
to sync a dependency group that has never contained it. Two bespoke preflights is not yet a pattern
to extract: their messages differ in exactly the part that matters, and a shared helper taking the
message as an argument would be the same code with a longer signature. `docker` and `helm` get no
preflight at all — `@requires(DOCKER)` already declares the need, and those tools' own errors are
clear.]

This is also the one step that makes "no changes written" not literally true: a repo with an
`mkdocs.yml` gets `site/` rebuilt. `site/` is gitignored in every consumer and `build` cleans on
entry rather than on exit, so nothing tracked moves and nothing accumulates between runs.

[DECISION: **pages from several folders are copied together at build time**, 2026-12-23, for a repo
whose documentation is its skills' `references/`. Zensical reads one `docs_dir`. Symlinks were
rejected, because a Windows checkout without Developer Mode turns them into text files, and so was a
committed copy, which is the second copy this exists to avoid. The links are rewritten rather than
written for the site, so `link_check` still checks them where they stand and github.com serves
them.]

**`test.untested_modules`** — every module under `src/<pkg>/` has a `tests/unit/test_<module>.py`.
Deterministic, offline, no-ops cleanly where either directory is absent.

[DECISION: the file-existence check is the gate half and coverage is the report half, not the other
way round. The unit tier is `MockContext` command-string assertion, so a line-coverage number
largely measures how much mocking was written — [`test-tiers.md`](test-tiers.md) records two real
`dist.py` bugs that survived full unit coverage. A threshold on that number is metric-gaming waiting
to happen. "Which module has no tests at all" is the question with a true answer.]

## Generation runs first, and only one half of it is checkable

`docs.generate` is the first step of `fix`, and `docs.generate-check` is a step of `check`. The
ordering is the decision: a generator that runs _after_ the formatters has to emit output already in
the formatter's style, and that padding is a workaround maintained in the renderer forever. Running
it first makes generated markdown ordinary markdown.

[DECISION: **both halves compare with formatter-owned layout normalized away** — whitespace, and
runs of three or more dashes. A byte comparison fails in both directions: the check half fails
forever, because what is on disk has been through dprint and what was rendered has not, and the
generate half rewrites the block on every run, which dprint then re-aligns, so the file shows as
modified after every `inv quality.fix`. Whitespace alone was not enough — dprint pads a table's
delimiter row to the column width, which is a difference in the dashes themselves. The limit worth
knowing is that this is per line, so a block whose body is prose the formatter re-wraps is not
covered; every block today is a table.]

[DECISION: **a consumer's own generators are declared as commands in `repo-tasks.toml`'s
`[docs] generators`, and get no check-half counterpart.** Commands rather than task names because a
task composed here cannot see the consumer's invoke namespace — `pre=` chains are built in this
package — so reaching one means a subprocess either way, and taking the whole command covers a
generator that is not an invoke task at all. No check counterpart because a generator _writes_, so
running it from the read-only half is a category error, and the enforcement already exists one layer
down: a drift test asserting the rendered block matches the file runs in the unit tier, which this
gate includes. That test is also the better check, since it names the task to run.]

## Standalone, by rule 1

**`deps.audit` (`uv audit`, OSV-backed).** The result changes when the OSV database changes, not
when the code does, so a gate step would fail a commit that changed nothing — and would make
`precommit` require network in every consumer. This is the case that motivated rule 1.

[DECISION: `--locked`, not a re-resolve. It audits exactly what `uv.lock` commits to, which is what
a consumer actually installs, and it keeps `deps.py`'s single-writer discipline intact — `lock` is
the only task that may rewrite the lock file. A re-resolving audit would report on a dependency set
nobody has.]

[DECISION: no suppression mechanism. A vulnerable transitive with no fixed version stops the task
loudly, matching "stop loudly and say what to run next". An ignore list would be a second place
where "which advisories do we accept" lives, with no expiry. Build one only when a real unfixable
advisory blocks work. One did, for four days: `devpi-server`'s `setuptools<=81` held two advisories
open that nothing here could fix. The decision held, and the fix was to remove the dependency rather
than to suppress its advisory — see [`test-tiers.md`](test-tiers.md), "Package index". That is the
outcome the no-suppression rule is for: a suppression list would have hidden the pin instead of
costing it.]

**`docker.check`** (`docker build --check`) needs a daemon, so it is standalone and exercised from
the integration tier, which already builds both images for real.

**`test.coverage`** — `pytest --cov`, report only, no `--cov-fail-under`; see the decision above.

**`quality.verify_types`** — `pyrefly coverage check --public-only src/repo_tasks`, a completeness
report over the public surface that `py.typed` and `invoke-stubs` make a public contract. Its output
is a report, and a consumer package's own completeness is not this gate's business. The half that
_is_ enforced is `tests/unit/test_types.py`, whose `assert_type` assertions pin what a consumer
actually sees — that `@task` preserves the decorated function's signature, and that
`from invoke import task` resolves as a public re-export. Those are the two gaps `invoke-stubs` was
written to close ([`type-checking.md`](type-checking.md)); without them a stub regression surfaces
only as noise in every consumer.

**`ci.status`** — recent Actions runs for a branch and whether any failed, wrapping `gh run list`.
It exists because push-triggered CI on a repo with direct-to-main pushes fails silently: nobody
watches the Actions tab.

[DECISION: standalone, not wired into `gitflow`'s push paths. gitflow's `--push` steps cover the
release flow, which is not where these pushes happened — direct pushes to `main` were, until
2026-12-26. A preflight in gitflow would guard the path that needs it least.]

### Action currency has two halves, and each is blind to the other

`ci.status` reports what GitHub has decided to deprecate; `ci.check-actions` reports what is merely
behind. They look like one feature and are not. Measured here 2026-08-29, on the three actions that
were out of date at the same moment:

| action                | behind by | GitHub annotated it?                   |
| --------------------- | --------- | -------------------------------------- |
| `actions/checkout`    | 3 majors  | **yes** — a deprecated Node 20 runtime |
| `astral-sh/setup-uv`  | 1 major   | no                                     |
| `docker/login-action` | 1 major   | no                                     |

[DECISION: build both, having first decided to build only the annotation half. Annotations are
strictly the more _general_ check — no version oracle, no new dependency, one extra call inside a
task already talking to GitHub, and they catch every future deprecation class (runner images, action
archival, the next Node bump) rather than only the one that prompted them. That reasoning was right
and was not a substitute: two thirds of what was actually stale here was invisible to it, and would
have stayed invisible forever rather than merely once.]

**Verify a deprecation fix by annotation, not by conclusion.** A green run looks identical before
and after the fix — that is the whole reason the family's actions sat three majors behind a
deprecated Node for roughly eleven months. The check that closes such a fix is re-reading the
annotations on a post-change run:

```shell
gh api repos/<owner>/<repo>/actions/runs/<run-id>/jobs --jq '.jobs[] | .id, .name'
gh api repos/<owner>/<repo>/check-runs/<job-id>/annotations --jq '.[] | .annotation_level + " | " + .message'
```

[PITFALL: an empty `[]` means two different things — no annotations, or a call that could not read
check runs at all. Confirm the absence against a run known to carry the warning (the pre-fix run of
the same workflow) before reading silence as success. `inv ci.status --limit 3` shows both at once:
the older runs print the warning, the newest prints nothing.]

[PITFALL: **a version bump can invalidate a prose comment, and no gate can see it.** A
`persist-credentials: false` was explained by a comment saying the credentials would otherwise be
left in `.git/config` — true through `actions/checkout` v5, false from v6, which moved them to a
separate file. Neither actionlint, nor zizmor, nor a test suite reads English, so the sentence would
have survived the bump unread. When bumping a major, grep the workflow's comments for claims about
the old behaviour, not just its `uses:` lines.]

[PITFALL: **`rg` skips dot-directories, so a sweep over `.github/` silently reports nothing.**
`rg 'uses: ' <repo>/template` returns no hits while `template/.github/workflows/ci.yml` sits right
there; `--hidden` is what finds it. It matters most exactly where it hurts most — a template's
workflows are the highest-leverage call site in this family, their path is hidden, and an empty
result reads as "already clean".]

### Nothing here runs on a schedule, and that is the decision

Three things answer a question whose answer changes without any code changing, so each is correctly
outside `check` — and each can therefore sit stale or red with a green terminal everywhere:
`deps.audit`, the integration tier (which sat red for an unknown length of time on a bad fixture,
and hid a second failure behind it while it was), and `ci.check-actions`.

[DECISION: no scheduled workflow. A schedule surfaces staleness only to a reader, and this repo
pushes straight to `main` and reviews no PRs — a red scheduled run has no natural audience. An
unwatched scheduled job is worse than a known gap, because it looks like coverage. The answer is
`ci.status` as a deliberate pre-push step, plus running the other two by hand when their subject
changes: `deps.audit` when dependencies move, `ci.check-actions` when a workflow is edited. The
residual staleness risk is accepted, not pending. Settled 2026-08-30.

This rules out a _schedule_, not a _trigger_. The push-triggered dependency audit is the trigger it
left open, and it landed 2026-08-31 — see "The dependency audit runs as its own workflow" below. The
gap that trigger cannot close, an advisory landing with no push here, is open on its own terms in
`plans/2026-09-04-scheduled-dependency-audit.md` rather than settled by this decision.]

**Run `inv ci.status` before pushing.** It is the habit the decision above rests on, and the only
thing standing between a failed push-triggered run and nobody noticing.

### The dependency audit runs as its own workflow

`security.yml` runs the audit on push to `main` and `develop` and on manual dispatch;
`security-reusable.yml` holds the actual job and every other repo in the family calls it.

[DECISION: a separate workflow, not a step in `ci.yml`. The separation is the signal, not tidiness:
GitHub gives every workflow its own check run, its own name against the commit, and its own badge,
so `CI ✓` beside `Security ✗` says "the code is fine, the dependencies are not" with nothing further
to configure. Folding it into `ci.yml` would also put a network call inside the workflow whose whole
point is that `quality.check` runs offline, and would run it on every feature-branch push.]

[DECISION: **a red `main` on an unfixable advisory is the intended outcome**, per the user
2026-08-31. There is no suppression list and no acknowledge-and-move-on, so an advisory on a
transitive with no fixed version keeps `main` red until someone acts. This repo has been in that
exact state before — `devpi-server` pinned `setuptools<=81` for four days. Accepted, because the
alternative is a suppression file that outlives the advisory it silenced.]

[DECISION: SARIF uploaded to code scanning, so findings land in the Security tab, was **rejected on
uniformity**. It needs a GitHub Code Security licence on private repositories, and this family is
mixed — five public repos and four private ones, measured 2026-08-31 — so it could not be the same
everywhere, which was the requirement. `uv audit` also emits only `text` and `json`, so that route
would additionally need a SARIF converter nobody maintains. A separate workflow gets the same
"security is separate from correctness" reading for free, on every plan.]

[DECISION: the reusable workflow lives in **this** repo because this repo is public. On Free, Pro
and Team a reusable workflow must be in the same repository or a public one, so a public host is
callable from the family's private repos while a private host would need Enterprise.]

[SUPERSEDED 2026-12-23 by [`shared-ci.md`](shared-ci.md), callers follow the branch `ci-v1`. Was:
**callers pin a full SHA, not `@main`** — chosen by the user 2026-09-04 on stability. A moving ref
means every consumer's audit changes the moment this repo's `main` does, including in repos nobody
is working in; a SHA means a consumer runs the workflow it was pinned to until someone changes it
deliberately. The cost is the bump, and it is smaller than it looks: `ci.check-actions` already
parses a job-level `uses:` for a reusable workflow, recognises a 40-hex SHA, and reads a trailing
`# <version>` comment as the human-readable pin, so a stale ref is reportable rather than
invisible.]

[PITFALL: **`_latest_tag` reads GitHub Releases, not tags**, so a repo that tags without releasing
is invisible to the currency check rather than reported as behind. That was this repo's own state
until 2026-09-08 — a `v0.2.0` tag and no Release, so a consumer's pin to `security-reusable.yml`
went stale silently. Closed by publishing `v0.3.0` through `inv release.create`, which is what made
the check live for this pin; the trap remains for any action or reusable workflow whose owner tags
only.]

[PITFALL: **the check cannot be observed from inside this repo, and its silence here is correct.**
This repo calls its own reusable workflow by relative path, which resolves to no `owner/repo`, so
`ci.check-actions` prints no line for it however stale a consumer's pin gets. Confirm it one level
down instead: `gh api repos/<owner>/<repo>/releases/latest --jq .tag_name` answering rather than
404ing is what tells you a consumer will now get a verdict. Whoever next wonders why the task says
nothing about the pin this section is about will otherwise re-derive it.]

[PITFALL: the job installs nothing and caches nothing, and that is not an oversight to "fix" later.
`uv audit --locked` reads `uv.lock` and queries OSV — measured 2026-08-31 on a clean checkout with
no `.venv` at all, 0.72s wall. Adding `./bootstrap.sh` to give it `inv deps.audit` would install the
whole dev group to shell out to one uv subcommand, and would restrict the workflow to repos that use
`repo-tasks`. The cost of the raw command is that the string lives in two places;
`test_deps.py::test_audit_command_matches_the_reusable_workflow` fails if they diverge.]

### The consumer canary runs as its own workflow too

`canary.yml` checks out `scaffoldapy` beside this repo, installs **this checkout** as the global
`repo-tasks` uv tool, and runs that consumer's `inv test.integration` — the tier that renders every
template combination for real and asserts each generated repo's own `inv quality.check` exits 0. On
push to `main` and `develop`, on pull requests, and on manual dispatch; unscheduled, per the
decision two sections up.

It is the only thing here that asks what a change does to a repo this package **generates**, rather
than to a repo that merely uses it, and the only check that can fail before the change reaches one.

[DECISION: **install from the checkout, not from `bootstrap-repo-tasks.sh`.** That script installs
whatever it names — `main` while unpinned, a release tag once a sweep has stamped it — and either
way that is what is already shipped, so running it would produce a green canary for a broken push.
`uv tool install --force --with-executables-from invoke ./repo-tasks` is the whole mechanism, and it
works because a generated repo deliberately declares neither `repo-tasks` nor `invoke`: every `inv`
in that tier, copier's own `_tasks` included, resolves from the global tool. Swapping the global
tool is therefore swapping the thing under test, with nothing in the consumer to change.]

[DECISION: its own workflow, for the reason the dependency audit gives above — GitHub gives each
workflow its own check run, so `CI ✓` beside `Canary ✗` already reads as "this repo is fine, what it
does to a consumer is not". `pull_request` is in the trigger list so that it is a pre-merge gate:
since 2026-12-26 work reaches `develop` by pull request.]

[DECISION: `scaffoldapy`'s default branch, not a pinned ref. The question the job asks is "does this
change break the consumer as it stands today", and a pin answers it about a consumer that no longer
exists. The cost is that the canary can go red for a reason that is not this repo's — accepted, and
the log says which side failed.]

**Why it earns a whole workflow for one consumer.** While that consumer's bootstrap was unpinned,
its CI installed `main` and so was a canary already — on _its_ push schedule. Measured 2026-09-13:
its `main` (`b2690c6`) last ran CI on 2026-09-07, red, on the starlette/`anyio` collection error
this repo fixed hours later in `487c9c8`. Six days in which the consumer's badge said broken, the
fix said fixed, and nothing ran to decide between them. That was a trigger gap.

Pinning, decided 2026-09-26 as the last step of a sweep ([`consumer-sweep.md`](consumer-sweep.md)),
turns it into more than one: a stamped consumer's CI tests the tag it was last verified against and
says nothing about unreleased code here at all. From then on this job is not a faster copy of the
consumer's own check but the only test of what an unreleased change does to a generated repo — and
the pin is only safe to take because it exists.

[PITFALL: **the canary is not the sweep, and passing it is not "consumers verified".** It covers one
of five consumers, and of that one it covers the half `inv quality.precommit` there cannot — what
gets generated. It says nothing about the four consumers whose pulled configs and dev groups have
drifted, which is `inv consumers.diff`'s subject and [`consumer-sweep.md`](consumer-sweep.md)'s.
Green here and four consumers behind is the normal state, not a contradiction.]

[PITFALL: **a local run of the consumer's tier is not this job**, and the difference is the one that
matters. Run in that repo's own checkout it measures the **globally installed** tool — whatever
`inv repo-tasks.update` last fetched — so it is evidence about a version, not about the ref in your
hands. Reproduce the job instead: clone the consumer somewhere disposable, point `HOME` at a
throwaway directory with `UV_CACHE_DIR` and `UV_PYTHON_INSTALL_DIR` pinned back to the real ones,
and `uv tool install` this working tree there. That is how the job was verified before it was
written — 10/10 combinations, 88s — and it touches neither the real tool install nor the consumer's
tree.]

## What the gate's shipped configs commit every consumer to

`pytest.ini` and `zizmor.yml` exist twice: the root copy governs this repo and
`src/repo_tasks/configs/` is the shipped canonical copy. Changes land in the root copy, then
`inv configs.promote --apply`. ruff, dprint and pyrefly are different since 2026-12-21: this repo's
root `ruff.toml`, `dprint.json` and `pyrefly.toml` extend the bases in `.repo-tasks/`, which are the
pulled copies, so a change to one lands in `.repo-tasks/<tool>-base.<ext>` and is promoted from
there (`inv configs.promote --apply --file ruff-base.toml`). See
[`config-layering.md`](config-layering.md).

**`zizmor.yml` had to become a shipped config at all** because since zizmor v1.20.0 the default
`unpinned-uses` policy is a blanket hash-pin, which contradicts the decision below to pin
`publish.yml` and nothing else. The policy is expressible only in a config file — there is no CLI
flag — so leaving it unshipped would have turned every consumer's gate red over a choice they did
not make. `"*": ref-pin` is the encoding.

**`pytest.ini`'s `filterwarnings = error`** is family-wide by design, and each `ignore:` line lands
in that same shipped file with its reason inline.

[DECISION: ignores go in the shared shipped file rather than triggering the unbuilt
`configs.local.toml` mechanism. The dependency set behind these warnings is family-uniform (invoke,
uv, pytest, bump-my-version), so a warning that needs silencing almost certainly needs it
everywhere. `configs.local.toml` stays a spec until something genuinely repo-specific appears.]

[PITFALL: the coupling that buys is real — an upstream deprecation lands and every repo in the
family goes red at once, unblocked only by an ignore landing here, a version bump, and
`configs.pull` in each consumer. It was a reasonable bet because the baseline was zero, and it has
already cost twice: the `scaffoldapy` sweep turned copier's `DirtyLocalWarning` into 21 failures
there and starlette's `TestClient` deprecation into a collection error in every generated web
service. A **consumer's own dependencies are exactly where "family-uniform" stops holding**, and
both fixes were rightly local — a scoped `catch_warnings`, and `httpx2` in the web-service
template.]

[DECISION: `httpx2` over suppressing the starlette warning. It is upstream's own instruction rather
than a workaround, `web_service` with `fetch_strategy = none` pulls in no other HTTP client so it
adds exactly one package, and FastAPI's `TestClient` with `httpx2` installed was verified to pass
under `-W error`. Suppression would have left every generated web service on a deprecated path with
a filter hiding the notice.]

[DECISION: **a temporary `ignore` carries no expiry machinery. 2026-09-26.** Matched on its exact
message, it matches nothing once upstream ships the fix, so keeping it too long costs nothing;
removing it too early turns a consumer with an old lock red. Rejected for that reason: a trigger on
upstream releases, which fires at exactly the too-early moment; a machine-readable expiry read by an
off-gate task, which measures the release rather than the consumers' locks; and a canary test that
imports the library with the ignore removed, which costs test dependencies for one line. The rule
itself is at the head of `filterwarnings` in `pytest.ini`.]

[PITFALL: **a minimal probe of starlette's `BlockingPortal` warning misses it.** Without `httpx2`
installed, `starlette.testclient` raises an earlier deprecation and collection stops there, which
reads as the bug reproducing when it is a different one.]

**`ruff.toml`'s `select`** carries `PT` (flake8-pytest-style), `FURB` (refurb), and `PGH`
(blanket-suppression hygiene), select-then-triage as with `PL`/`TRY`: turn on, run, ignore
individual codes with a stated reason rather than pre-guessing.

[DECISION: `PT` is the one that matters most for this repo's shape — a fixture-dense suite in the
hundreds of tests. Its contested rules (ruff #8796) get ignored individually after seeing real hits.
`ERA` was considered and dropped: this family's prose-comment density makes commented-out-code
detection a false-positive generator.]

## Workflow hardening

`ci.yml` carries `permissions: contents: read`, `concurrency` with `cancel-in-progress`,
`timeout-minutes` on each job, and a second job running `inv test.unit` across a 3.11–3.14 matrix.
The `quality.check` job stays single-version — the matrix exists to make
`requires-python = ">=3.11"` a true claim, and the unit tier is sub-second with no Docker, so four
of them cost nothing.

[DECISION: SHA-pin `publish.yml` only, not every workflow, and no dependabot. That file is the one
holding `id-token: write` against Trusted Publishing, so it is where a compromised action would
actually cost something. Pinning everywhere without dependabot means pins rot; adding dependabot
means a recurring PR stream on repos whose owner pushes straight to `main` and reviews no PRs. One
file's pins are maintainable by hand.]

**Re-resolving one of those pins is a two-line job, and the second line is the one that catches
people.** Ask GitHub for the tag's ref rather than copying a SHA out of a document:

```shell
gh api repos/actions/checkout/git/ref/tags/v7.0.1 --jq '.object.type + " " + .object.sha'
commit 3d3c42e5aac5ba805825da76410c181273ba90b1
```

`commit` means a lightweight tag, so the ref already _is_ the commit. An annotated tag answers `tag`
and needs one more call to dereference — pinning the tag object's SHA instead of the commit's is a
ref no checkout resolves. Re-resolve at the time of the change; a SHA written down elsewhere is a
claim about a moment, and the version comment beside it is what makes the pin readable.

[DECISION: bump the plain version refs and re-resolve the SHA pins as **separate commits**. They
have separate failure modes — a stale version ref is a version mismatch, a stale SHA is a checkout
of something nobody reviewed — and mixing them makes the pinned pair the easy half to miss.]

The auto-bumping tools were surveyed before `ci.check-actions` was written rather than after,
2026-08-28:

| tool                                                                        | fit                                                                                                                                   |
| --------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------- |
| [Dependabot](https://docs.github.com/en/code-security/) (`version-updates`) | native, free, no install; opens a PR per bump — the friction against this family's direct-to-main habit                               |
| [`pinact`](https://github.com/suzuki-shunsuke/pinact)                       | pins _and_ updates, and verifies the `# v7.0.1`-style comment beside a SHA — the only surveyed tool that handles a hash pin correctly |
| [`ratchet`](https://github.com/sethvargo/ratchet)                           | same space; Renovate understands its `# ratchet:` comments                                                                            |
| [`actions-up`](https://github.com/azat-io/actions-up)                       | interactive, warns on major bumps; interactivity is wrong for a task                                                                  |
| [Renovate](https://docs.renovatebot.com/modules/manager/github-actions/)    | most configurable, heaviest to adopt                                                                                                  |

[DECISION: a detector, not a bumper. Doing five bumps by hand cost minutes, and every bit of that
cost was reading each major's release notes to decide whether its breaking change reaches these
repos. An auto-bumping tool does the cheap half and hands over a green diff whose risk is unread —
worse than no tool on repos that push through a branch-protection bypass, because nothing downstream
forces the read. `ci.check-actions` inverts it: it automates the part that gets forgotten and leaves
the part that needs judgement. The reasoning lives beside the code in `ci.py`'s docstring too, since
that is where someone asking "why doesn't this fix it for me" is standing.]

[PITFALL: `pinact` is the best technical fit and the worst install fit, and that — not its merits —
is what decided it. None of `pinact`, `ratchet`, `actions-up` or a `*-py` wrapper of any of them
exists on PyPI (checked directly 2026-08-28); only `gha-update`, at two releases and a 5 KB
pure-Python wheel, which is too little adoption to lean on. Adopting `pinact` means a Go-binary
install method in `setup.toml` rather than the one `uv-tool` mechanism everything else uses.]

Whether `ci.check-actions` makes pinning _every_ workflow maintainable after all — the third option
the decision above did not have — is open in
[`../plans/2026-09-10-action-pinning-and-currency.md`](../plans/2026-09-10-action-pinning-and-currency.md),
along with the checker's own floor: it reads a SHA pin's version comment without checking that the
comment is true.

[DECISION: **Linux jobs float on `ubuntu-latest`, and the move to Ubuntu 26.04 was measured rather
than assumed.** Chosen by the user 2026-09-28, ahead of GitHub moving the label from 2026-10-19
(actions/runner-images#14748). A throwaway branch ran CI, Canary and the shared Security audit on
`ubuntu-24.04` and `ubuntu-26.04` side by side. Every job passed on both, and neither image raised
an annotation beyond GitHub's own migration notice. The gate takes only bash and git from the
runner: bash goes 5.2 to 5.3 and git is identical, and Python comes from uv. Pinning `ubuntu-24.04`
was the alternative. It buys stability that nothing here needed, and it is one more version that
rots with nothing reporting it, the way `ci.check-actions` reports actions. Re-measure the same way
at the next label move, rather than re-arguing it.]

[PITFALL: **uv runs the image's own Python whenever it satisfies the request**, so a job asking for
3.14 on 26.04 runs the distribution's `/usr/bin/python3.14`, not a uv-managed build. The same is
already true of 3.12 on 24.04. Harmless so far, but a failure that appears on one image only is
worth checking against `Using CPython … interpreter at:` in the bootstrap log first.]

[PITFALL: **actionlint does not know the `ubuntu-26.04` label**, in 1.7.12 or on upstream `main` as
of its last commit, 2026-04-19. Naming it in `runs-on:` fails the gate with `[runner-label]` until a
`.github/actionlint.yaml` declares it. Floating never names it.]

[PITFALL: `enable-cache` on `astral-sh/setup-uv` looks like a missing option and is not one. Its
default is `auto`, which already enables the cache on GitHub-hosted runners for exactly the `push`
and `pull_request` events this workflow uses — it is disabled only for release/tag,
`pull_request_target` and `workflow_run` events, and on self-hosted runners. Read an action's own
input defaults before recording a missing-option finding.]

[PITFALL: **a checkout major that changes where credentials live does not retire an `artipacked`
suppression.** `actions/checkout` v6 moved persisted credentials out of `.git/config` into a
separate file, which reads like the finding's premise going away — it is not, because zizmor audits
the `uses:` block's _inputs_, so a v7 site with `persist-credentials` unset is flagged identically
to a v4 one. Confirmed 2026-09-04 by dropping the one suppression in the family and running the
gate. It was restored, with the retest written into the comment: the job it guards force-pushes a
tag with the checkout's own credentials, so `persist-credentials: false` would break the thing being
flagged. A `low`/`help` finding that fails no gate is still worth suppressing deliberately rather
than leaving present, because a permanently-present accepted finding is how a real one later goes
unread.]

What zizmor found on its first run, all fixed on their merits rather than suppressed: `artipacked`
(every checkout left the job token in `.git/config`), `template-injection` (`${{ inputs.project }}`
pasted into a `run:` block in a job holding `packages: write`), `excessive-permissions`
(`id-token: write` at workflow level in `publish.yml`), and `cache-poisoning` (`setup-uv`'s `auto`
cache is off for a tag push but on for the `workflow_dispatch` path in the same file).

## Considered and not adopted

Recorded so a later sweep does not re-litigate them:

- **`pre-commit`** — a second runner, config format and mental model beside invoke, which already
  aggregates tools behind one command. `~/.agents/AGENTS.md`'s rule against mechanisms that fire
  behind an agent's back reinforces it.
- **gitleaks / secret scanning** — unnecessary here. GitHub's own `secret_scanning` and
  `secret_scanning_push_protection` are enabled on this repo, and Trusted Publishing means no PyPI
  token exists to leak. Push protection is the layer that matters; a gate-side scanner would be
  redundant weight in every consumer.
- **`yamllint` / `taplo lint`** — YAML's two real surfaces here are workflows (actionlint, zizmor)
  and Helm charts (`helm lint`), both already covered by purpose-built tools. A general linter would
  add noise, not coverage.
- **License compliance** — permissive throughout, personal repos. Revisit if a consumer goes
  corporate.
- **`configs.diff` as a gate step** — read-only, so it dodges the silent-mutation objection that
  keeps `configs.pull` standalone, but this repo's root config files are _deliberately_ allowed to
  lead the packaged copies; that is what `configs.promote` is for. A gate step would fire on the
  state the design calls normal.
- **The `S`/bandit family** — rejected wholesale as noise, and the one candidate slice, `S602`/
  `S603`/`S607` (subprocess), rejected too on 2026-09-26 after three measurements: nearly **inert**
  here rather than noisy. The package has two `subprocess` call sites; everything else shells out
  through invoke's `c.run`, which flake8-bandit does not model, and house style keeps moving calls
  onto `c.run`. A rule that cannot see what the package spends its life doing is not covering the
  concern. Whether it has reach in a consumer doing its own `subprocess.run` was never measured, and
  would be the reason to reopen this.
- **deptry** — useful by hand, not a gate step, settled 2026-09-26. Three runs across nine days and
  a version bump gave the same **4 findings, 0 defects**: `DEP002` for `python-dotenv` (deliberately
  unused, a forward-looking dependency for `.env`-based task options — **not** to be cleaned up) and
  `bump-my-version` (shelled out, invisible to import analysis), and `DEP003` twice for the
  dogfooding `repo_tasks` self-import in `tasks.py`. As a gate step every consumer would be red on
  its first run until it wrote its own ignore list. It also never checks dependency groups for
  unused entries. Run it isolated, never against the project venv:
  `env -u VIRTUAL_ENV -u PYTHONPATH uv run --no-project --with deptry deptry .` — a bare `uv run` in
  this directory can delete and recreate `.venv` when `UV_PYTHON` asks for another interpreter. The
  full measurements are in the retired `plans/2026-08-30-deferred-gate-tools.md`.
