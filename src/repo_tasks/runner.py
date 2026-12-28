"""Report mode: one delimited line per effectful command, output folded on success, replayed whole
on failure. Off unless `REPO_TASKS_RUN_REPORT` is set, and when it is off `inv` behaves as its own
documentation says, with one addition: a command that fails and that nobody asked to handle ends the
run with a `FAIL` line naming it (see `FailureNoteLocal`).

    ruff check . | ok | 0.0s | All checks passed!
    ruff format . | ok | 0.0s | 1 file reformatted
    basedpyright | ok | 2.5s | 0 errors, 0 warnings, 0 notes
    pytest | ok | 1.4s | 592 passed in 1.30s
    quality.check | PASS | 15 steps | 4.4s

and on a failure, the command's output replayed whole between its line and the verdict:

    basedpyright | FAIL | exit=1 | 3.1s
    <everything basedpyright printed>
    FAIL | basedpyright | exit=1 (output above)

`contributing/quality-gate.md` carries the decisions; the short version of each is here because
this file is where someone lands when the output surprises them.

**Why an env var and not a default.** The behaviour is a departure from invoke's, so it is opt-in:
a human at a terminal and a CI log both get stock invoke. The population it is for — agent sessions
— has the variable set for it by `power-user-linux-setup`'s `CLAUDECODE`-guarded zshenv snippet,
beside the `PIPE_FAIL` it already sets there for the same reason, so nothing has to be typed by the
session that would never think to type it.

**The variable is not sufficient on its own, and a consumer with its own Collection has to say so.**
`configure()` below is that line; `__init__.py` calls it for this package's `ns`, and a consumer
whose `tasks.py` hand-builds a namespace calls it for that one. See `configure`'s docstring for why
nothing here can reach a Collection it was not handed.

**Why a Runner subclass and not a wrapper at each call site.** `Context.run` builds its runner from
`config.runners.local` (invoke's own extension point — the stock config holds `Local` there), so
swapping the class reaches all ~90 `c.run` calls in this package with no call-site changes and no
monkeypatching. The previous design wrapped eleven of them by hand and left the rest streaming,
which is where the two-output-shapes problem came from.

**What gets a line: exactly the commands that pass `echo=True`.** That is already this package's
marker for "a command with an effect the caller should see" (see
contributing/task-module-conventions.md), while internal queries pass `hide=True` and are silent.
So the report line replaces the echo line, one rule covers every call site, and a new task gets
reporting by following the convention it would follow anyway.

**How a call site opts out: by mentioning `hide` itself.** Invoke rejects unknown `run` kwargs
outright (`_unify_kwargs_with_config` raises `TypeError`), so an extra option would break the very
stock-invoke behaviour this mode exists to preserve. Instead, a caller that passes `hide` at all
has said what it wants and is left alone — `hide=False` on `test.coverage` keeps its report
visible. That is invoke's own interface and a semantic no-op when report mode is off.
"""

import os
import sys
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from invoke import Collection, Exit, Result
from invoke.exceptions import UnexpectedExit
from invoke.runners import Local

_ENV_VAR = "REPO_TASKS_RUN_REPORT"

# Longest command echoed before the line is elided in the middle. Long enough for every routine
# gate command; the file-listing steps (actionlint over every workflow) are the ones that overrun.
_MAX_COMMAND = 90


def enabled() -> bool:
    """Whether report mode is on. Read at import by `__init__.py` and again per run, so a test can
    toggle it with `monkeypatch.setenv` without rebuilding the collection."""
    return bool(os.environ.get(_ENV_VAR))


@dataclass
class _Ledger:
    """What the run has reported so far, for the verdict. One per process: invoke runs a gate and
    its whole pre-chain in one interpreter, so module state is the run's state."""

    steps: int = 0
    seconds: float = 0.0


_ledger = _Ledger()


def reset() -> None:
    """Forget every command reported so far. For tests, which run many in one process."""
    global _ledger  # noqa: PLW0603 — the ledger is the run's state, and a test is a run
    _ledger = _Ledger()
    _failed.clear()
    _interrupts.clear()


# What a gate asks after each step: which command went red, and whether Ctrl-C was pressed.
_failed: list[str] = []
_interrupts: list[KeyboardInterrupt] = []

# What a command killed by Ctrl-C exits with: 128+SIGINT, and Windows' STATUS_CONTROL_C_EXIT. Read
# only where a consumer never called `configure`, so no runner of ours saw the interrupt.
_INTERRUPT_CODES = frozenset({130, -2, 0xC000013A})


def take_failed() -> str | None:
    """The first command that exited non-zero since the last call, shortened as its line was."""
    first = _failed[0] if _failed else None
    _failed.clear()
    return first


def interrupted(exited: int = 0) -> bool:
    """Whether Ctrl-C ended a command. invoke catches the `KeyboardInterrupt` and forwards it to the
    child, so a step that was interrupted only looks red from outside."""
    return bool(_interrupts) or exited in _INTERRUPT_CODES


