# The JavaScript half of the gate

[DECISION: **Biome for format and lint, `tsc --checkJs` for types, over roots a repo declares.** The
user, 2026-12-21, on moving a consumer's own JavaScript gate here: "add the js quality stuff as
proposed". The code is `javascript.py`; this file is why it is shaped that way.]

## Why it exists

`power-user-linux-setup` keeps 23 JavaScript files (Herdr mods, plain `.js` loaded by the app with
no build step) and gated them with its own `tasks/js.py`, wired into `quality.fix`, `quality.check`
and `quality.precommit` by a function that appended to each task's `pre` list. That is the shape of
every step in `quality.py`, and a second repo with JavaScript would have copied it. The family's
rule is that what a repo does repeatedly and identically lives here, so the gate moved and the
consumer kept only what is specific to it (`js.pull-types`, which copies Herdr's own type files).

## What a repo declares

```toml
# repo-tasks.toml
[javascript]
roots = ["config/herdr-app"]
```

[DECISION: **roots are declared, not found.** A scan for `package.json` finds the one inside a
vendored upstream tree, a test fixture or a docs theme, and puts a repo's gate in charge of code it
does not own. `[typecheck] unchecked` is a declaration for the same reason, and
[`consumer-sweep.md`](consumer-sweep.md) records three derived lists that each assumed a path shape
some consumer lacked.]

A root is a folder with its own `package.json`, `package-lock.json`, `biome.json` and any
`tsconfig*.json`. This module shares the discovery, how the tools are run and the messages when one
is missing. What a root checks stays the root's business, which is why `tsc` runs once per
`tsconfig*.json` rather than from a list here: the first consumer has a lenient pass for code that
is not annotated yet and a strict one (`noImplicitAny`) for the files that are, and the list of
strict files is the consumer's to grow.

## Why these two tools

- **Biome** formats and lints in one binary with one config file. The alternative, ESLint plus
  Prettier, is two tools with an ordering problem between them and a plugin tree that has to be
  pinned and kept in step; nothing a mod needs is in it. dprint, which formats this family's JSON,
  Markdown, TOML and YAML, does not lint JavaScript.
- **`tsc --checkJs`** types JSDoc without changing the files, so what Herdr loads is what is
  checked. Moving to TypeScript would put a build step between the source and an app that reads
  `.js`; the first consumer weighed it and stayed (2026-12-21). Measured there on first contact: 737
  errors with `noImplicitAny` on, 654 of them parameters with no type (`TS7006`) and 20 destructured
  ones (`TS7031`); with it off, 26 errors, all real. That gap is what the second `tsconfig` is for:
  annotate a file, then move it to the strict pass.

[PITFALL: **a check that cannot fail looks the same as one that passes.** `js_check` was run against
a deliberately bad file and exited 1 at Biome, then against the real tree and exited 0 through Biome
and both `tsc` passes. Both runs are the evidence, not the second alone.]

## Where the tools live

Per root, in its own `node_modules/`, from its lockfile, installed by `javascript.install`
(`npm ci --ignore-scripts --no-audit --no-fund`) and never globally. `npm ci` rather than
`npm install` is the JavaScript counterpart of `venv.sync`'s `--locked`: the lockfile decides, and a
`package.json` it disagrees with is an error, not a quiet upgrade
([`task-module-conventions.md`](task-module-conventions.md)). `--ignore-scripts` because neither
tool needs an install script, and a package that asks for one is a reason to look first.

The steps run `npx --no-install`, so a missing tool is an error and never a silent download of
whatever the registry serves today. `require_tool` is not used: it maps a missing binary to a Python
distribution in the dev group, and these are npm packages in a folder. `javascript._require_tools`
does the same job in the same way — stop, name the command that fixes it — and only inside the loop
over declared roots, so a repo with none never needs Node.

`dev_env.setup` calls `javascript.install`, which no-ops with no roots. That makes a fresh clone's
first command the only one that needs the network for JavaScript, as `uv sync` is for Python.

## What is shared and what is not

`biome-base.json` ships through `configs.pull` into `.repo-tasks/`, like the ruff, dprint and
pyrefly bases: indent, line width, quote style, semicolons, trailing commas and
`"preset": "recommended"`. A root's own `biome.json` extends it
(`"extends":
["../../.repo-tasks/biome-base.json"]`, an array, relative to the file, which Biome
resolves; a pull writes that stub where the file is absent, and `inv configs.migrate` points an old
one at the new path) and owns what differs: `root`, `files.includes`, and any rule it turns off.
Nothing per-repo goes in the shipped file, by the same rule as every other config here.

[DECISION: **it is pulled only into a repo that declares a root.** `v0.11.0` shipped it to every
consumer, as `pyrefly-base.toml` is, and the user objected the same day: "other repos shouldn't have
the js stuff committed if they don't need it". A Python-only repo would have committed a file
nothing reads, and `configs.diff` would have called it behind until it did. `configs._config_files`
adds it to the always-shipped list when `[javascript] roots` is non-empty, for `pull` and for the
drift report alike. Fixed in `v0.11.1`; `v0.11.0` stays as tagged, since a version tag is never
moved.]

## The test tier, the lock check, the audit and the version (v0.14.0)

[DECISION: **a JavaScript repo writes no scripting of its own.** The user, 2026-12-21, about the
Herdr mods repo being split out: "i'd like repo tasks to be equipped with absolutely everything
needed as it has for python, it should be 'batteries included', so we minimize the amount of custom
scripting code in each repo." What the first consumer did by hand moved here, as it did for Biome
and `tsc`.]

```toml
[javascript]
roots = ["config/herdr-app"]
test-dirs = ["tests/unit"] # the fast tier: *.test.js beneath each
integration-dirs = ["tests/integration"] # the slow tier, run on its own
test-import = ["tests/support/fake-home.js"] # preloaded before every test file
versioned = ["."] # roots whose package.json carries the repo's version
```

- **`javascript.test`** runs `node --test` with a per-test timeout over one glob per declared
  directory, `--tier integration` for the other tier, and is a step of `check`, `precommit` and
  `related`. **Directories are named, never discovered**, because a bare `node --test` also runs
  `test/` folders and `test-*.js` helpers as tests (`tests/integration` pins this). **Zero tests is
  a failure**: `node --test` answers a glob that matches nothing with exit 0, so a typo in a
  directory name would otherwise be a green gate. **The timeout is not optional**: without it a test
  that never settles blocks the runner for good (measured: over two minutes). Afterwards the task
  names the slowest files, summed from a JUnit report Node writes beside its own output, so a heavy
  file is found rather than guessed. No worker count and no selector: Node runs files in parallel
  itself (4.6 s against 12.0 s serial for 26 files), and the whole Herdr suite is that size.
- **`javascript.coverage`** is Node's own, a report and never a gate, for the reason `test.coverage`
  gives: a threshold rewards a test that touches a line and asserts nothing.
- **`javascript.lock-check`** compares each root's `package.json` dependency sections with the root
  entry of its lockfile, in Python, offline, and is a step of `check`. [DECISION: not
  `npm ci
  --dry-run`, which was tried first: it builds the whole ideal tree, so it needs the
  registry (or a warm cache) and reports a stale pin as `ETARGET` or `ENOTCACHED`, a failed fetch,
  not as drift.] For a `versioned` root it also holds the manifest and both lock places to the
  repo's version.
- **`javascript.audit`** is `npm audit --package-lock-only`, then `npm audit signatures`, and is
  outside `check` for the reason `deps.audit` is: its answer moves with the database and not with
  the code. [DECISION: npm's own and not OSV-scanner, because it ships with Node and adds nothing to
  the machine.] Signatures read the installed tree
  (`found no dependencies to audit that were installed
  from a supported registry` without one), so
  the task stops and says `inv javascript.install` rather than skipping a half of the audit.
- **`version.bump`, `gitflow`, `trunkflow` and `set_dev`** move a `versioned` root along with
  `pyproject.toml` and `uv.lock`: one logical version, one commit, one tag, spelled as SemVer in
  `package.json` (`0.2.0-rc.1`). The write is `npm version`, through `repo_tasks.npm_version`, and
  not a bump-my-version text entry. [PITFALL: a search for `"version": "0.1.0"` in a lockfile also
  matches every dependency locked at 0.1.0; `tests/integration` locks one there on purpose.] The
  hook is a Python module and not the `npm` command because bump-my-version starts hooks without a
  shell and `CreateProcess` cannot find `npm.cmd` (`WinError 2`), and it uses `sys.executable`
  because a bare `python` was the base interpreter, with no `repo_tasks` in it. A repo with no
  `pyproject.toml` has no version to bump, so a JavaScript-only repo in global mode is not covered.

## What is deliberately not in the gate

- **`javascript.audit`**, above.
- **A related-tests selector for JavaScript.** Measured on the first consumer: 898 tests, 4.6 s at
  Node's default concurrency. Not worth an import graph.
- **Installing Node.** The tasks say what is missing and stop. Where Node comes from is the
  machine's business (here, `power-user-linux-setup`), and a consumer's CI workflow sets it up with
  `actions/setup-node` ahead of `inv javascript.install`; this package ships no workflow that does,
  apart from the audit job in `security-reusable.yml`.

[UNVERIFIED: the first consumer's own CI run on Linux with the Node steps; the gate was run on
Windows only.]
