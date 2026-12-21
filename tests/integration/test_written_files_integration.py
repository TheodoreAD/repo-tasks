"""Files this package writes into a consumer must come out clean under this package's own
formatters — otherwise `inv configure` writes a file, the next `inv quality.fix` rewrites it, and
the next `configure` reverts it, a permanent oscillation in every consumer's `git status`.

Integration tier rather than unit because the proof is the real formatter's verdict: shfmt over
the rendered bootstrap script, dprint over the pyproject.toml `ensure_deps` edits. Both run under
the *shipped* configs (`.editorconfig` for shfmt's `space_redirects`, `dprint-base.json` extended by a
`dprint.json` for the TOML plugin), laid out in the scratch tree as `configs.pull` would, since that is
the environment the consumer runs them in.
No Docker, no network beyond dprint's already-cached plugins.
"""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from invoke import MockContext, Result

from repo_tasks import configs, layering, selfinstall

_PYPROJECT_HEAD = '[project]\nname = "x"\nversion = "0.1.0"\n\n[dependency-groups]\n'
_CONFIGS_DIR = Path(configs._source_dir(None))


def _lay_out(where: Path, layer: layering.Layer) -> None:
    """The shipped base in `.repo-tasks/` and the repo-owned stub extending it, as a pull writes them."""
    (where / ".repo-tasks").mkdir(exist_ok=True)
    shutil.copy(_CONFIGS_DIR / layer.base, where / layer.base_path)
    (where / layer.root_file).write_text(layering.stub_text(layer, Path(layer.root_file)), encoding="utf-8")


@pytest.fixture
def scratch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    shutil.copy(_CONFIGS_DIR / ".editorconfig", tmp_path / ".editorconfig")
    _lay_out(tmp_path, layering.DPRINT)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_stamp_script_is_shfmt_clean(scratch: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(selfinstall, "_installed_version", lambda name: "1.2.3")
    ls_remote = f'git ls-remote --tags --refs --sort=-v:refname {selfinstall._REPO_URL} "v*"'
    selfinstall.stamp.body(MockContext(run={ls_remote: Result(stdout="refs/tags/v1.2.3\n", exited=0)}))
    result = subprocess.run(["shfmt", "-d", "bootstrap-repo-tasks.sh"], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout


@pytest.mark.parametrize("empty_array", ["dev = []", "dev = [\n]"])
def test_ensure_deps_output_is_dprint_clean(scratch: Path, empty_array: str):
    (scratch / "pyproject.toml").write_text(f"{_PYPROJECT_HEAD}{empty_array}\n", encoding="utf-8")
    configs.ensure_deps.body(MockContext(run=Result(exited=1)))
    result = subprocess.run(["dprint", "check", "pyproject.toml"], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr


def _run_pytest_under_shipped_config(where: Path) -> subprocess.CompletedProcess[str]:
    # Derived, not copied: the canonical pytest.ini carries `anyio_mode = auto`, which `--strict-config`
    # makes fatal wherever AnyIO is absent. `where` has no uv.lock, so the derivation drops the line
    # and these tests assert on the file a consumer without AnyIO actually gets. Copying the raw file
    # would pass only because this repo's own venv happens to carry AnyIO transitively — a hidden
    # dependency on the runner's environment, which is the whole hazard the derivation addresses.
    derived = configs._derive_for_project(
        "pytest.ini", (_CONFIGS_DIR / "pytest.ini").read_text(encoding="utf-8"), where
    )
    (where / "pytest.ini").write_text(derived, encoding="utf-8")
    (where / "tests").mkdir(parents=True, exist_ok=True)
    return subprocess.run([sys.executable, "-m", "pytest"], cwd=where, capture_output=True, text=True, check=False)


def test_a_flat_tests_directory_still_runs_under_the_shipped_pytest_ini(tmp_path: Path):
    """The shipped `testpaths = tests/unit` names a directory a flat-layout repo does not have, and
    pytest's documented answer is to warn and search from the working directory instead — the
    fallback contributing/test-tiers.md relies on rather than hand-rolling.

    `filterwarnings = error` promoted that warning to a hard exit-1 crash, so a repo with a plain
    `tests/` could not run pytest at all. Real subprocess rather than a unit assertion on the file's
    text, because the thing under test is pytest's own behaviour under this exact config."""
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_thing.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    result = _run_pytest_under_shipped_config(tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 passed" in result.stdout


def test_the_shipped_pytest_ini_still_promotes_other_warnings(tmp_path: Path):
    """The other half: the testpaths ignore must be the one exception, not a hole. A test emitting
    any other warning still fails, which is what `filterwarnings = error` is for."""
    (tmp_path / "tests" / "unit").mkdir(parents=True)
    (tmp_path / "tests" / "unit" / "test_warns.py").write_text(
        "import warnings\n\n\ndef test_warns():\n    warnings.warn('deprecated', DeprecationWarning, stacklevel=1)\n",
        encoding="utf-8",
    )
    result = _run_pytest_under_shipped_config(tmp_path)
    assert result.returncode != 0, result.stdout
    assert "DeprecationWarning" in result.stdout


@pytest.mark.parametrize(
    ("statement", "flagged"),
    [
        ("import sys\n\nsys.path.insert(0, '../other/src')\n", True),
        ("import sys as s\n\ns.path.append('../other/src')\n", True),
        ("from sys import path\n\npath.append('../other/src')\n", True),
        ("import site\n\nsite.addsitedir('../other/src')\n", True),
        # The rule is about reaching a sibling distribution by path, not about reading sys.path.
        ("import sys\n\nprint(sys.executable)\n", False),
    ],
)
def test_the_shipped_ruff_config_refuses_to_reach_a_sibling_by_path(tmp_path: Path, statement: str, flagged: bool):
    """Real ruff against the shipped `ruff-base.toml`, extended, because the config is what ships and a copy of the
    rule in a unit test would pass while the shipped file said something else.

    Two distributions in one repo import each other through their installed (editable) form. A path
    insert makes the import work while the dependency stays undeclared — absent from the lock, from
    `uv sync`, and from the wheel, which then fails on the machine that installs it."""
    _lay_out(tmp_path, layering.RUFF)
    (tmp_path / "probe.py").write_text(statement, encoding="utf-8")
    result = subprocess.run(
        ["ruff", "check", "--no-cache", "probe.py"], cwd=tmp_path, capture_output=True, text=True, check=False
    )
    assert ("TID251" in result.stdout) is flagged, result.stdout