def every(commands: Iterable[Callable[[], object]]) -> None:
    """Run every command of a step, then fail as the first red one did, so one run shows all there is
    to fix. Ctrl-C stops at once."""
    first: Exit | UnexpectedExit | None = None
    for command in commands:
        try:
            command()
        except (Exit, UnexpectedExit) as error:
            first = first or error
            if interrupted():
                break
    if first is not None:
        raise first


def _elide(command: str) -> str:
    """Shorten a command that would otherwise wrap, keeping both ends — the tool at the front and
    the last argument at the back are what identify it."""
    if len(command) <= _MAX_COMMAND:
        return command
    keep = (_MAX_COMMAND - 3) // 2
    return f"{command[:keep]}...{command[-keep:]}"


def summary(result: Result) -> str | None:
    """The last non-empty line the command printed, which for every tool in this gate is its own
    summary — `All checks passed!`, `1 file reformatted`, `592 passed in 1.30s`.

    Measured across the gate 2026-09-05: five of nine commands print exactly one line and it is
    this; three print nothing at all on success; only pytest prints more, and the other nine tenths
    of that is progress noise. So carrying it costs one line and loses nothing worth reading, which
    is what makes folding the rest honest rather than lossy.

    Deliberately generic. Parsing any particular tool's format would be a thing to maintain per
    tool and to break when one changes its wording."""
    for text in (result.stdout, result.stderr):
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if lines:
            # Strip a banner tool's rule characters: pytest's summary arrives as
            # `==== 592 passed in 1.30s ====`, and the padding is decoration, not content.
            return _elide(lines[-1].strip("=- ")) or None
    return None


def _replay(result: Result) -> None:
    """Print a failed command's captured output, stdout then stderr, each to its own stream.

    Flushed at every hand-off: under `2>&1 | tail` a block-buffered stdout and an unbuffered stderr
    would otherwise arrive out of order, and the verdict has to be the last line."""
    for text, stream in ((result.stdout, sys.stdout), (result.stderr, sys.stderr)):
        if not text:
            continue
        stream.write(text if text.endswith("\n") else text + "\n")
        stream.flush()


def _fail_line(label: str, exited: int | None) -> str:
    """The last line of a failed run, the same in both modes: which command, which exit code, and
    that its output is above. The command is the next step: it is copyable, and is the one to re-run
    on its own."""
    return f"FAIL | {label} | exit={exited} (output above)"


class _Ordered(Local):
    """`Local` that empties this process's own buffers before a command starts.

    Under a redirect `sys.stdout` is block-buffered while the child's stderr is not, so the echo line
    naming a step sat in the buffer while that step's INFO lines arrived above it: walking six
    consumers (2026-12-21), pyrefly's and zizmor's lines printed above the `dprint check` header, and
    a traceback above its own `pytest` header, so the wrong step looked as if it had failed."""

    # pyrefly: ignore[missing-override-decorator]
    def start(self, command: str, shell: str, env: dict[str, str]) -> None:  # pyright: ignore[reportImplicitOverride]
        sys.stdout.flush()
        sys.stderr.flush()
        super().start(command, shell, env)

    # pyrefly: ignore[missing-override-decorator]
    def send_interrupt(self, interrupt: KeyboardInterrupt) -> None:  # pyright: ignore[reportImplicitOverride]
        _interrupts.append(interrupt)
        super().send_interrupt(interrupt)


class FailureNoteLocal(_Ordered):
    """Stock `Local`, plus the one line stock invoke leaves out: which command failed.

    Report mode is opt-in because it changes what every run looks like, and that stays true. This is
    the part of it that adds and takes nothing away. Measured 2026-12-21 across six consumers: with
    report mode off, a gate that fails ends in the failing tool's own output (a pytest traceback) and
    the process exits non-zero, with nothing naming the step. invoke does not print its own
    "bad command exit code" block when the output was streamed, so the traceback is the last thing the
    reader sees and it reads as though a different step failed. Output still streams as it does
    today, and what is raised is the `UnexpectedExit` stock invoke raises, so the exit code and
    anything that catches it are the command's own.

    Only the commands `ReportingLocal` would report — `echo=True`, with no `hide` and no `warn` named
    by the caller — and only when they fail; every other command is passed through untouched. A
    `warn=True` caller owns its exit code, as there."""

    # pyrefly: ignore[missing-override-decorator]
    def run(self, command: str, **kwargs: object) -> Result:  # pyright: ignore[reportImplicitOverride]
        if not kwargs.get("echo") or "hide" in kwargs:
            return super().run(command, **kwargs)
        result = super().run(command, **{**kwargs, "warn": True})
        if result.ok:
            return result
        _failed.append(_elide(command))
        if kwargs.get("warn"):
            return result
        print(_fail_line(_elide(command), result.exited), flush=True)
        # The exception stock invoke would have raised, carrying the same result. Not `Exit`: invoke
        # prints an excerpt for `UnexpectedExit` only when the output was hidden, and it was streamed,
        # so the line above stays the last thing printed and a task that catches the exception keeps
        # catching it and reading `.result`.
        raise UnexpectedExit(result)


