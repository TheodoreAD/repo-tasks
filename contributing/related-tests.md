# Related tests

`inv test.related` runs the unit tests a change can affect instead of all of them, and
`inv quality.related` is the gate with its test step swapped for that run. This file is why it
exists, what it does, and the one rule that keeps it honest. The selector is
`src/repo_tasks/related.py`; the task is in `src/repo_tasks/testing.py`.

## Why

A one-line change pays the whole gate. Measured 2026-12-21 over six consumers, `quality.check` took
4 s in one repo and 124 s and 141 s in two others, and `test.unit` runs the same pytest again, so a
person who runs both pays the suite twice. One repo ran 42 tests serially for 112 s. Nothing in the
output said that a narrower run or xdist existed. The gate is the part that has to stay whole; the
inner loop does not, and the unit tier is where the time goes.

[DECISION: **swap the step, do not add one.** `quality.related` is the `check` steps with `unit`
replaced by `related`, never `unit` followed by `related`. Both would run the unit tier, which is
the cost being cut. The two are built from one list, `_STATIC_CHECKS`, with `unit` appended for
`check` and `precommit` and `related` for `quality.related`, and a test pins `check`'s and
`precommit`'s steps by name so a refactor cannot change what the full gate runs.]

## What it does

- **Input**: the branch against its merge base with a base (`--base`, else detected: `origin/HEAD`,
  the trunk the repo declares in `repo-tasks.toml` (`[branches] trunk`, the one `trunkflow` and
  `gitflow` read), then `main`, `master`, `origin/main`, `origin/master`, the branch's upstream —
  never `main` assumed), plus the working tree and untracked files; or `--staged`, the index against
  HEAD. Read through git with `--no-renames`, so a rename arrives as an old path that is gone and a
  new one.
- **Mapping**, each recorded with its reason: the test file itself changed; the transitive import
  closure over every first-party `.py` file in the repo (`src/`, `tests/`, a `tasks/` package, a
  root script; hidden directories, `node_modules`, virtualenvs and root build output are out), read
  with `ast` and never imported, at any depth; the `test_<stem>.py` name (`__init__.py` to
  `test_init.py`, the convention `test.untested-modules` enforces). A changed file none of those
  reach is looked up in the tests' text by path or file name, so a test that reads `README.md` or
  `dprint.json` is its test.
- **The tier** is `tests/unit` where that exists, which is what `pytest.ini`'s `testpaths` names,
  and `tests/` otherwise. The Docker tiers are out.
- **Running**: the xdist rule `unit` uses, one helper for both, so a selection is never serial where
  the full tier is parallel. A long list is split across commands at 6000 characters, since cmd.exe
  stops at 8191. Pytest's exit 5 is a pass, as everywhere here. A fallback runs exactly what
  `test.unit` runs.
- **Output**: one line, `[test.related] 6 of 41 test files, for 3 changed files`, or the fallback
  and the file that caused it. `--explain` prints each changed file, the tests it selects and why,
  then `unattributed:`, `beyond depth:` and `outside the unit tier:`, each `none` when empty.
  `--dry-run` prints the command only.
- **Why, in a kind a reader can search for**: `test changed`, `direct import of <file>`,
  `transitive import of <file> via a.py -> b.py (3 hops)`, `named for <file>`,
  `text mention of <file>`. A test the optional depth bound cut is listed under `beyond depth:` with
  the reason it would have been selected (`beyond depth 1: transitive import of ...`), which the
  design this was ported from computed and never printed. A file that selects nothing says which of
  three it is: `(every test, because it ...)` for the file that forced the fallback,
  `(outside the
  unit tier: not run here)`, or `(no test)` for one no rule reaches.

## Fixtures, one hop

A test that takes a fixture a `conftest.py` defines, by argument or `usefixtures`, depends on the
modules that conftest imports. A change to one of them selects such tests, with the reason
`fixture import of <file> via <conftest>`. One hop only: a fixture that builds the whole program
would otherwise tie every test to every module. Before this, a module only the root conftest
imported selected nothing, in every scope.

[DECISION: every scope follows it, `safe` included, though it changes what `safe` picks: it only
adds tests, and the answer without it was a silent miss.]

## What a narrowed scope follows less widely

`merge` and `branch` differ from `safe` in these too. `safe` keeps its answers.

- **A changed test helper reaches the tests that take a name the change touched**: the top-level
  definitions that differ from the merge base, what in the helper refers to them, the files that say
  one of those names, and the tests under a conftest whose fixtures use one. Sound only under
  `tests/`, where a test has to name what it takes; a production module is reached through objects
  nobody names. Where it cannot be told (a star import, the module passed around, another helper
  passing the name on, a top-level statement defining no name), every user is followed as before.
- **A package's `__init__.py` brings only what it imports outside a function.** Importing `a.b.c`
  runs `a/__init__.py`, so a test is tied to that file's imports; an `__init__` that imports its
  modules inside functions then ties every importer of the package to all of them. In the game repo
  one lazy `__init__` added 92 test files to a merge. The accepted miss is a test that calls such a
  function, which the full gate runs.
- **A conftest fixture brings only what it names**: the modules named in its body and annotations,
  following the conftest's own definitions and the fixtures it takes, still one hop. `safe` gives a
  fixture every import of the file, so what a plugin hook imports ties every test with a fixture to
  it (63 test files against 21 for one module in the game repo).
- **A data file's id counts as a mention**: the id in quotes or `folder/id`, four characters or
  more, and never the bare word. The file name and the path count in every scope, as before. A file
  called `drawn.yaml` picked 143 test files for the word "drawn" in the game repo, which is why. The
  id is read in any case (`"Plants"` for `plants.yaml`).
- **A data file is tied to the tests with its id inside their file name** (`doors.ink` to
  `test_iso_doors.py`). Neither this nor the any-case reading applies to a document (`.md`, `.rst`),
  whose name is an ordinary word.
- **A data file named by an ordinary word is silenced only where the repo says so.**
  `[test] not-ids` lists path globs of changed data files whose bare name counts neither as an id
  nor as "named for": in a consumer `colony.yaml` picked every test with `"colony"` in quotes, 53 s
  it alone caused. The path or the file name in a test still counts, and so do couplings. What it
  can miss is a test that reads such a file by its id, so every narrowed run names the files it
  silenced and the tests. One setting for both kinds of name, and no built-in list of common words:
  that would differ between repos, and nobody would see it work.
- **A document is read by name only where the repo says so.** A changed `.md` or `.rst` outside
  `tests/` picks no test for being named or mentioned: a docstring citing a doc is not a test of it,
  and an ordinary word is a document's id (up to 13 files a diff in the game repo). A coupling says
  which tests a document feeds, or `[test] mentioned` lists path globs read as before; even then a
  heavy test is held back, since a mention never makes it the change's own area. `.txt` is read as a
  data file: a game repo keeps about a hundred content files that way, and as documents they lost
  tests. A `[test] data` key was weighed instead, and dropped because a repo that did not know of it
  would skip those tests.
- **With `[test] hub` declared, `merge` follows no chain of three imports through a hub**, a module
  more than `hub` files outside `tests/` import, and a change to a hub reaches its direct importers
  alone. Each such test is listed as left to the full gate. Without the key nothing changes.

- **A local name is not a use** (`helper_names._refers`). A helper function with a parameter or a
  variable called like another top-level definition was tied to it, so a change to that one picked
  every user of the first. A fixture's and a test's parameters still count, since pytest fills them
  by name. What it can miss: a fixture asked through a decorator this does not know as one.

In the game repo these, with the cache, took one merge of 46 files from 357 test files to 135.

## Speed: the cache, freed workers, the slowest tests

- **Parsed imports are cached by file content**, under `$XDG_CACHE_HOME/repo-tasks/related/` (else
  `~/.cache`), one file per checkout, never in the tree. The file is replaced whole, so two runs
  never mix it, and a change to the selector or the Python version empties it. In the game repo a
  selection went from 7.6 s to 0.34 s; here the graph went from 0.385 s to 0.034 s. It keeps, per
  test file, the fixture names it asks for and what it takes from each import, which were the other
  two things worked out again on every run: on a generated repo of 600 test files a 14-file
  selection at `merge` went from 1.39 CPU s to 0.39 warm and from 2.31 to 1.61 cold, with the same
  picks.
- **A run of several commands asks for freed workers between them** (`ledger.ask_again`): a merge
  granted 2 workers kept 2 for half an hour after the others had gone. Upwards, whoever is waiting
  is served first; downwards only for a run that goes first ("Holders give way", below).
- **`[test] slowest = true` prints the ten slowest tests and files** at the end of every run of 50
  tests or more, marking a unit test over 1 s and a file over 10 s that is not on the heavy list. It
  never fails a run. [DECISION: asked for, not on by default: it would print in every consumer's
  every run.]

A coupling's `changed` is one path glob or a list of them, for the many rows that feed the same
tests.

A heavy entry may be a table, `{path = "...", seconds = 90, reason = "..."}`, in place of a string.
The `pytest11` plugin then collects the files with seconds first, longest first, in every run, so a
long file is not the tail the other workers wait for. A list recording none keeps pytest's order.
[UNVERIFIED: the time saved under `--dist worksteal`.]

## For a command built on top

A repo's own command, such as one that merges branches, reads what changed the way the task does:
`repo_tasks.testing.read_changes(c, base, staged)` answers with `Changes` (`files`, `unreadable`,
`since`), and `text_before(changes, path)` gives a file's text at that commit. `related.select`
takes both as `changed` and `before`.

## The rule: unattributable means everything, never ignore

A selector that selects too little is a silent pass: the gate goes green on a change whose breaking
test was never run, and nothing says so. That is the one failure that matters here, so every rule
errs toward more tests, and a change the selector cannot place runs the whole tier and names the
file. The cases:

| file                                                           | why it cannot be attributed                       |
| -------------------------------------------------------------- | ------------------------------------------------- |
| `pyproject.toml`, `uv.lock`, `pytest.ini`, `tox.ini`           | the configuration every test runs under           |
| any `conftest.py`                                              | fixtures any test may take, with no import to see |
| a deleted or renamed Python file that is not a test            | what imported it can no longer be followed        |
| a Python file under `src/` or `tests/` that does not parse     | an import graph with a hole in it proves nothing  |
| a non-Python file (or Python the graph skips) no test mentions | nothing connects it to any test                   |
| `setup.py`, `setup.cfg`, `noxfile.py`                          | how the project is built and run, like the above  |
| a Python helper in the unit tier that no test imports          | pytest may load it by name (`pytest_plugins`, -p) |

[DECISION: **a change in another tier's directory is listed, not run and not a fallback.** A changed
file under `tests/` but outside `tests/unit` (the integration tier's tests and helpers, and a
`conftest.py` there, which pytest applies only at or below its own directory) can alter nothing the
unit tier runs, so it selects nothing and says so under `outside the unit tier:` and in the summary
line, rather than hiding in `unattributed` or running the whole tier. The Docker tiers have their
own commands. A `conftest.py` at or above the tier, and one anywhere outside `tests/`, still falls
back: placing those is what slice 1 had no way to do, and the safe answer is every test. A Python
helper inside the tier that nothing imports does fall back, as the port design says, since pytest
can load it by name; a `src/` module nothing imports does not, and is `unattributed`.]

[DECISION: **the graph is the whole repo's Python, not `src/` and `tests/`.** Found by running the
selector over a game repo's real commits against that repo's own selector (below): a test that
imports a root `tasks/` module, which imports `src/`, was not selected by a change in `src/`,
because the walk stopped at two directories. Python under any other directory now counts, a module
nothing imports is `unattributed` like an unimported `src/` module (it used to be a fallback, as
"not in the graph"), and a file that does not parse still means everything only under `src/` and
`tests/`, where the project's own code is: a `.py` template with placeholders in it is unparseable
on purpose. Only `tests/` aliases every suffix of a dotted path, since only it lands on `sys.path`.]

A module a test loads by string (`importlib.import_module`) cannot be seen by an `ast` walk. It is
not a fallback: it lands in `unattributed`, which `--explain` and the summary line print, so it is
visible rather than absent. The full gate is the net for it.

[DECISION: **no depth bound for the unit tier.** The design this was ported from bounded the walk at
three hops for unit tests, tuned for a 5,000-test game. Here the tier is cheap and a bound is
exactly a silent miss, so there is none. `select(depth=)` exists, and what it cuts is reported in
`indirect` and printed as `beyond depth:` rather than dropped. That the field and its printing exist
is the point: the original computed it and never printed it.]

[PITFALL: **a package whose `__init__.py` imports its submodules is a hub, and the closure is
correct to treat it as one.** Importing `repo_tasks.deps` runs `repo_tasks/__init__.py`, which
imports every module, so any test importing anything from the package is reached by a change to any
module. The selector counts that edge on purpose: a module that fails at import breaks every
importer of the package. It means a one-line change in a hub-shaped repo selects most of the tier
(measured on this repo), and the saving there is smaller than in a repo with a quiet `__init__.py`.
Narrowing it would mean separating an import-time break from a behaviour change, which an `ast` walk
cannot do.]

## Detecting too little

- `--explain` always prints `unattributed:`, `beyond depth:` and `outside the unit tier:`.
- `--verify` runs the rest of the tier and names each test the selection should have chosen.
- `quality.check` and `quality.precommit` stay the full gate, which CI runs, so a selection that
  missed a test is caught there rather than not at all.
- A unit test pins the main risk: the closure is transitive, and one test fails if it is cut to a
  single hop (`test_the_closure_is_transitive_and_not_cut_to_one_hop`).

## `--verify`: proving the selection did not miss

`inv test.related --verify` runs the selection, and when that passes, the rest of the unit tier
(`pytest -rfE` over every test file the selection left out, in the same xdist mode). A test outside
the selection that fails is a **miss**: the change broke it and nothing the selector reads said so.

```text
[test.related] verify: MISS — 1 test file(s) outside the selection fail:
  tests/unit/test_loader.py
    should have been selected by: src/pkg/dyn.py
    because the test's text names pkg.dyn and no import shows it
```

[DECISION: **a miss fails, with the failing run's own exit code, and prints a next step.** Not a
warning on a green run: the test is red, the full gate fails on it too, and the one thing `--verify`
adds is the sentence saying which changed file the selector should have linked to it. A warning
would let a script ignore the one run whose job is to say the selector is wrong. What one run cannot
tell is a miss from a test that was already red, so the next step says to run it on the base branch
in a separate checkout, and a failure that exists there is not a miss.]

- **Which file is blamed**, best guess first: the changed files the failing test's text names
  without importing them (its path, a dotted module name such as `pkg.dyn` as
  `importlib.import_module("pkg.dyn")` spells it, or a data file's name); else the changed files
  that selected no test at all; else every changed file, and the line says that none of the rules
  reaches this test. A bare module stem is not searched for, since it is in everything.
- **A failing selected test stops it.** If the selection itself fails, the run stops there with the
  failure and the rest is not run: the selection did its job, and a miss cannot exist yet.
- **A fallback or a full selection has nothing outside it**, and says so rather than running the
  tier twice. `--verify --dry-run` prints both commands.
- **No schedule is built in.** The design this came from suggested a weekly CI run or every Nth
  local run. A run on an unchanged tree selects nothing and passes everything, so it proves nothing;
  the value is in a change that breaks something, and `quality.check`, which CI runs, is already the
  net for that. So `--verify` is for a change worth the proof, for the commit that changes the
  selector, and as the oracle for a consumer's own tests of a coupling.
- **A known class it shows**: a test that reads a Python file by path is selected only while nothing
  else reaches that file, since the text lookup is a fallback and not a rule. When the file also has
  a test named for it, the reader of its path is a miss until it imports the file.
  `tests/unit/test_related.py` pins the shape.

`tests/integration/test_related_integration.py` runs the real thing in a throwaway git repo: a
module only a string load links to a test, a change to it, and the run that names the miss, because
only a real pytest says whether the summary lines `--verify` reads are the ones it prints.

## Scopes: how much a selection takes

`--scope safe|merge|branch`, or `[test] scope` for a repo's own default. `safe` is the default and
is what every section above describes.

| scope      | takes                                                                                                                | leaves, and who covers it                                                          |
| ---------- | -------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| **safe**   | the closure at any depth, names, mentions; every test for what nothing places                                        | nothing it knows of; the full gate for what no `ast` walk sees                     |
| **merge**  | the same within `[test.depth]`, `full-run-only` importers aside                                                      | deeper importers and unplaceable changes, to the full gate before a push           |
| **branch** | changed, named, coupled and smoke tests, a unit test's direct import unless more than `hub` import it; no heavy file | deeper importers, mentions, hubs and heavy files to `--scope merge`, then the gate |

[DECISION: **the narrow scopes are asked for, never the default**, and each run prints the miss it
accepts and then every hub and file it left. "Unattributable means everything" and "no depth bound"
stay what a repo that declares nothing gets. The cost that asked for them, measured in a game repo
with several agents: an 18-file change picked 163 of about 600 test files, 22 after narrowing.]

[DECISION: **`merge` and `branch` never run every test.** A repo that asks for a narrowed run is
saying its full gate runs before a push, and a conftest or an unmentioned image running the whole
suite on every branch is the cost being cut. Each such file is listed as `left to the full gate:`.]

A deleted or renamed module is followed rather than only listed: it stays a node in the graph, so
whatever still imports it is selected, which is the import that now fails.

[DECISION: **`full-run-only` and `[test.depth]` are not read by `safe`**, so a repo can declare them
for its narrow runs without weakening the default. Couplings and smoke tests are read by every
scope, since they only add tests.]

## Declarations in `repo-tasks.toml`

The README's `[test]` block lists the keys. What the shape of each follows from:

- **`couplings`** is matched against the changed path, so a deleted file counts, and its tests are
  the file's own area: a heavy one runs in `merge`. It is added after the other rules, so declaring
  one never removes a test.
- **`tiers`** run one pytest command each, since a tier may guard what its tests open, and every one
  with the unit tier's xdist rule. A folder listed there is one the repo says may run that way. A
  branch follows imports in the unit tier alone.
- **An entry that does nothing is printed** on every run and by `inv doctor`: a test glob that
  matches no file, a tier folder that is not there, a key nothing reads. A value of the wrong shape
  stops the task.
- **`wide-cause`** informs and never fails a run. A cause is a changed file or a coupling's `why`.

## The heavy list: `[test] heavy` in `repo-tasks.toml`

```toml
[test]
heavy = ["tests/unit/test_flight.py", "tests/unit/slow/*.py"]
```

Paths or globs relative to the repo root (`**` crosses directories), **none by default**. A repo
that declares nothing skips nothing, so the feature changes no consumer until it asks. Find the
candidates with `pytest --durations`, not by guessing.

- **What it changes**: a heavy test that the change reaches _only by import_ is left out of the
  selection and listed under `skipped heavy:` with its reason, in `--explain` under the file that
  reached it, and as `; N heavy skipped (--all-heavy runs them)` in the one-line summary. Heavy
  tests import widely, so an import alone would run them for nearly every change, which is the cost
  the list exists to avoid.
- **What still runs it**: the test changed, or is named for a changed file (even if it also imports
  it), or its text mentions one (the file's own area); `--all-heavy`; `--verify`, since it runs
  everything the selection left out; a fallback, which runs what `test.unit` runs; and
  `quality.check`/`precommit`, which never read the key. The list narrows the inner loop and nothing
  else, so the full gate is still the net under it.
- **A mistyped entry is reported, never dropped.** An entry that names no unit-tier test file (a
  typo, a moved file, a path into the integration tier, a path that climbs out of the repo) holds
  nothing back while reading as if it did. `test.related` prints `[test.related] warning:`[test]
  heavy`entry "..." in repo-tasks.toml matches no test file in the
  unit tier` on every run, and
  `inv doctor` prints the same line as a warning. A value that is not a list of non-empty strings
  stops `test.related` with the file and key named, and fails doctor.
- **Not by marker.** A marker (`@pytest.mark.heavy`) is only known after collection, and this
  selector never imports a test. A repo that marks them can list the same files here.

[DECISION: **the unit is the file, as in the design this came from.** Pytest-level selection by test
id would need a collection run to learn the ids, which is the cost being avoided. A single slow test
in a file of fast ones is a reason to split the file, which the testing skill says anyway.]

## The capacity ledger: several sessions, one machine

`src/repo_tasks/ledger.py` keeps a shared record of how many test workers the runs on a machine may
use at once, so ten agents do not each start `-n auto` at the same moment and starve the box (the
game repo measured a one-minute suite taking ten when several started together). It is the game
repo's heavy-run limiter, cut down: slots and a grant, no more.

**Opt-in, by the environment**: `REPO_TASKS_LEDGER=1` in the user's environment, which every session
inherits from when it starts. It is the one place that turns the limit on for every repo: a user
environment variable on Windows, the shell profile or `environment.d` on Linux, set by whatever
configures the machine. Off, every run starts its workers exactly as before and writes nothing.
[DECISION: off by default. The documented behaviour of `test.unit` is to start its workers at once,
and a departure from a tool's default is opt-in even when the user asked for the feature (the
standing rule, and the same one that made xdist itself opt-in). A key in `repo-tasks.toml` would be
the wrong place regardless: the question is about this machine, not this repo.]

**What takes a slot**, once it is on:

- `test.unit` and `test.related`, around their pytest run.
- `quality.check`, `precommit` and `related`, from before their first check to the end of the
  process. The slot is sized for the test step, and the test step starts no more workers than it.
- A `pytest` started by hand, through the `pytest11` plugin `repo_tasks_pytest`. Without it any
  session could go around the limit by not using `inv`. `REPO_TASKS_LEDGER=0` in front of one
  command opts that command out.
- A repo's own heavy task, through `repo_tasks.ledger.slot(label, want=, first=)`, as a `with` block
  or a decorator. It yields the workers granted, for a task that starts its own process pool.

- **Where**: `$XDG_STATE_HOME/repo-tasks/ledger`, else `~/.local/state/repo-tasks/ledger`, on every
  OS including Windows, never `%APPDATA%` or a temp directory. `REPO_TASKS_LEDGER_DIR` overrides it.
  `inv doctor` prints the budget and who holds what, once the ledger is on.
- **The budget comes from the OS**: 80% of the logical cores or of the physical memory at 1 GiB a
  worker, whichever is fewer. `REPO_TASKS_LEDGER_CAPACITY`, or a number in the `capacity` file of
  the directory, overrides it. A run asks for what its xdist flag says, or half the budget for
  `-n auto` (`REPO_TASKS_MAX_WORKERS`), takes what is left, and waits while under a quarter of its
  wish is free. The grant replaces the `-n` value, never raising it, and one worker is `-n 0`.
- **The temperature moves the budget** where `~/.config/repo-tasks/ledger.toml` names a sensor
  (`src/repo_tasks/warmth.py`). The user's limit is 70 C, and a fixed number is wrong both ways: a
  cool machine waits, and a hot one is granted all the same. 7 or 8 workers were above 70 C in 89%
  of the samples of one day
  ([`plans/2026-12-25-test-runs-on-the-fast-cores.md`](../plans/2026-12-25-test-runs-on-the-fast-cores.md)).
  The fixed number is where it starts and what stands while nothing can be read.
  - [DECISION: a file of this machine's own, not `repo-tasks.toml` or a variable. A sensor id
    belongs to one machine, and a file reaches sessions that are already open.]
  - [DECISION: the ledger reads the sensor itself, not a number a caller computes per ask: every
    repo gets it with no code of its own.]
  - [DECISION: it may go under the fixed number, to half of it: "within 70 C" cannot be kept by only
    refusing to add. It stops at half so other load cannot turn every suite into a serial one.]
  - At the line, a run that finds the ledger empty still starts, on one worker: waiting for a
    machine that something else keeps hot would look like a hang.
  - The readings are taken by whoever looks: a waiter every second, a holder between its commands.
    With nobody waiting for a minute there is nothing to add to, and the number starts anew.
- **First in line**: `slot(..., first=True)` is queued ahead of every other waiter and does not
  start on less than a quarter of the budget. For the run others wait behind, such as a merge: in
  the game repo a queued merge was once left with one worker for twelve minutes. Nothing in this
  package asks for it, since which run that is depends on a repo's workflow.
- **Holders give way** to such a run. In a consumer a merge queued 90 s and then ran on 2 of 4
  workers, 476 s of pytest for work that all four do in 240, while gates nobody waited for kept
  theirs. Between two commands (`ledger.ask_again`), a holder that is not first now gives up what
  the first run lacks, down to one worker, and a first run short of its wish is owed it: no other
  run takes it, and the processes the first run starts may, since they are the ones that run a
  merge's commands. The holder ends later, which is the price.
  - [DECISION: what it lacks, not one worker at a time: a merge offered one worker would start on
    it, and a merge of a single command stays on what it started with.]
  - [DECISION: a holder at one worker keeps it. A run that seems to hang is worse than a merge on
    three.]
  - Not solved: a gate that is one long pytest run has no point between commands, and a run first in
    line that is one command keeps what it started with.
- **Lower priority, off Windows only**: a run that takes a slot lowers its own priority (nice +10)
  and its children inherit it. On Windows it keeps the normal priority.
  `REPO_TASKS_LEDGER_LOWER_PRIORITY` set to 1 or 0 chooses either way on any OS.
  - [DECISION: Windows stopped lowering on 2026-12-28. It was there so that an editor stays
    responsive. Measured that day, 20 logical cores at 29% load, 14 starts each in turns: below
    normal, `git --version` took 1,211 ms in the mean against 55 ms at normal, 9.6 s at worst, and
    `cmd /c exit` 66 ms against 15 ms. A suite that starts git thousands of times held its slot for
    a quarter of an hour, with every other run waiting behind it. The number of workers is what
    keeps the machine usable.]
  - On one slot the same day, this repo's related and version integration files in turns: 68 and 60
    s at normal priority, 145 and 144 s below it. The package's temperature did not differ beyond
    the other load's: median 58 and 64 C against 62 and 64, highest 67 and 72 against 73 and 72.
- **A slot is a file** created with `O_EXCL`, holding the pid, label, start time and the workers
  granted; waiters queue first come, first served. A holder whose process is gone, one older than
  six hours (a reused pid), and a file never finished being written are reaped by the next run to
  look. `tests/integration/test_ledger_integration.py` proves the two that need real processes: six
  children racing for two slots get exactly two, and a killed holder's slot is taken over.
- **A run never starts without a slot** (`"wait"`, the default): no timeout, and a state directory
  that cannot be read or written is said and tried again. It says why it waits, then every 20 s who
  holds the workers and how many are queued ahead, or, for such a directory, that it cannot be
  written, with its path: a sandboxed agent was told only "unavailable" and waited until it gave up.
  It still waits (2026-12-31), the default being the user's.
  - [DECISION: the default since 2026-12-28, the user's choice: "Wait by default: your heat limit
    always holds". It reverses "the ledger is advisory", under which a run past 1800 s, or one with
    a broken ledger, started anyway. The number of workers is the limit on the machine's heat, and
    the run that skipped it did so when the machine was fullest: queues passed 1800 s on the night
    of 2026-12-27. The price is that a ledger that breaks holds every run until somebody reads the
    line.]
  - One way to wait for good: a run that holds a slot starts another with `REPO_TASKS_LEDGER_HELD`
    taken out of its environment and the ledger left on, on a full budget.
- **Running anyway is asked for**: `[ledger] on-timeout = "run"` in `repo-tasks.toml`, or
  `REPO_TASKS_LEDGER_ON_TIMEOUT=run`. A run that waits past `REPO_TASKS_LEDGER_TIMEOUT` (1800 s)
  says so and runs, and a directory that cannot be used lets it run at once.
- **Stopping is asked for**: `"fail"` (the same key and variable) ends such a run with exit code 3,
  an unusable directory included. The source repo did this, which suits a game with an agent to
  tell; a family gate that fails for waiting fails for a reason that is not about the code.
- **Tested without sleeping and without the home**: the directory, clock, liveness probe, machine
  facts and environment are parameters (`Ledger(...)`), so the unit tier steps a clock and reads
  nothing real. The unit tier's `isolated_home` fixture used to set only `HOME`, which `Path.home()`
  ignores on Windows (it reads `USERPROFILE`); it sets both now, and clears `XDG_*` and the ledger's
  switches, so a test cannot reach the developer's real state directory.

**Handing over from another limiter is briefly two limits**, since the two cannot see each other.
Set the `capacity` first, then move every checkout at once: until each one has, a run on the old
limiter and a run on this one may together pass either limit.

Where it differs from the game repo's limiter: a run waits with no timeout unless the repo says
otherwise; there is no separate count of slots beside the workers; and the type checkers' own
threads are not counted. The `BASE_BRANCH = "main"` constant was not ported either: `test.related`
detects the base, reading the declared trunk first.

## Full speed on Windows

`src/repo_tasks_pytest/full_speed.py` switches Windows' power throttling (EcoQoS) off for the
process that calls it. Windows takes a process without a visible window for background work and
keeps it on the efficiency cores, and every run an agent starts is one: on a processor with 6
performance and 8 efficiency cores, every test run of every repo stayed on the slow ones
(2026-12-25, a game repo). It sits beside the ledger's limits because it is the other half of the
same question, how much of the machine a run takes, and it is independent of the ledger.

- **Who asks**, where it is turned on: every pytest process of an environment with repo-tasks,
  through the plugin, the controller and each xdist worker, before the conftests load; and
  `ledger.slot`, for a repo's own heavy task. A child does not take the setting over (read back from
  a child, 2026-12-25), which is why it is asked in each process and not once by `inv`.
- **Who does not**: a process a test or a heavy task starts itself, unless it calls
  `run_at_full_speed`; and the steps that are not Python (ruff, the type checkers, `node --test`),
  which could only be reached from outside, process by process, with those they start in turn.
- [DECISION: off unless asked for, ledger or not: `[test] full-speed = true` in `repo-tasks.toml`,
  or `REPO_TASKS_FULL_SPEED=1`; the variable, set either way, wins. repo-tasks is a tool others
  depend on, so what Windows does by itself stays the default and the departure is opt-in; it can
  also run a machine warmer. Somebody who wants it in every project sets the variable in their own
  environment.]
- **Never a reason for a run to fail**: a refused call, or one that raises, is said once and the run
  goes on.
- **The priority is a different thing.** The switch leaves it alone (the priority class read the
  same before and after the call), and the budget of workers is the same.
- **What it gains depends on where the tests spend their time.** 2026-12-25, two other projects,
  three runs each way in turns on a busy machine: tests that run inside the pytest process went from
  a median of 55 s to 19 s (1,733 tests) and from 58 s to 21 s (1,210 tests); 188 tests that spend
  their time in child processes showed no gain.
- **Heat.** The efficiency cores draw less, so the switch can run a machine warmer. 2026-12-26, one
  worker beside other sessions, four runs each way: the package temperature followed the other load
  more than the switch, above 70 °C with it off too. With 7 or 8 workers out and a switch on, the
  package was above 70 °C 89% of the time (median 80, max 91), with no run of the same load with it
  off to compare. The runs: `plans/2026-12-25-test-runs-on-the-fast-cores.md`, "Heat".

## Measured

**This repo's own suite**, 2026-12-21 on Windows, serial (no xdist here), a one-line change in each
module, the selected files run alone against the whole tier (38 files, **26.9 s**):

| change                                  | selected | seconds | at depth 1 / 2 |
| --------------------------------------- | -------- | ------- | -------------- |
| `src/repo_tasks/nextsteps.py`           | 36 of 38 | 20.0    | 1 / 23         |
| `src/repo_tasks/ledger.py`              | 36 of 38 | 19.5    | 3 / 4          |
| `src/repo_tasks/related.py`             | 36 of 38 | 19.1    |                |
| `src/repo_tasks/projects.py`            | 36 of 38 | 19.7    | 7 / 25         |
| `src/repo_tasks/version.py`             | 36 of 38 | 19.2    |                |
| `src/repo_tasks/docker.py`              | 36 of 38 | 20.1    | 2 / 36         |
| `src/repo_tasks/runner.py`              | 36 of 38 | 20.2    |                |
| `src/repo_tasks/configs/ruff-base.toml` | 5 of 38  | 4.2     |                |
| `README.md`                             | 3 of 38  | 6.7     |                |
| `tests/unit/test_nextsteps.py` (a test) | 1 of 38  | 2.2     |                |

Any change under `src/` selects 36 of 38, saving about a quarter of the run, which is the hub in the
pitfall above measured: `repo_tasks/__init__.py` imports every module, so every test that imports
the package is reached by a change to any of them. What the selector buys here is the three bottom
rows (a test, a data file, a doc), not a source edit. The last column is what `select(depth=)` would
select if the walk were bounded; it is not exposed as a flag, because a bound is the silent miss
this slice exists to remove. `inv test.related --base HEAD --verify` on a one-line change to
`nextsteps.py` ran the 36 selected files in 18.2 s and the other 2 in 7.7 s (28.8 s in all, the full
tier plus start-up), and said `verify: ok`.

**A game repo's real commits**, 274 unit test files, read-only: this selector and that repo's own,
loaded from its file, over three commits' file lists. Nothing of the game's was run.

| commit                                  | this selector                       | the game's own | both | only this | only the game's |
| --------------------------------------- | ----------------------------------- | -------------- | ---- | --------- | --------------- |
| a 2-file change in one rendering module | 120                                 | 86             | 55   | 65        | 31              |
| 8 files: 3 source, 5 images             | every test (an unmentioned image)   | 86             | 86   | 188       | 0               |
| a 19-file rendering refactor            | 125 (6 more files outside the tier) | 101            | 75   | 50        | 26              |

The two columns differ in two designed places and one found one. The game bounds its walk at three
hops and this one does not: every "only this" test in the first and third rows is reached by a four-
or five-hop chain (65 and 50). The game also adds every unit test that imports anything in the
changed package, and a smoke test, which are its own rules: every "only the game's" test is one of
those (30 + 1 and 25 + 1). The found one was that the first run of this selector missed 11 more, the
chains through the game's root `tasks/` package, which is why the graph now covers the whole repo.
The middle row is the safe direction and the cost of having no couplings: the game's own table says
which unit tests an image feeds, and this selector, with nothing to say so, runs them all.

## Deliberately not in this slice

- **Inert globs**: a docs-only change in a repo whose tests never name the file runs everything in
  `safe`. A coupling places it.
- **Fixtures past one hop**: what a conftest's imports import in turn is not tied to the fixture's
  users, nor an autouse fixture nothing asks for by name. In `safe`, nor is what a fixture that
  another fixture asks for brings from a different conftest.
- **Every unit test of a changed module's package**, which the game repo's selector picked and then
  dropped: over twenty merges it added 197 test files, and no later commit fixed a breakage in one
  of them. History cannot show a failure it caught on a branch before the merge; a coupling adds
  them back where a repo wants that.
- **Docker tiers**: not selected unless `[test] tiers` names their folder (see
  [`test-tiers.md`](test-tiers.md)).

The selector was written from a game repo's existing implementation, not from scratch; what was left
behind there is its project-specific coupling tables and its hardcoded `main`. Its three-hop bound
and its package-level rule were choices of a 5,000-test game: the first is now `[test.depth]`, the
second is left to couplings (above), and the table under "Measured" says where they differ from this
selector.
