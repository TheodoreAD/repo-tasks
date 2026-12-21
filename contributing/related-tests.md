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
  `main`, `master`, `origin/main`, `origin/master`, the branch's upstream — never `main` assumed),
  plus the working tree and untracked files; or `--staged`, the index against HEAD. Read through git
  with `--no-renames`, so a rename arrives as an old path that is gone and a new one.
- **Mapping**, each recorded with its reason: the test file itself changed; the transitive import
  closure over `src/` and `tests/`, read with `ast` and never imported, at any depth; the
  `test_<stem>.py` name (`__init__.py` to `test_init.py`, the convention `test.untested-modules`
  enforces). A changed file none of those reach is looked up in the tests' text by path or file
  name, so a test that reads `README.md` or `dprint.json` is its test.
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

## The rule: unattributable means everything, never ignore

A selector that selects too little is a silent pass: the gate goes green on a change whose breaking
test was never run, and nothing says so. That is the one failure that matters here, so every rule
errs toward more tests, and a change the selector cannot place runs the whole tier and names the
file. The cases:

| file                                                         | why it cannot be attributed                       |
| ------------------------------------------------------------ | ------------------------------------------------- |
| `pyproject.toml`, `uv.lock`, `pytest.ini`, `tox.ini`         | the configuration every test runs under           |
| any `conftest.py`                                            | fixtures any test may take, with no import to see |
| a deleted or renamed Python file that is not a test          | what imported it can no longer be followed        |
| a Python file under `src/` or `tests/` that does not parse   | an import graph with a hole in it proves nothing  |
| a non-Python file (or Python outside those) no test mentions | nothing connects it to any test                   |
| a Python helper in the unit tier that no test imports        | pytest may load it by name (`pytest_plugins`, -p) |

[DECISION: **a change in another tier's directory is listed, not run and not a fallback.** A changed
file under `tests/` but outside `tests/unit` (the integration tier's tests and helpers, and a
`conftest.py` there, which pytest applies only at or below its own directory) can alter nothing the
unit tier runs, so it selects nothing and says so under `outside the unit tier:` and in the summary
line, rather than hiding in `unattributed` or running the whole tier. The Docker tiers have their
own commands. A `conftest.py` at or above the tier, and one anywhere outside `tests/`, still falls
back: placing those is what slice 1 had no way to do, and the safe answer is every test. A Python
helper inside the tier that nothing imports does fall back, as the port design says, since pytest
can load it by name; a `src/` module nothing imports does not, and is `unattributed`.]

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

- `--explain` always prints `unattributed:` and `beyond depth:`.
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

## Deliberately not in this slice

- **A capacity ledger**: a machine-wide limit on concurrent heavy runs, for a box shared by several
  sessions. State would live under `$XDG_STATE_HOME`, not a temp directory.
- **Configuration**: no `.repo-tasks/` override directory exists yet, so there are no couplings (a
  glob mapped to tests), no inert globs (so a docs-only change in a repo whose tests never name the
  file runs everything), and no per-repo depth. They arrive with that directory; the only
  configuration the selector reads today is the heavy list, from `repo-tasks.toml`.
- **Docker tiers and a smoke subset**: the integration tier needs a daemon and is out of the unit
  gate by design (see [`test-tiers.md`](test-tiers.md)).

The selector was written from a game repo's existing implementation, not from scratch; what was left
behind there is its project-specific coupling tables, its hardcoded `main` and its machine-wide
ledger.
