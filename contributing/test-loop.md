# The test loop: three sizes of run, and keeping them small

For a repo where several sessions work at once and the whole suite after every change costs more
than it finds. How selection works is [`related-tests.md`](related-tests.md); this is when to run
how much.

## Three sizes of run

| **When**                | **Command**                                       | **What it may miss**                                        |
| ----------------------- | ------------------------------------------------- | ----------------------------------------------------------- |
| **Working on a branch** | `inv test.related --scope branch`                 | what only imports or mentions the change: found at merge    |
| **Merging a branch**    | `inv quality.related --scope merge --base <base>` | what imports beyond the declared depth: found before a push |
| **Before a push**       | `inv quality.check`, then any other tier          | nothing the tests cover                                     |

- **Each size runs once, at its own step.** A full run between a merge and a push repeats what the
  next step runs anyway. The price of waiting is that a break found at the push takes longer to
  trace.
- **A narrowed run says what it left**, on every run: `left to the merge:`,
  `left to the full gate:`, `heavy skipped`. Read them; a later step is what covers them, so that
  step cannot be skipped.
- **A red merge is answered by the failing test, run alone** (`pytest <file>::<test>`), then its
  fix, not by the whole tier again.
- **`<base>` is what the merge goes into.** On the branch, merge the base in first, or the diff
  holds other people's files as this branch's own. After the merge commit, on the base branch
  itself, the base is the commit before it, such as `origin/main`.
- `quality.check` runs the unit tier. A repo with `test.integration` or other tiers runs them before
  a push too.

A repo that wants none of this changes nothing: `safe`, the default scope, runs every test for any
change it cannot attribute.

## What makes a selection grow back into the whole suite

It happens one import at a time, and nothing fails when it does.

| **Cause**                                    | **What shows it**                         | **Answer**                                                        |
| -------------------------------------------- | ----------------------------------------- | ----------------------------------------------------------------- |
| **A module everything imports**              | `imports.report`: "Most imported"         | split it, so the part most need is small and changes rarely       |
| **A cycle**                                  | "Import cycles"                           | break it: the whole group is selected as one                      |
| **A package `__init__` that imports it all** | "selected" far above "reaching it"        | import from the submodule, keep `__init__` empty                  |
| **A file that keeps getting longer**         | "Largest modules"                         | split it by what changes together                                 |
| **A shared config or a `conftest.py`**       | `every test (N), not a selection: <file>` | keep shared fixtures few; `[test] full-run-only` in narrow scopes |
| **A coupling declared too broadly**          | `wide: N test files for one cause`        | narrow its `changed` or `tests` globs                             |
| **A test that mentions a common file name**  | `--explain`: `text mention of`            | narrow scope `branch` ignores mentions; rename, or accept         |
| **Expensive tests reached by import alone**  | the run's time                            | list them in `[test] heavy`                                       |

**Fix the code before the declaration** when both would do. A smaller module makes every later
change cheaper; a narrower rule only hides the cost.

**A miss is a coupling to add, not a reason to run everything.** When a later step fails a test an
earlier one did not select, declare what couples them in `[[test.couplings]]`.

## What to read, and when

- **After each merge**, the lines the run printed:
  - the first line, `N of M test files, for K changed files`, or the file that forced every test;
  - `wide:` lines, which need `[test] wide-cause = <number>` declared, else none print;
  - `unattributed`: `--explain` names the files no rule reaches.
- **The slowest tests and files**, where `[test] slowest = true` is declared: a test always near the
  top is the next one to make cheaper.
- **After each batch of work**, `inv imports.report --write <doc>` and `git diff` that doc: the
  median and maximum selected, new cycles, what grew. The worst change is taken before the next
  batch.
- **Rules worth keeping** become import-linter contracts ([`imports.md`](imports.md)), so they are
  checked and not remembered.

## Sharing the machine

With several sessions on one box, switch the worker limit on
([`related-tests.md`](related-tests.md#the-capacity-ledger-several-sessions-one-machine)): a
narrowed selection run five times at once is still five runs.
