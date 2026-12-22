# The import graph: what is reported, and what is enforced

A test selection is only as narrow as the import graph lets it be
([`related-tests.md`](related-tests.md)). A module everything imports, or a cycle, turns a one-file
change into the whole suite, and it happens one import at a time. Two tasks cover it, and they are
separate on purpose:

- **`inv imports.report`** measures. It judges nothing and needs no declaration.
- **`inv quality.imports-check`** enforces the rules a repo wrote down, with
  [import-linter](https://import-linter.readthedocs.io/). It is a step of `quality.check`.

## The report

Fan-in and fan-out, cycles, the modules most tests reach, how many test files a change to each
module selects (with the heavy ones skipped), and the largest modules with their longest class and
function. It also gives what each module imports transitively, the folders a cycle spans, how many
edges are lazy or type-only, and how many modules select 250 test files or more and 20 or fewer.
`--write <doc>` rewrites the block between `<!-- imports-report:start -->` and
`<!-- imports-report:end -->`, so growth shows in `git log` of that file.

- It reads with `ast` and runs nothing, so it works on a tree that does not import. `--timing` is
  the exception: it times a fresh interpreter importing each module that pulls in the most.
- An edge is an import that runs, including one inside a function. An import under `TYPE_CHECKING`
  is left out: it costs nothing and couples nothing at runtime.
- `from a import b` is an edge to `a.b` alone where that is a module. The package's `__init__` runs
  too, but counting it makes every package a hub and a cycle.
- **The two test counts differ on purpose.** "Test files reaching it" follows the edges above. "Test
  files selected" is what `test.related` would run, which also follows type-only imports and the
  packages' `__init__` files, and applies the declared scope, couplings and heavy list. A wide gap
  between the two points at an `__init__` that imports everything.
- A written block is left alone when only the markdown formatter's layout differs, so `--write` can
  be run after every batch of work without producing noise.

`--write` is run by hand or by whoever closes a batch of work, never by the gate: it is a
measurement, and a gate that rewrote it would put a diff in every commit.

## The rules

Contracts live where import-linter reads them: `[tool.importlinter]` in `pyproject.toml`, an
`.importlinter` file or `setup.cfg`. A repo that declares none sees no change.

```toml
[tool.importlinter]
root_package = "game"
exclude_type_checking_imports = true

[[tool.importlinter.contracts]]
name = "layers"
type = "layers"
layers = ["game.ui", "game.rules", "game.data"]
ignored_imports = [
  "game.data.save -> game.ui.messages", # until the messages move down
]
```

**The list of what is tolerated can only shrink.** `ignored_imports` holds today's violations, and
an entry that no longer matches any import fails the run (`unmatched_ignored_imports_alerting`
defaults to `error`), so a fixed violation must be deleted from the list. A new violation is not in
the list, so it fails too. Probed on 2026-12-22.

Other points the task settles:

- `lint-imports` runs as its own process. Called in-process it silences logging for everything after
  it, because it configures logging with `dictConfig`, which disables existing loggers.
- It runs with `--no-cache`, so the gate writes nothing into the tree.
- import-linter is **not** in the `repo-tasks-quality` manifest. Only a repo that writes contracts
  needs it, and that repo adds it to its own dev group; the task says so when it is missing.

## Why import-linter and not an `ast` check of our own

The report already builds a graph, so a layer check on top of it would be about sixty lines, and one
consumer had written exactly that. import-linter won because it is maintained, has the contract
kinds a hand-rolled table grows into (layers, forbidden, independence, acyclic siblings, protected),
handles `TYPE_CHECKING` and the shrink-only list itself, and was already in use in the family.

What it costs, and what would reopen the choice:

- **No level per module below a layered package.** A layer cannot contain another layer, so
  "`game.map.plan` sits lower than the rest of `game.map`" has to list `game.map`'s other modules
  one by one.
- **It reads importable packages only.** A folder of scripts with no `__init__.py` is outside it.
- It does not tell a lazy import from a top-level one.

A repo that needs one of these keeps its own test for that rule.

[DECISION: 2026-12-22, one tool for the rules and `ast` for the measurement, chosen over writing
both on the `ast` graph.]
