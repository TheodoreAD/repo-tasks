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
does not own. `[pyright] unchecked` is a declaration for the same reason, and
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

## What is deliberately not in the gate

- **`npm audit`.** Its answer moves with the advisory database and not with the code, which is the
  reason `deps.audit` is outside `check`. A JavaScript equivalent belongs beside it.
- **A JavaScript test runner.** Nothing here has shaped one yet; the consumer tests its mods from
  Python under node. If a second consumer wants one, it earns its own module.
- **Installing Node.** The tasks say what is missing and stop. Where Node comes from is the
  machine's business (here, `power-user-linux-setup`), and a consumer's CI workflow sets it up with
  `actions/setup-node` ahead of `inv javascript.install`; this package ships no workflow that does.

[UNVERIFIED: the first consumer's own CI run on Linux with the Node steps; the gate was run on
Windows only.]
