"""Putting a value into a `c.run` command line, for whichever shell runs it.

invoke runs a command through bash on Linux and through cmd.exe on Windows, and `shlex.quote` only
speaks the first: cmd.exe keeps single quotes, so a quoted title arrived with them in it and a title
with a space arrived split. Every value that is not this package's own goes through here."""

import re
import shlex
import sys
import tempfile
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

WINDOWS = sys.platform == "win32"

# What neither shell treats specially, so it is left bare and an echoed command stays readable. The
# same set `shlex.quote` leaves alone, less `%`, which cmd.exe expands.
_SAFE = re.compile(r"[A-Za-z0-9_@+=:,./-]+")
_CMD_METACHARACTERS = re.compile(r'([()%!^"<>&|])')


def quote(value: str) -> str:
    """`value` as one argument on this platform's shell.

    On Windows that takes two layers. The program splits its command line by the C runtime's rules,
    where a quote is escaped by a backslash and backslashes before a quote are doubled. cmd.exe reads
    the line first, and a caret in front of every metacharacter, the quotes included, keeps it from
    seeing a quoted region at all, so nothing inside is expanded or redirected.

    A line break cannot be passed through cmd.exe by any quoting; see `text_option`."""
    if _SAFE.fullmatch(value):
        return value
    if not WINDOWS:
        return shlex.quote(value)
    if "\n" in value or "\r" in value:
        raise ValueError(f"cmd.exe cannot pass a line break in an argument: {value!r}")
    escaped = re.sub(r'(\\*)"', r'\1\1\\"', value)
    escaped = re.sub(r"(\\+)$", r"\1\1", escaped)
    return _CMD_METACHARACTERS.sub(r"^\1", f'"{escaped}"')


def quote_program(path: str) -> str:
    """The path of the program a command line starts with. Not `quote` on Windows: cmd.exe finds the
    program by its own quoting rules, and a caret-escaped quote is not a quote to it, so a path with a
    space (`C:\\Program Files\\...`) would end at the space. Plain double quotes are what it reads."""
    return f'"{path}"' if WINDOWS else shlex.quote(path)


@contextmanager
def text_option(flag: str, file_flag: str, text: str) -> Generator[str]:
    """The option carrying free text: `flag <text>`, or `file_flag <path>` to a temporary file where
    the text has line breaks and the shell is cmd.exe. The file lives as long as the `with`."""
    if not WINDOWS or ("\n" not in text and "\r" not in text):
        yield f"{flag} {quote(text)}"
        return
    with tempfile.TemporaryDirectory(prefix="repo-tasks-text-") as directory:
        path = Path(directory) / "text.md"
        _ = path.write_text(text, encoding="utf-8", newline="\n")
        yield f"{file_flag} {quote(path.as_posix())}"
