# Which command for which job

`inv` alone prints the five below and the areas. `inv help --all` lists every task, and
`inv help -t <name>` describes one area (`quality`) or one task (`quality.check`) without its whole
docstring. Every name here is in `inv -l`; why `help` is built as it is is in
[`task-list.md`](task-list.md).

## Every day

| command                 | when                                           | what it prints                                        |
| ----------------------- | ---------------------------------------------- | ----------------------------------------------------- |
| `inv quality.related`   | while working: only the tests a change affects | each step; with report mode on, a closing `PASS` line |
| `inv quality.precommit` | before every commit: fix, check, docs build    | the same, with what `fix` changed                     |
| `inv quality.check`     | what CI runs: every check, writes nothing      | each step; with report mode on, a closing `PASS` line |
| `inv test.unit`         | the unit tier alone                            | pytest's own output                                   |
| `inv doctor`            | first, when a task misbehaves                  | one `[doctor] ok`, `warn` or `FAIL` line per question |

Report mode is `REPO_TASKS_RUN_REPORT=1`: one line per step, and a last line like
`quality.precommit | PASS | 15 steps | 4.4s`.

## By job

| job                      | command                               | what it prints                                                                                      |
| ------------------------ | ------------------------------------- | --------------------------------------------------------------------------------------------------- |
| I changed one file       | `inv test.related`                    | `[test.related] 6 of 41 test files, for 3 changed files`                                            |
| Which tests, and why     | `inv test.related --explain`          | each changed file, the tests it selects and the reason                                              |
| Merging a branch         | `inv quality.related --scope merge`   | the gate with the related tests; see [`test-loop.md`](test-loop.md)                                 |
| Before I commit          | `inv quality.precommit`               | every commit, markdown-only ones included                                                           |
| A test fails             | `pytest tests/unit/test_x.py::test_y` | after the full run's last line, `FAIL \| <command> \| exit=1 (output above)`                        |
| The setup looks wrong    | `inv doctor`                          | the mode, venv, lock, configs behind, each layered tool's base, a fix beside each; exit 1 on `FAIL` |
| First time in a checkout | `inv configure`                       | venv, direnv, skills, shipped configs, bootstrap pin, in that order                                 |
| What does a task do      | `inv help -t quality.check`           | its first paragraph, options, what it needs, and where the rest is                                  |
| Move to the new layout   | `inv configs.migrate`                 | a diff before each file it rewrites; a second run changes nothing                                   |

## Bump repo-tasks in a consumer

```shell
inv deps.lock --package repo-tasks   # only where the repo pins it in its own uv.lock
inv venv.sync
inv configs.diff                     # `up to date`, or what would change
inv configs.pull
inv configs.migrate                  # once, the sweep that first ships .repo-tasks/
inv quality.precommit
inv repo-tasks.stamp                 # pin the bootstrap to the version the gate just passed
```

The order and the reasons are in [`consumer-sweep.md`](consumer-sweep.md).

## Release

With no `develop` branch, three commands and nothing is pushed until the second; `cut` ends with a
`Next steps:` block naming the next one:

```shell
inv trunkflow.cut --bump minor       # bump and tag, locally
inv release.push-tag                 # publishes
inv release.create                   # a GitHub Release, if wanted
```

With a `develop` branch it is `inv gitflow.release-start` and the `gitflow.*` tasks it names. Both
are in [`release-flow.md`](release-flow.md).

A task that stops short of done ends with `Next steps:` and the command to run. A task named
`status`, `check`, `diff` or `list`, or ending `-check`, never writes. `inv -l` is invoke's flat
list, each summary cut at a fixed width, and `inv --help <task>` its whole docstring ending
`Options: none` for a task with none; `inv help` is the readable form of both.
