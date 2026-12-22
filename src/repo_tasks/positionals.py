"""`inv <task> --help` for a task with a required argument, which stock invoke runs instead.

invoke makes an argument without a default positional, and its parser gives the next token to a
positional that has no value yet **before** it looks at the core flags. So for
`inv gitflow.release-start --help` the value of `bump` was the text `--help`, and the release was
started (found 2026-12-22 on a first release, where the value is not looked at; invoke 3.0.3,
`ParseMachine.handle`). A mistyped option went the same way: `feature-start --dry-run` made a branch
named `feature/--dry-run`.

The fix is on the argument, where the value arrives, and `install` puts it on each task of this
package. A patched parser would reach every task of every consumer, their own included, which is
reaching into something nobody handed over (`runner.configure` draws the same line); a subclass of
`Collection` is lost, because invoke rebuilds the root one it loads from a `tasks.py`; making every
argument an option would break `inv version.bump minor`."""

import inspect
from collections.abc import Callable
from typing import cast

from invoke import Collection, Task
from invoke.exceptions import ParseError
from invoke.parser import Argument
from invoke.parser.parser import ParseMachine

_HELP = ("--help", "-h")


def _machine() -> ParseMachine | None:
    """The parser that is handing over a value, found by walking up to it: invoke gives an argument its
    value and nothing that leads back (`tasklist._invoked_collection` finds the executor the same way)."""
    frame = inspect.currentframe()
    while frame is not None:
        owner = cast(object, frame.f_locals.get("self"))
        if isinstance(owner, ParseMachine):
            return owner
        frame = frame.f_back
    return None


class _Positional(Argument):
    """A positional argument that gives a flag back instead of taking it for its value."""

    # pyrefly: ignore[missing-override-decorator]
    def set_value(self, value: object, cast: bool = True) -> None:  # pyright: ignore[reportImplicitOverride]
        machine = _machine() if isinstance(value, str) and value.startswith("-") else None
        if machine is None:
            super().set_value(value, cast=cast)
        elif value in _HELP:
            # What the parser does itself for a task with nothing missing: the task's name becomes the
            # value of the core flag, and the program prints that task's help and runs nothing. The
            # other missing arguments are filled so that parsing gets that far.
            machine.initial.flags["--help"].value = machine.context.name or ""
            for argument in machine.context.missing_positional_args:
                Argument.set_value(argument, value, cast=False)
        elif str(value).startswith("--") and machine.flag is not self:
            # Not given as `--name=<value>`, so it is an option this task does not have.
            raise ParseError(f"{machine.context.name} has no option {value} (see `inv --help {machine.context.name}`)")
        else:
            super().set_value(value, cast=cast)


def install(namespace: Collection) -> None:
    """Make every task of `namespace` answer `--help`. Installed on the `Task` objects, which every
    collection that lists the task shares, a consumer's hand-built one included."""
    for name in namespace.task_names:
        _install_on(cast(Task[Callable[..., object]], namespace[name]))


def _install_on(task: Task[Callable[..., object]]) -> None:
    original = task.get_arguments

    def get_arguments(ignore_unknown_help: bool | None = None) -> list[Argument]:
        return [
            _Positional(
                names=argument.names,
                kind=argument.kind,
                default=argument.default,
                help=argument.help,
                positional=True,
                optional=argument.optional,
                incrementable=argument.incrementable,
                attr_name=argument.attr_name,
            )
            if argument.positional
            else argument
            for argument in original(ignore_unknown_help=ignore_unknown_help)
        ]

    task.get_arguments = get_arguments  # pyrefly: ignore[method-assign]