class ReportingLocal(_Ordered):
    """`Local`, plus a report line for every command run with `echo=True`.

    Anything else — an internal `hide=True` query, or a caller that named `hide` itself — is passed
    to `Local` untouched, so this class changes nothing about how those commands behave."""

    # No `@typing.override`: it lands in 3.12 and this package's floor is 3.11 (pyrightconfig.json,
    # pyproject's requires-python), so the decorator would not import on the oldest interpreter the
    # gate type-checks against.
    # pyrefly: ignore[missing-override-decorator]
    def run(self, command: str, **kwargs: object) -> Result:  # pyright: ignore[reportImplicitOverride]
        # Raw kwargs, before invoke folds them into config defaults: membership is the signal, and
        # `hide=False` has to stay distinguishable from an absent `hide`.
        if not kwargs.get("echo") or "hide" in kwargs:
            return super().run(command, **kwargs)
        return self._reported(command, **kwargs)

    def _reported(self, command: str, **kwargs: object) -> Result:
        # The caller owns the exit code when it passed `warn`; without it, invoke's contract is to
        # raise, and this mode raises `Exit` instead so the tool's own output stays the last thing
        # before the verdict. `UnexpectedExit` would append its own 10-line excerpt after the full
        # replay.
        caller_warns = bool(kwargs.get("warn"))
        label = _elide(command)
        # Half a line before the run, so a killed or hung command names itself — the failure mode
        # that cost this package five days on `docker login`.
        print(f"{label} | ", end="", flush=True)
        started = time.perf_counter()
        result = super().run(command, **{**kwargs, "echo": False, "hide": True, "warn": True})
        seconds = time.perf_counter() - started
        parts = [*_status(result, caller_warns), f"{seconds:.1f}s"]
        note = summary(result)
        if note:
            parts.append(note)
        print(" | ".join(parts), flush=True)
        _ledger.steps += 1
        _ledger.seconds += seconds
        if result.ok:
            return result
        # Replay before deciding what to do about it. A `warn=True` caller is about to read this
        # output itself — `deps.lock` scrapes stderr for uv's moved-member hint — and folding it
        # away would leave the caller's own message with nothing above it explaining the failure.
        _replay(result)
        _failed.append(label)
        if caller_warns:
            return result
        print(_fail_line(label, result.exited), flush=True)
        raise Exit(code=result.exited)


def _status(result: Result, caller_warns: bool) -> list[str]:
    """The status tokens for a command's line.

    A `warn=True` caller is about to decide for itself whether a non-zero exit is a failure, so the
    line reports the code and does not call it one — pytest's exit 5 ("no tests collected") is a
    pass in a repo with no tests yet, and `FAIL` there would describe something that never
    happened."""
    if result.ok:
        return ["ok"]
    if caller_warns:
        return [f"exit={result.exited}"]
    return ["FAIL", f"exit={result.exited}"]


def verdict(gate: str) -> None:
    """Print a gate's PASS line: how many commands ran and how long they took, as the last line of
    the run.

    Gated on the ledger rather than on the environment, so there is one switch and not two: only
    `ReportingLocal` ever adds to it, so nothing was reported means report mode is off and a gate
    body stays silent under stock invoke. Reading the env var here instead would let the two
    disagree — the runner is chosen once at import, while `os.environ` can move afterwards.

    Only ever a PASS — a gate with a red step ends with its own list and FAIL line
    (`quality.run_gate`) and never gets here."""
    if not _ledger.steps:
        return
    steps = f"{_ledger.steps} step{'' if _ledger.steps == 1 else 's'}"
    print(f"{gate} | PASS | {steps} | {_ledger.seconds:.1f}s", flush=True)


def configure(namespace: Collection) -> bool:
    """Install a runner on a root `Collection`: report mode when the env var is set, and otherwise
    the failure note. Returns whether report mode is on.

    A consumer whose `tasks.py` is `from repo_tasks import ns` needs nothing — `__init__.py` calls
    this for that collection. **A consumer that hand-builds its own root `Collection` has to call it
    itself**, because `Collection.from_module` copies tasks and not the configuration held on some
    other collection, so nothing this package does at import can reach an object it was never
    handed. Reaching it anyway would mean patching `Config.global_defaults`, which is the
    unsupported monkeypatch this whole design exists to avoid::

        from repo_tasks import runner
        runner.configure(namespace)

    That gap is silent in both directions, which is why the line has a name and a docstring rather
    than being re-derived per repo: with `REPO_TASKS_RUN_REPORT` exported and this call missing,
    `enabled()` is true, the gate prints stock invoke output, and nothing anywhere says the mode is
    off. Observed live in a consumer 2026-09-05.

    With report mode off the runner is still installed, as `FailureNoteLocal`: the "stock invoke
    unless asked" property holds for how a run looks and what it exits with, and the one addition is
    a last line naming a command that failed. The two modes share that line, so a consumer that
    calls this gets it either way.
    """
    settings: dict[str, object] = {"runners": {"local": ReportingLocal if enabled() else FailureNoteLocal}}
    if os.environ.get("NO_COLOR"):
        # https://no-color.org: any non-empty value. invoke colours the echoed command itself, in a
        # format string it reads from config, so this is the one place the codes can be taken out.
        settings["run"] = {"echo_format": "{command}"}
    namespace.configure(settings)
    return enabled()
