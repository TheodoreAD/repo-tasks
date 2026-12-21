---
status: idea
updated: 2026-12-21
---

# Follow-ups to the JavaScript batteries (v0.14.0)

Left over when plans/2026-12-21-javascript-batteries.md was retired; its content is in
`contributing/javascript.md` and `contributing/task-module-conventions.md`.

- **`javascript.test` names a file by its basename**, so the Herdr suite's three `views.test.js`
  read alike in "slowest: views.test.js 4.4s; views.test.js 3.6s". Show the parent folder.
- **The `javascript` job of `security-reusable.yml` has never run** (no consumer passes
  `javascript-roots` yet). Pass it from `power-user-linux-setup`'s `security.yml` on the next push
  and read the run, then drop the "not verified" from the release notes of 0.14.0.
- **Linux and macOS** were not exercised: every test of this release ran on Windows. The bump hook
  (`python -m repo_tasks.npm_version`, `allow_shell_hooks`) and `npm audit signatures` are the parts
  most likely to differ.
- **`tests/integration/test_version_integration.py::test_set_dev_exactly_at_a_tag_is_that_release`
  fails on Windows** (`M pyproject.toml` after `set_dev` at a tag), and did before 0.14.0 (checked
  with the 0.13.0 `version.py`). Probably line endings under `core.autocrlf=input`; see
  plans/2026-09-06-windows-support.md.
- A JavaScript-only repo (no `pyproject.toml`, global mode) cannot bump a version yet.
