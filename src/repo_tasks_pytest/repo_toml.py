"""`repo-tasks.toml`'s `[test]` table as this package reads it, lenient where the file is wrong: the
tasks that read it say what is wrong. No import of pytest, because `repo_tasks` imports this through
`full_speed`, and a global tool install of repo-tasks has no pytest."""

import tomllib
from pathlib import Path
from typing import cast


def read_test_table(root: Path) -> dict[str, object]:
    """The `[test]` table, empty where there is none."""
    try:
        data = tomllib.loads((root / "repo-tasks.toml").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    test = data.get("test")
    return cast(dict[str, object], test) if isinstance(test, dict) else {}
