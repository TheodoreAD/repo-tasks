# The task list: `inv help`, and what a bare `inv` shows

What `inv help` is, why it exists beside invoke's own `inv -l`, what it cannot change, and the
choices that were weighed. The decision record is here; the page a person reads is
[`which-command.md`](which-command.md).

## What it replaces

Measured 2026-12-21 by walking six consumers: `inv -l` printed 230 to 435 lines, every task of every
collection in one flat list, each summary cut at a fixed width in the middle of a sentence. Nothing
marked the few commands that matter, `configure` sat unnamespaced at the top, and
`inv --help
quality.check` printed a 24-line docstring ending `Options: none`. A task with no
docstring showed a blank where a reader needed to be told so.

`inv help` prints the daily commands first, each with one whole sentence, then the other areas (a
namespace and the tasks in it) with a count. Everything below is derived from the namespace that was
loaded and its docstrings; there is no second list to keep in step.

| command                     | prints                                                                      |
| --------------------------- | --------------------------------------------------------------------------- |
| `inv help`                  | the daily commands, the areas with a count, and three lines of pointers     |
| `inv help --all`            | the daily commands, then every task grouped by area                         |
| `inv help -t quality`       | one area: what it is for, and each task in it                               |
| `inv help -t quality.check` | one task: its first paragraph, its options, what it needs beyond a checkout |
| `inv help --json`           | the same as JSON (`daily`, `areas`, `tasks`; a task adds `options`)         |

## Decisions

[DECISION: **the name is `help`.** The skill's rule 2 applies: where a CLI convention owns a name it
is kept, and `make help`, `just --help`, `cargo help` and `git help` are the one reading of it. It
does not collide with invoke's `--help` (a flag, not a task) or with any task here. `tasks` was the
other candidate and was dropped because `inv tasks` reads as a noun that lists nothing in
particular, and `daily` because it names one view and not the command. A task and not a flag, so a
consumer that hand-builds its root `Collection` publishes it by naming it in the constructor, the
way it names `doctor` and `configure`:
`Collection(configure.configure, doctor.doctor, tasklist.show)`.]

[DECISION: **a summary is the first complete sentence of a docstring, wrapped and never cut.**
invoke's `helpline` takes the first line, which is a fragment whenever the docstring wraps. The
sentence is read from the first paragraph with the full stop inside a backtick span, after `e.g.`
and before a lowercase word skipped. A paragraph with no full stop is shown whole. A task or area
with no docstring shows `[no description]` (tox's placeholder), because the gap is a fact a reader
needs and the file is the wrong place to learn it.]

[DECISION: **a ceiling on the sentence, in a test.** Wrapping means a long sentence is never wrong,
but at 80 columns 180 characters is four lines of a list that exists to be scanned.
`tests/unit/test_tasklist.py` fails a shipped task or area whose first sentence passes 180
characters or is missing. 2026-12-21: 100 tasks, median 96, 24 first sentences over 160 and the
longest 360; the 18 worst were split in two at a natural boundary with the rest of the text
unchanged, plus the first sentence of two area descriptions (`configs`, `repo-tasks`), and the
longest left is 177. Not every docstring was rewritten.]

[DECISION: **the daily commands are a constant in `tasklist.py`**, in the order they are run:
`quality.related` (the narrowed gate while working), `quality.precommit` (before a commit),
`quality.check` (what CI runs, writing nothing), `test.unit`, `doctor` (first when one of them
misbehaves). A marker on each task (a `@daily` beside `@requires`) was the alternative and would let
a consumer's own tasks be daily too, but it spreads one list over the modules that must agree on it,
and a constant is one reading. A name a namespace lacks is skipped, so a consumer that wired no
`test` is listed without it, and a test fails if one of the five stops existing here. `configure`
runs once and `configs.pull` weekly, so neither is daily.]

[DECISION: **the namespace is found by walking the stack to the running `Executor`.** invoke hands a
task a `Context` that leads nowhere, and `Program.collection` is not reachable from it. A
registration call, as `docs.register_root` is, would need a consumer to remember a second line, and
one that forgot would have this package's tasks described as its own with nothing saying so. The
walk needs no wiring past naming the task, and `tests/unit/test_tasklist.py` runs a real
`invoke.Program` over a hand-built namespace, so an invoke release that changes who calls a task
fails there and not in a consumer.]

[DECISION: **widths come from the terminal, between 50 and 100 columns, and bold is only for a
terminal.** `COLUMNS` is honoured through `shutil.get_terminal_size`, 80 when nothing says. A
heading is bold only on a tty that is not `TERM=dumb` and with `NO_COLOR` unset or empty
([no-color.org](https://no-color.org)); a pipe, a file and a CI log are plain.]

## A bare `inv`

`help` is the root collection's default task, so `inv` with no arguments prints its short form: the
daily commands, the areas with a count, and `inv help --all` for the rest. 2026-12-21, invoke 3.0.3:
a bare `inv` here goes from invoke's own "Usage: inv[oke] [--core-opts] task1 ..." screen and its
core-options table, which says nothing about this repo's tasks, to 53 lines naming the five commands
that matter; in a hand-built consumer-shaped namespace it is 35.

[DECISION: **invoke's own mechanism, `@task(default=True)`, and nothing else.** Read in `program.py`
and `executor.py`: `Program.parse_cleanup` skips its "no tasks given, print global help" fallback
when `collection.default` is set, and `Executor.normalize` substitutes that default when no task was
named. `Collection.add_task` reads `task.is_default`, so a root
`Collection(configure.configure,
doctor.doctor, tasklist.show)` built by hand gets the same bare
`inv` as this package's `ns` with no second line. `inv -l` ends "Default task: help" as a result,
which is true. The explicit flag `inv --help` still prints invoke's own core help, since only a bare
invocation is substituted.]

[PITFALL: **a consumer that already has a default task of its own cannot list `help`.** invoke
allows one default per collection and raises `'help' cannot be the default because 'x' already is!`
at import, in the consumer's `tasks.py`. That is the loud answer to a choice only that repo can
make, and `tests/unit/test_tasklist.py` pins it, so it is not a thing to work around here: the
consumer either drops its default or does not list `help`, and keeps invoke's own bare screen, which
the same test file also pins. [UNVERIFIED: whether any consumer declares a root default today; no
consumer checkout was opened for this.]]

[PITFALL: **a bare `inv` with no `tasks.py` is still invoke's.**
`Can't find any collection named
'tasks'!` is printed by `Program.load_collection` before any task
exists, outside a project. Nothing in this package runs there, and a global tool cannot add a
default to a collection that was never loaded.]

## What it cannot change

[PITFALL: **`inv help quality.check` is not possible, and `inv help -t quality.check` is the form.**
invoke consumes a positional argument only while that argument has no default, and a positional
without one is _required_: a task that took the topic positionally would answer a bare `inv help`
with "'help' did not receive required positional arguments", and one that gave it a default would
never consume it and answer `inv help quality.check` with "No idea what 'quality.check' is!". Both
were run on invoke 3.0.3. A flag costs two characters and leaves the bare command working. Making it
optional would take a `Parser` subclass, which is a fork.]

**invoke's own text stays.** `inv -l`, `inv --help <task>` ("Options: none" included), a mistyped
task name with no suggestion, and `Can't find any collection named 'tasks'!` outside a project are
`Program`'s, and a task cannot reach any of them. `inv help -t <name>` is the answer for the first
two and suggests the closest names for a mistyped argument. Nothing here patches `Program`.
