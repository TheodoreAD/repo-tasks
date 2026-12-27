"""The four layered tools, run for real against a tree laid out the way `configs.pull` writes it.

The unit tier proves this package's half: what the stubs say, how a file that does not extend is told
from one that does, how a report is read. It cannot prove the tool applies the base, and a base that
exists while the tool reads something else is the failure the whole layering design is built around:
three silent passes measured on 2026-12-21 (contributing/config-layering.md). So each tool is asked
here, and `inv doctor`'s probes are run against the real tools in both directions — the base applied,
and a base broken in the way that does not stop the tool.

Integration tier, with no Docker: real subprocesses of tools in this repo's own dev group, and
dprint's already-cached plugins (the same assumption as test_written_files_integration.py). Biome is an
npm package and is not in the dev group, so its case runs only where a `biome` binary is on PATH."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from invoke import Context

from repo_tasks import configs, layering, layering_probes

_CONFIGS_DIR = Path(configs._source_dir(None))


def _write(path: Path, text: str) -> None:
    """LF, whatever the platform: dprint compares line endings, and a CRLF file is an unformatted one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


@pytest.fixture(autouse=True)
def _venv_tools_on_path(monkeypatch: pytest.MonkeyPatch) -> None:
    """The interpreter's own scripts directory first, so `ruff`, `dprint` and `pyrefly` are the pinned
    ones from the dev group and not whatever the machine has."""
    monkeypatch.setenv("PATH", f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A pulled, migrated repo: bases in `.repo-tasks/`, ruff and dprint stubs, and a pyrefly.toml of
    the shape `typecheck.adopt` writes."""
    monkeypatch.chdir(tmp_path)
    for layer in (layering.RUFF, layering.DPRINT, layering.PYREFLY):
        _write(tmp_path / layer.base_path, (_CONFIGS_DIR / layer.base).read_text(encoding="utf-8"))
    _write(tmp_path / "ruff.toml", layering.stub_text(layering.RUFF, Path("ruff.toml")))
    _write(tmp_path / "dprint.json", layering.stub_text(layering.DPRINT, Path("dprint.json")))
    _write(
        tmp_path / "pyrefly.toml",
        'extends = ".repo-tasks/pyrefly-base.toml"\nproject-includes = ["src*", "tests*"]\npython-version = "3.12"\n',
    )
    _write(tmp_path / "pyproject.toml", '[project]\nname = "x"\nversion = "0"\nrequires-python = ">=3.12"\n')
    _write(tmp_path / "src" / "a.py", "x: int = 1\n")
    _write(tmp_path / "tests" / "t.py", "def f(x):\n    return x\n")
    return tmp_path


def _run(*command: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    """The tool's own words, without colour: dprint colours its count even into a pipe on some machines,
    which puts escape codes between "Found" and "1"."""
    env = {**os.environ, "NO_COLOR": "1"}
    return subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True, check=False)


def test_ruff_applies_the_extended_base(repo: Path):
    shown = _run("ruff", "check", "--show-settings", "ruff.toml", cwd=repo)

    assert shown.returncode == 0, shown.stderr
    assert "linter.line_length = 120" in shown.stdout
    assert "sys.path" in shown.stdout  # the base's banned-api table, which ruff.toml itself never mentions


def test_dprint_applies_the_extended_base(repo: Path):
    """The base's `markdown.textWrap = "always"`: dprint's own default keeps a paragraph as written, so
    a long line it wants rewrapped is the base applied. Only that file is reported, which also says the
    stubs themselves are what dprint formats them to."""
    _write(repo / "notes.md", f"# Notes\n\n{'word ' * 60}\n")

    checked = _run("dprint", "check", "--config-discovery=ignore-descendants", cwd=repo)

    assert checked.returncode != 0
    assert "notes.md" in checked.stdout
    assert "Found 1 not formatted file" in checked.stderr


def test_ruff_and_dprint_stay_out_of_another_sessions_worktree(repo: Path, monkeypatch: pytest.MonkeyPatch):
    """With no git ignore file naming the folder, as on a machine that has no global one: the shipped
    bases alone keep a run in the main checkout off another session's files."""
    for name in ("HOME", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(name, str(repo / "nobody"))
    worktree = repo / ".claude" / "worktrees" / "other"
    _write(worktree / "bad.md", "*   a\n")
    _write(worktree / "bad.py", "import os\n")

    linted = _run("ruff", "check", ".", cwd=repo)
    formatted = _run("dprint", "check", "--config-discovery=ignore-descendants", cwd=repo)

    assert linted.returncode == 0, linted.stdout + linted.stderr
    assert "bad.md" not in formatted.stdout + formatted.stderr


def test_pyrefly_applies_the_tests_tier_from_the_dot_directory(repo: Path):
    """`tests/t.py` has an untyped parameter that the strict preset rejects everywhere but the tier."""
    checked = _run("pyrefly", "--color", "never", "check", cwd=repo)

    assert checked.returncode == 0, checked.stdout + checked.stderr


def test_doctors_probes_confirm_every_tool_loads_its_base(repo: Path):
    probes = layering_probes.layering_probes(Context(), shutil.which)

    assert [(p.level, p.what) for p in probes if p.level != "ok"] == []
    assert len(probes) == 3


def test_doctors_probes_catch_a_base_that_exists_and_applies_nothing(repo: Path):
    """The silent shape. The tests tier written for the repo root resolves to `.repo-tasks/tests/**`:
    pyrefly loads the file, exits 0, and never applies it."""
    base = repo / ".repo-tasks" / "pyrefly-base.toml"
    _write(base, base.read_text(encoding="utf-8").replace('"../tests/**"', '"tests/**"'))

    (probe,) = [p for p in layering_probes.layering_probes(Context(), shutil.which) if "pyrefly" in p.what]

    assert probe.level == "fail"
    assert "tests tier" in probe.what


def test_doctors_probes_catch_a_base_the_tool_cannot_read(repo: Path):
    _write(repo / ".repo-tasks" / "ruff-base.toml", "this is = not toml =\n")

    (probe,) = [p for p in layering_probes.layering_probes(Context(), shutil.which) if "ruff" in p.what]

    assert probe.level == "fail"
    assert "ruff cannot load its config" in probe.what


@pytest.mark.skipif(shutil.which("biome") is None, reason="Biome is an npm package, not in the dev group")
def test_biome_applies_the_extended_base(repo: Path):
    _write(repo / "biome.json", layering.stub_text(layering.BIOME, Path("biome.json")))
    _write(repo / layering.BIOME.base_path, (_CONFIGS_DIR / layering.BIOME.base).read_text(encoding="utf-8"))

    rage = _run("biome", "rage", "--formatter", cwd=repo)

    assert "Loaded successfully" in rage.stdout
    assert "Line width:                   120" in rage.stdout
