# CI in one place

Why the workflows of the whole family live here, and how a change to one reaches the others.

## Three layers

1. **What to run** is declared in each repository: the `[ci]` table of its `repo-tasks.toml`.
2. **How to run it** is an `inv` task of this package, the same command on a laptop as in CI.
3. **When and where** is a reusable workflow here: `check-reusable.yml`, `security-reusable.yml` and
   `site-reusable.yml`. They read the declaration, set the repository up and call the tasks.

A caller keeps its triggers, its permissions and one `uses:` line. Triggers cannot be shared, and a
called workflow cannot raise its own permissions.

[DECISION: 2026-12-23, the owner: "ideally we have everything declarative in the repos, and we only
change the ci pipelines in a single place for every type of task." Counted that day: 30 workflow
files, 43 jobs, of which 20 were the same job or the same with other values.]

[DECISION: this repository and not one of its own. The workflows call tasks by name, so the two
change together, and a third repository would be a third version to keep in step. It has to be
public either way: only then can a private repository call it.]

## How a change arrives

**Callers name the branch `ci-v1`.** `inv ci.promote` moves it to the newest commit of `main`, and
only when every workflow of that commit is green, the canary included. So a change on `main` reaches
nobody, and a promoted one reaches everybody at the next run.

[DECISION: a moving ref, which replaces "callers pin a full SHA" of 2026-09-04. That was chosen for
stability, and its cost was measured: six callers at five different commits, so a fix in the shared
file reached none of them. The stability is kept by the step in between, since `main` is not what
callers follow. A caller that wants the old way still can: `consumers.diff` accepts a SHA.]

[DECISION: a branch and not a tag. A tag moves only by force, and GitHub advises against moving one
that has a release. A branch moves forward by an ordinary push, and git refuses anything else.]

[DECISION: **what publishes stays in each repository, pinned by hand**, except a site. PyPI's
trusted publishing does not work from a reusable workflow ("cannot be used from within a reusable
workflow at this time", the README of `pypa/gh-action-pypi-publish`, read 2026-12-23). A job that
holds a secret should not change without somebody looking at it.]

Since 2026-12-26 `main` moves only by a release or a hotfix, so a change to a shared workflow
reaches the callers with a release. One that cannot wait is a hotfix.

**A break needs a new name.** When a key of `[ci]` changes its meaning, make `ci-v2` and move the
callers one at a time.

## What a workflow here may use of this repository

`uses: $/.github/actions/setup` is this repository at the commit the workflow runs at, also when
another one calls it. `./` would be the caller's checkout. The helper scripts lie beside the actions
and are found through `$GITHUB_ACTION_PATH`, so they need no checkout either.

[PITFALL: actionlint 1.7 calls `$/` invalid. `.github/actionlint.yaml` ignores that one message for
the reusable files. `act` calls it invalid too, so `inv test.workflows` gives act a copy in which
each `$/` is written as a caller would write it.]

## Trying a workflow without GitHub

`inv test.workflows` runs a repository's workflows with [act](https://github.com/nektos/act), in
Docker, the shared ones included. In this repository it takes the working tree, so a change to
`check-reusable.yml` is tried before it is pushed. In another one, `--shared ../repo-tasks` does the
same, and without it the branch `ci-v1` is used.

`--offline` takes the shared workflows, the actions and the image that are already on the computer.
It is not a run without a network: a job still installs its packages.

Measured 2026-12-23 in WSL, on a small caller: 44 seconds the first time, 20 with `--offline`.

What it cannot show: a Windows leg, the permissions a token really has, a deployment to Pages, and
trusted publishing. Those exist only on GitHub, so a pull request here still comes before
`inv ci.promote`.

## Learned from others, 2026-12-23

- **OpenAstronomy** and **pyTooling** compute the job matrix in a first job, as `plan` does here.
  pyTooling reads settings from the caller's `pyproject.toml`; OpenAstronomy takes `with:` inputs.
- **Grafana** pins callers by SHA and has Renovate raise a pull request in each. That suits hundreds
  of repositories with reviewers, and here it would be a stream of pull requests nobody reads.
- **Canonical** pins by tag or branch on purpose, and **Home Assistant** tells callers to follow
  `master`. Neither has a step between a merge and the callers.
- **JupyterLab** moves its `v1` tag by force at each release.
