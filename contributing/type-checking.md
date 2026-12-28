# Why type checking is configured the way it is

pyrefly is the one type checker. [`type-checker-selection.md`](type-checker-selection.md) has the
measurements behind the choice and why not ty. The shipped `pyrefly-base.toml` carries each
setting's reason as a comment; this file has the shape, what was rejected, and the traps that only
showed up by hitting them.

## One shipped file, one owned

- `configs.pull` writes `.repo-tasks/pyrefly-base.toml` byte-identical in every repo: preset
  `strict`, `min-severity = "warn"` so a warning fails the run, an `[errors]` table, the tests tier,
  a `required-version` pin. The repo's own `pyrefly.toml` is written only where it is absent,
  `extends` the base and is never rewritten: it carries the repo's trees, its Python floor and any
  kind it lowers locally.
- **A path in the base is relative to the base**, so the tests tier is `../tests/**` and the base
  sits exactly one level below the repo. A repo that declares its own `[[sub-config]]` replaces the
  base's list, losing the tests tier. Both fail silently, so `typecheck.check-config` (run first by
  `quality.type-check`) and `inv doctor` report them, along with a `python-version` that disagrees
  with `requires-python`, which pyrefly never reads. See [`config-layering.md`](config-layering.md).
- **Suppressions are `# pyrefly: ignore[kind]`**, at the one site, with the reason. A warning that
  is structural rather than a defect is suppressed there, never by lowering the kind for everyone.
- **What pyrefly 1.5.3 cannot enforce** is pinned as strict xfails in
  `tests/unit/test_pyrefly_profile.py` (unused functions and classes, import cycles, property type
  mismatch, `sys.platform` narrowing, untyped installed libraries), so the release that closes one
  turns the test red.
- **`verify-types`** is `pyrefly coverage check --public-only` per package under `src/`: a report,
  never a gate step.
- **Platform-specific code goes inside a positive guard.** pyrefly checks one platform per run, and
  the seeded file pins `python-platform = "linux"` so a Windows laptop and Linux CI answer alike.
  `if sys.platform == "win32":` with the `winreg` or `windll` use inside it is understood. An early
  `return` or `raise` on `!=`, an `assert`, and the `else` after an early return are not (measured
  on 1.5.3 and 1.6.0-dev.4), and each reports `missing-attribute`. A module that is Windows-only
  throughout can instead carry `# pyrefly: ignore-errors[missing-attribute]` at its top.

## Traps met moving repos to pyrefly

- **`tests/` that is not a package** imports `conftest` and sibling test modules by bare name, which
  pytest allows and pyrefly reports as `missing-import`. Name those folders in the repo's own
  `search-path`.
- **`type(model).<attribute>` where `model` is a type parameter** loses the class's attributes.
  `model.__class__` keeps them.
- **A tree with its own rule tier** is a `[[sub-config]]` in the repo's `pyrefly.toml`, restating
  the `tests/**` tier.
- **A test calling a function that ignores its context with `None`** is a type error once
  `c: Context` is annotated. They are real findings.

## Strictness is tiered by what the code is, not relaxed globally

1. **`src/` and `tasks/`**: every kind stays on; the code is annotated to satisfy it.
2. **`tests/`**: every kind that finds a _bug_ in a test stays on (unused imports and variables,
   redundant casts and conditions, a misused `TypedDict`). Off are the ones that only measure
   annotation discipline or police API conventions tests violate on purpose.
3. **Fixture projects under `tests/`** are checked under the tests tier.

Annotating built-in fixtures (`monkeypatch: pytest.MonkeyPatch`, `tmp_path: Path`) stays encouraged,
not required.

The lesson from the first cleanup, 2026-08-25: reach for annotations before reaching for a rule
level. Most noise was task code that never annotated `c: Context`. For a file the code reads, use a
`TypedDict` per shape with one `cast` at the loader.

## `invoke-stubs`, and why it is a separate distribution

invoke's own typing erases a `@task` function's type
(`def task(*args: Any, **kwargs: Any) -> Callable`) and does not re-export its public names in the
`import X as X` form.

[DECISION: the fix ships as [`invoke-stubs`](https://github.com/TheodoreAD/invoke-stubs), a PEP 561
_partial_ stub distribution (`py.typed` containing `partial`), not via a stub path, which would
force every consumer onto `from invoke.tasks import task`. typeshed's `types-invoke` was retired
when invoke went inline, so the name was free. That repo's `contributing/stub-decisions.md` carries
what it declares and why.]

[DECISION: `invoke-stubs` is its own repo, git-sourced in the `repo-tasks-quality` group — the same
shape consumers already use for `repo-tasks` itself — rather than a subdirectory here or a PyPI
release. Keeps `repo-tasks` single-purpose; a push to that repo's `main` is a release, so its
`version` bumps on every stub change. `ensure_deps` splices the entry into consumers unchanged
(`_bare_name` reads `invoke-stubs` off the `@ git+` spec) — with one exception: never into
`invoke-stubs`' own repository, which would be told to depend on its own published build. See
`configs._self_referential_dep`.]

From 0.4.1 it types `MockContext.run` and `sudo` as the `Mock` they are at runtime, so asserting on
them needs no suppression.

## Why `tests/` is a package

[DECISION: **taken, 2026-09-04, by the user: follow pytest's canonical shape.** `tests/` and each
tier carry `__init__.py`, and the shipped `ruff.toml` carries the `banned-api` guard that goes with
it. pytest "highly recommends" packaging tests under the `prepend` import mode this family uses, and
it removes the unique-basename requirement outright: two same-named test files in different tiers
are otherwise a collection error.]

[DECISION: **the second import route is guarded, not accepted.** With the repo root on the search
path, `from src.<pkg> import ...` resolves too, and `import src.repo_tasks.version` and
`import repo_tasks.version` yield **different module objects with separate state** at runtime.
ruff's `flake8-tidy-imports` `banned-api` entry for `src` closes it. The ban's message names no
package, since the file ships byte-identical to every consumer; in a repo with no `src/` the rule is
inert.]

pytest documents three layouts:

| **Option**                      | **Shared test helper**        | **Unique basenames** |
| ------------------------------- | ----------------------------- | -------------------- |
| **`prepend`, no `__init__.py`** | bare `import conftest` only   | required             |
| **`prepend` + `__init__.py`**   | `from tests.helpers import …` | not needed           |
| **`importlib`**                 | impossible by design          | not needed           |

`prepend` is the default and stays that way, per pytest's own
[import modes](https://docs.pytest.org/en/stable/explanation/pythonpath.html) page. Of 14 well-known
projects checked 2026-08-30 (a convenience sample, so not a rate), 13 leave the import mode unset
and both layouts are common.

[PITFALL: **a helper's shape is a property of the repo it lives in.** Two repos solving "shared test
world" differently is not evidence that either could adopt the other's solution.]

## Rejected

- **A committed baseline of known findings.** It would freeze thousands of diagnostics per repo as a
  file needing regeneration whenever unrelated code moved, and hide that the fix was a few hundred
  annotations.
- **`explicit-any-use`** for untyped values: 75 findings against 0 wanted, so the profile uses
  `explicit-any` and `no-any-return`.

## Rolling this out to a consumer

A generator has two gates and only its e2e tests the second: `scaffoldapy`'s own
`inv quality.precommit` says nothing about the repos it generates, which pull the shipped config at
generation time. Any "consumers verified" claim has to name which gate it ran. See
[`consumer-sweep.md`](consumer-sweep.md), which owns that procedure and the pitfalls around it.
