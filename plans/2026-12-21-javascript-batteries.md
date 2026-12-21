---
status: in-progress
updated: 2026-12-21
---

# JavaScript batteries: test, coverage, lock check, audit and version, so a JavaScript repo writes no scripting of its own

## Context

The user, 2026-12-21, about the Herdr mods repo that is being split out of `power-user-linux-setup`:
"i'd like repo tasks to be equipped with absolutely everything needed as it has for python, it
should be 'batteries included', so we minimize the amount of custom scripting code in each repo."
Go-ahead for this plan given the same day ("go ahead"), with the defaults below taken as stated.

What exists: Biome and `tsc --checkJs` (`javascript.py`, `js_check`/`js_apply`),
`javascript.install` (`npm ci`), `[javascript] roots`. `contributing/javascript.md` lists as
deliberately absent: a test runner and `npm audit`. `version.py` only knows `pyproject.toml` and
`uv.lock`.

## Decisions taken (defaults, stated to the user before starting)

- The consuming repo is a **repo-mode** consumer (it has a small `pyproject.toml` for its own task
  code and the pinned repo-tasks), so `projects.mode()` is unchanged. Making a JavaScript-only repo
  bump versions is not part of this release.
- **One logical version, a fourth and fifth spelling place**: `package.json` and `package-lock.json`
  of the roots listed in `[javascript] versioned`, moved by the same bump, commit and tag as
  `pyproject.toml` and `uv.lock`.
- **`npm audit` and `npm audit signatures`**, not OSV-scanner: it ships with Node, so no new tool.
- Coverage is a report, never a gate (the stance `test.coverage` already takes).

## What is built

1. `[javascript]` gains `test-dirs`, `integration-dirs`, `test-import` (repo-relative; none means
   no-op) and `versioned`.
2. `javascript.test` (`--tier unit|integration`): `node --test --test-timeout=60000` over the named
   directories, never by discovery; prints the slowest files; a step in `check`, `precommit` and
   `related` (unit tier only).
3. `javascript.coverage`: Node's built-in coverage, report only.
4. `javascript.lock-check`: `package.json` and `package-lock.json` agree, offline; in `check`, and a
   `doctor` line.
5. `javascript.audit`: `npm audit --package-lock-only`, then `npm audit signatures`; outside
   `check`, and a job in `security-reusable.yml`.
6. Version: `version.py` rewrites the `versioned` roots' `package.json` and `package-lock.json`
   (both `version` places of the lock), in the SemVer spelling, for `bump`, `set_dev`, `gitflow` and
   `trunkflow`.
7. Tests (unit on command strings; integration with real node over a fixture root), docs
   (`contributing/javascript.md`, README), release v0.14.0, then the consumers are pointed at it.

## Progress

- [x] 1 to 5, and the tests for them: committed on `javascript-batteries` (`e9e3327`).
- [x] 6 version: committed (`8994c9c`).
- [x] 7 docs: `contributing/javascript.md` and the README.
- [ ] Merge to `main`, `trunkflow.cut` to 0.14.0, push the tag, GitHub Release.
- [ ] Point the consumers at it: `power-user-linux-setup` first (declare `test-dirs`, drop the
      pytest wrappers), then the others by `inv consumers.diff`.
- [ ] Retire this plan when the above is done.

## What was found while building it (kept for the next person)

- `npm ci --dry-run --offline` is not a lock check: it builds the ideal tree and fails with
  `ETARGET`/`ENOTCACHED`, a fetch failure, where the files merely disagree. The check is a Python
  comparison of the manifest with the lock's root entry.
- `node --test "<glob matching nothing>"` exits 0 with zero tests. The task counts.
- `npm audit signatures` needs an installed `node_modules/`
  (`found no dependencies to audit that were
  installed from a supported registry` otherwise).
- bump-my-version starts a hook with no shell: `npm` is not found on Windows (`npm.cmd`), a bare
  `python` was the base interpreter, and a hook containing `(` is refused unless
  `allow_shell_hooks`.
- pyrefly folds `sys.platform` and `os.name` tests to one branch, so an import used only in the
  other branch is reported unused. No platform branch in `_python_command`.

## Not in this release

- A related-tests selector for JavaScript (measured 4.6 s for the whole Herdr suite: not worth it).
- JavaScript-only repos in global mode bumping a version.
