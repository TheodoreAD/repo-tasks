"""The plugin every pytest run of an environment with repo-tasks loads: full speed on Windows
(`full_speed.py`), the capacity ledger slot, and the slowest tests where a repo asks (`slowest.py`).

A `pytest` started by hand takes a slot in the capacity ledger, as `inv test.unit` does.

Without this, the limit holds for `inv` runs alone, and a session that types `pytest -n auto` goes
around it. Inert unless `REPO_TASKS_LEDGER` is set, and `REPO_TASKS_LEDGER=0` in front of one
command opts it out. Only the controller takes a slot; an xdist worker, a collection-only run and a
run under a holder take none, and the last starts no more workers than the holder was granted."""

import contextlib
import os

import pytest

from . import full_speed, heavy, slowest

_holding: list[contextlib.AbstractContextManager[object]] = []


def _limit(config: pytest.Config, asked: int, workers: int) -> None:
    """Start `workers` in place of the `asked`. Never more."""
    if workers >= asked:
        return
    config.option.numprocesses = workers
    config.option.tx = ["popen"] * workers  # xdist copied the count into this already
    print(f"[ledger] pytest: {workers} of the {asked} workers asked for, the rest are in use")


@pytest.hookimpl(tryfirst=True)
def pytest_load_initial_conftests(early_config: pytest.Config) -> None:
    # In every process, an xdist worker too, and before the conftests' imports, which are slow to
    # load on an efficiency core.
    full_speed.run_at_full_speed(root=early_config.rootpath)


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    heavy.register(config)  # in every process: an xdist worker collects for itself
    if hasattr(config, "workerinput"):
        return
    slowest.register(config)
    if not os.environ.get("REPO_TASKS_LEDGER", "").strip():
        return
    # Here and not at the top: importing the package builds its task collection.
    from repo_tasks import ledger  # noqa: PLC0415

    if not ledger.enabled() or config.getoption("collectonly"):
        return
    asked: int = getattr(config.option, "numprocesses", None) or 0
    if held := ledger.held_workers():
        _limit(config, asked, held)
        return
    shared = ledger.default_ledger()
    want = min(asked, shared.worker_cap()) if asked else 1
    holding = ledger.hold("pytest", ledger=shared, want=want, fail=ledger.fails_on_timeout(os.environ, config.rootpath))
    try:
        grant = holding.__enter__()
    except ledger.SlotTimeoutError as stopped:
        pytest.exit(str(stopped), returncode=ledger.TIMEOUT_EXIT)
    _holding.append(holding)
    if grant is None:
        return
    ledger.lower_priority()
    _limit(config, asked, grant.workers)


def pytest_unconfigure() -> None:
    while _holding:
        _holding.pop().__exit__(None, None, None)
