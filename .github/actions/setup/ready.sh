#!/usr/bin/env bash
set -euo pipefail

# From a checkout with uv to a working `inv`, in the way this repository does it. A repository says so by the script it
# carries, which is also what a person runs after cloning. The order is from the most particular to the most general.

if [ -f .github/ci-bootstrap.sh ]; then
  bash .github/ci-bootstrap.sh # its own way in CI, where that differs from a person's machine
elif [ -f bootstrap-repo-tasks.sh ] && [ ! -f bootstrap.sh ]; then
  bash bootstrap-repo-tasks.sh # repo-tasks as a global tool, at the version the repository names
  inv dev-env.setup
elif [ "${RUNNER_OS:-}" != "Windows" ] && [ -f bootstrap.sh ]; then
  bash bootstrap.sh
else
  uv sync --locked # repo-tasks is among the project's own dependencies
  if [ "${RUNNER_OS:-}" = "Windows" ]; then
    cygpath --windows "$PWD/.venv/Scripts" >> "$GITHUB_PATH"
  else
    echo "$PWD/.venv/bin" >> "$GITHUB_PATH"
  fi
fi
