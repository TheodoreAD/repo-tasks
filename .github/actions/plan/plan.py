"""What a repository wants from the shared CI, from the `[ci]` table of its `repo-tasks.toml`.

Run by the runner's own `python3`, before anything is installed, so it uses the standard library alone. Prints the
lines that go into `$GITHUB_OUTPUT`. A key it does not know, or a value of the wrong kind, fails and is named: a
declaration that is ignored in silence is a check that somebody believes in and that never runs.
"""

import json
import sys
import tomllib
from pathlib import Path
from typing import cast

_DEFAULTS: dict[str, bool | list[str]] = {
    "history": False,
    "integration": True,  # it does nothing in a repository without that tier
    "before": [],
    "after": [],
    "python": [],
    "windows": False,
}
# The end of a value of several lines, in the form `$GITHUB_OUTPUT` asks for.
_END = "END_OF_COMMANDS"


class DeclarationError(Exception):
    """The `[ci]` table says something this cannot carry out."""


def read(text: str) -> dict[str, bool | list[str]]:
    table = cast(dict[str, object], tomllib.loads(text).get("ci", {}))
    if unknown := sorted(set(table) - set(_DEFAULTS)):
        known = ", ".join(sorted(_DEFAULTS))
        raise DeclarationError(f"[ci] has no key {', '.join(unknown)}; it knows {known}")
    wants = dict(_DEFAULTS)
    for key, value in table.items():
        if isinstance(_DEFAULTS[key], bool):
            if not isinstance(value, bool):
                raise DeclarationError(f"[ci] {key} is true or false, not {value!r}")
            wants[key] = value
            continue
        items = cast(list[object], value) if isinstance(value, list) else [None]
        if not all(isinstance(item, str) and item and "\n" not in item for item in items):
            raise DeclarationError(f"[ci] {key} is a list of strings, not {value!r}")
        wants[key] = cast(list[str], items)
    return wants


def outputs(wants: dict[str, bool | list[str]]) -> str:
    unit = [{"system": "ubuntu-latest", "python": python} for python in cast(list[str], wants["python"])]
    if wants["windows"]:
        unit.append({"system": "windows-latest", "python": ""})
    lines = [f"{key}={'true' if wants[key] else 'false'}" for key in ("history", "integration")]
    lines.append(f"unit={json.dumps(unit)}")
    for key in ("before", "after"):
        lines += [f"{key}<<{_END}", *cast(list[str], wants[key]), _END]
    return "\n".join(lines) + "\n"


def main(path: Path) -> int:
    try:
        wants = read(path.read_text(encoding="utf-8") if path.is_file() else "")
    except (DeclarationError, tomllib.TOMLDecodeError) as error:
        print(f"::error file={path}::{error}", file=sys.stderr)
        return 1
    _ = sys.stdout.write(outputs(wants))
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
