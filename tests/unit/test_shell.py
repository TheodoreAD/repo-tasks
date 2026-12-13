"""`shell.quote` against the shell that will really read it, so the same test proves cmd.exe on a
Windows machine and bash in CI."""

import json
import sys
from pathlib import Path

import pytest
from invoke import Config, Context

from repo_tasks import shell

_NASTY = [
    "plain",
    "two words",
    "",
    "a & echo injected",
    "a | more",
    "redirect > nowhere",
    "%PATH%",
    "50% done!",
    'say "hello"',
    "it's",
    "back\\slash",
    "ends with a backslash\\",
    'quote after backslash \\"',
    "$(hostname) `hostname`",
    "caret ^ (parens)",
]


def _context() -> Context:
    return Context(Config(overrides={"run": {"in_stream": False}}))


@pytest.mark.parametrize("value", _NASTY)
def test_quote_reaches_the_program_unchanged(value: str, tmp_path: Path) -> None:
    probe = tmp_path / "probe.py"
    _ = probe.write_text("import json, sys\nprint(json.dumps(sys.argv[1:]))\n", encoding="utf-8")

    result = _context().run(f'"{sys.executable}" "{probe}" {shell.quote(value)}', hide=True)

    assert result is not None
    assert json.loads(result.stdout) == [value]


def test_quote_leaves_an_ordinary_name_bare() -> None:
    assert shell.quote("feature/add-thing_1.2") == "feature/add-thing_1.2"


def test_quote_refuses_a_line_break_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shell, "WINDOWS", True)

    with pytest.raises(ValueError, match="line break"):
        _ = shell.quote("two\nlines")


def test_text_option_passes_one_line_inline() -> None:
    with shell.text_option("--body", "--body-file", "one line") as option:
        assert option == f"--body {shell.quote('one line')}"


def test_text_option_writes_a_file_for_several_lines_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shell, "WINDOWS", True)

    with shell.text_option("--body", "--body-file", "first\nsecond") as option:
        flag, path = option.split(" ", 1)
        written = Path(path.replace("^", "").strip('"'))
        assert flag == "--body-file"
        assert written.read_text(encoding="utf-8") == "first\nsecond"

    assert not written.exists()
