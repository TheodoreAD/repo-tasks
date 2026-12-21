"""The JavaScript tasks run for real: real node over a fixture project.

The unit tier pins the command strings these tasks build, which cannot say whether `node --test`
accepts them. What only a real run shows is here: a test that never settles is ended by the timeout,
a `test-*.js` helper is not run as a test, and a preload reaches every file. Skipped where node or
npm is absent, so the unit tier still runs on a bare machine.
"""

import shutil
from pathlib import Path

import pytest
from invoke import Exit

from repo_tasks import javascript

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None or shutil.which("npm") is None, reason="needs node and npm"
)


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _declare(root: Path, body: str) -> None:
    _write(root / "repo-tasks.toml", f"[javascript]\n{body}\n")


_HEAD = 'import test from "node:test";\nimport assert from "node:assert/strict";\n'
_PASSING = _HEAD + 'test("adds", () => assert.equal(1 + 1, 2));\n'


def test_a_passing_tier_runs_and_names_its_slowest_file(c, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    _declare(tmp_path, 'test-dirs = ["tests/unit"]')
    _write(tmp_path / "tests/unit/a.test.js", _PASSING)
    _write(tmp_path / "tests/unit/nested/b.test.js", _PASSING)

    javascript.run_tests.body(c)

    assert "2 tests in 2 files; slowest:" in capsys.readouterr().out


def test_a_failing_test_fails_the_task_with_nodes_exit_code(c, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _declare(tmp_path, 'test-dirs = ["tests"]')
    _write(
        tmp_path / "tests/a.test.js",
        _HEAD + 'test("no", () => assert.equal(1, 2));\n',
    )

    with pytest.raises(Exit) as raised:
        javascript.run_tests.body(c)

    assert raised.value.code == 1


def test_a_test_that_never_settles_is_ended_by_the_timeout(c, tmp_path, monkeypatch):
    # Without `--test-timeout` this blocks the runner for good (measured: over two minutes).
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(javascript, "_TEST_TIMEOUT_MS", 500)
    _declare(tmp_path, 'test-dirs = ["tests"]')
    _write(
        tmp_path / "tests/a.test.js",
        'import test from "node:test";\ntest("waits", () => new Promise(() => {}));\n',
    )

    with pytest.raises(Exit) as raised:
        javascript.run_tests.body(c)

    assert raised.value.code != 0


def test_helpers_that_are_not_named_test_js_are_never_run_as_tests(c, tmp_path, monkeypatch, capsys):
    # A bare `node --test` runs `test-*.js` and everything under a `test/` folder. The tier is the
    # named directory's `*.test.js` files and nothing else.
    monkeypatch.chdir(tmp_path)
    _declare(tmp_path, 'test-dirs = ["tests"]')
    _write(tmp_path / "tests/a.test.js", _PASSING)
    _write(tmp_path / "tests/test-helper.js", 'throw new Error("a helper was run as a test");\n')
    _write(tmp_path / "tests/test/inside.js", 'throw new Error("a test/ folder was run as tests");\n')

    javascript.run_tests.body(c)

    assert "1 tests in 1 files" in capsys.readouterr().out


def test_a_declared_preload_runs_before_every_test_file(c, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _declare(tmp_path, 'test-dirs = ["tests"]\ntest-import = ["tests/support/preload.js"]')
    _write(tmp_path / "tests/support/preload.js", 'globalThis.preloaded = "yes";\n')
    _write(
        tmp_path / "tests/a.test.js",
        'import test from "node:test";\nimport assert from "node:assert/strict";\n'
        'test("sees the preload", () => assert.equal(globalThis.preloaded, "yes"));\n',
    )

    javascript.run_tests.body(c)


def test_coverage_prints_a_report_and_does_not_fail_on_a_low_number(c, tmp_path, monkeypatch, capfd):
    monkeypatch.chdir(tmp_path)
    _declare(tmp_path, 'test-dirs = ["tests"]')
    _write(tmp_path / "tests/a.test.js", _PASSING)

    javascript.coverage.body(c)

    assert "coverage report" in capfd.readouterr().out
