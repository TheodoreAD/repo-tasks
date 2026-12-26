"""Windows' power throttling (EcoQoS), switched off for a test run's own processes.

Windows takes a process without a visible window for background work and keeps it on the efficiency
cores, and everything an agent starts is one. Each process asks for itself: a child does not take the
setting over, so the plugin calls this in the controller and in every xdist worker, and
`ledger.slot` in the process that runs a repo's own heavy task. A repo's task that starts its own
processes passes `run_at_full_speed` to them (a pool's initializer). It changes no setting of
Windows and nothing about the priority. A no-op off Windows. See `contributing/related-tests.md`.

Off unless asked for, with `[test] full-speed = true` in `repo-tasks.toml` or
`REPO_TASKS_FULL_SPEED=1`; the variable, set either way, wins over the file.

Here and not under `repo_tasks`, which the plugin cannot import without building the whole task
collection.
"""

import os
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

from .repo_toml import read_test_table

ENV = "REPO_TASKS_FULL_SPEED"
_TRUE = frozenset({"1", "true", "yes", "on"})
_FALSE = frozenset({"0", "false", "no", "off"})

# What this process has already said, so a refusing Windows is reported once and not per call.
_said: set[str] = set()


def setting(env: Mapping[str, str], root: Path) -> tuple[bool, str]:
    """Whether a run asks for every core, and what decided it. A value neither source can mean is
    ignored here, as the plugin is lenient; `test.related` and `inv doctor` name a wrong file."""
    chosen = env.get(ENV, "").strip().lower()
    if chosen in _TRUE or chosen in _FALSE:
        return chosen in _TRUE, f"{ENV}={chosen}"
    declared = read_test_table(root).get("full-speed")
    if isinstance(declared, bool):
        return declared, f"repo-tasks.toml [test] full-speed = {str(declared).lower()}"
    return False, "the default"


def unthrottle() -> str | None:
    """Ask Windows not to throttle this process's execution speed. None when it agreed, else why
    not (a Windows from before 2017 does not know the question)."""
    import ctypes  # noqa: PLC0415  (only Windows has the library this needs)
    from ctypes import wintypes  # noqa: PLC0415

    class _State(ctypes.Structure):
        _fields_ = [  # ctypes wants a plain list
            ("version", wintypes.ULONG),
            ("control_mask", wintypes.ULONG),
            ("state_mask", wintypes.ULONG),
        ]

    # The checker targets Linux, where ctypes has none of the Windows-only names used below.
    # pyrefly: ignore[missing-attribute]
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    # Execution speed (1) is ours to say (control mask), and it is not throttled (state mask).
    state = _State(1, 1, 0)
    process_power_throttling = 4
    if kernel32.SetProcessInformation(
        kernel32.GetCurrentProcess(), process_power_throttling, ctypes.byref(state), ctypes.sizeof(state)
    ):
        return None
    # pyrefly: ignore[missing-attribute]
    return f"error {ctypes.get_last_error()}"


def run_at_full_speed(
    env: Mapping[str, str] | None = None,
    root: Path | None = None,
    *,
    platform: str = sys.platform,
    call: Callable[[], str | None] = unthrottle,
    out: Callable[[str], object] = print,
) -> None:
    """Let this process run on every core, where that is asked for. Never raises for a refusal: a test
    run is not stopped for want of speed."""
    if platform != "win32" or not setting(os.environ if env is None else env, root or Path())[0]:
        return
    try:
        refused = call()
    except Exception as error:
        refused = repr(error)
    if refused and refused not in _said:
        _said.add(refused)
        out(f"[full-speed] Windows did not lift its power throttling ({refused}); the run goes on as it is")
