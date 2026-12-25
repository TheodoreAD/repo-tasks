"""Full speed on Windows (`repo_tasks_pytest.full_speed`). The call is stood in for, so these run on
every OS; the last two ask the real Windows what it holds for this process."""

import subprocess
import sys
from types import SimpleNamespace
from typing import cast

import pytest

from repo_tasks import doctor, ledger, projects
from repo_tasks.refusal import Refusal
from repo_tasks_pytest import full_speed, plugin


@pytest.fixture(autouse=True)
def nothing_chosen_or_said(monkeypatch):
    monkeypatch.delenv(full_speed.ENV, raising=False)
    monkeypatch.setattr(full_speed, "_said", set[str]())


@pytest.fixture
def calls() -> list[str]:
    return []


def _ask(calls, root, *, env=None, platform="win32", answer=None, out=print):
    def call():
        calls.append("asked")
        return answer

    full_speed.run_at_full_speed(env or {}, root, platform=platform, call=call, out=out)


def test_a_windows_run_asks_unless_told_otherwise(calls, tmp_path):
    _ask(calls, tmp_path)

    assert calls == ["asked"]


def test_the_tasks_load_and_ask_where_pytest_is_not_installed(tmp_path):
    """A global tool install of repo-tasks has no pytest, and `doctor` and `ledger` import this."""
    script = (
        "import sys; sys.modules['pytest'] = None\n"
        "from pathlib import Path\n"
        "import repo_tasks\n"
        "from repo_tasks_pytest import full_speed\n"
        "full_speed.setting({}, Path())\n"
    )

    result = subprocess.run([sys.executable, "-c", script], cwd=tmp_path, capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stderr


def test_another_system_is_left_alone(calls, tmp_path):
    _ask(calls, tmp_path, platform="linux")

    assert calls == []


@pytest.mark.parametrize(
    ("variable", "file", "asked"),
    [
        ("0", "", False),
        ("off", "full-speed = true", False),
        ("", "full-speed = false", False),
        ("1", "full-speed = false", True),
        ("", "full-speed = true", True),
        ("", 'full-speed = "no"', True),  # not a boolean: the plugin ignores it
        ("maybe", "", True),
    ],
)
def test_the_variable_wins_over_the_file_and_the_default_is_on(calls, tmp_path, variable, file, asked):
    (tmp_path / "repo-tasks.toml").write_text(f"[test]\n{file}\n", encoding="utf-8")

    _ask(calls, tmp_path, env={full_speed.ENV: variable})

    assert bool(calls) is asked


def test_a_refusal_is_said_once_and_stops_nothing(calls, tmp_path):
    said: list[str] = []

    _ask(calls, tmp_path, answer="error 87", out=said.append)
    _ask(calls, tmp_path, answer="error 87", out=said.append)

    assert len(said) == 1
    assert "error 87" in said[0]


def test_a_call_that_raises_is_said_and_stops_nothing(tmp_path):
    said: list[str] = []

    def call():
        raise OSError("no such function")

    full_speed.run_at_full_speed({}, tmp_path, platform="win32", call=call, out=said.append)

    assert "no such function" in said[0]


def test_the_plugin_asks_before_the_conftests_load_in_every_process(monkeypatch, tmp_path):
    asked: list[object] = []
    monkeypatch.setattr(full_speed, "run_at_full_speed", lambda **kwargs: asked.append(kwargs["root"]))

    worker = SimpleNamespace(rootpath=tmp_path, workerinput={})
    plugin.pytest_load_initial_conftests(cast(pytest.Config, worker))

    assert asked == [tmp_path]


def test_a_heavy_task_asks_whether_or_not_the_ledger_is_on(monkeypatch):
    asked: list[str] = []
    monkeypatch.setattr(ledger, "run_at_full_speed", lambda: asked.append("asked"))

    with ledger.slot("maps.lint", want=1):
        pass

    assert asked == ["asked"]


def test_the_tasks_refuse_a_setting_that_is_not_a_boolean(tmp_path):
    (tmp_path / "repo-tasks.toml").write_text('[test]\nfull-speed = "no"\n', encoding="utf-8")

    with pytest.raises(Refusal, match="full-speed must be true or false"):
        projects.selection_rules(tmp_path)


def test_the_setting_is_not_an_unknown_key(tmp_path):
    (tmp_path / "repo-tasks.toml").write_text("[test]\nfull-speed = false\n", encoding="utf-8")

    assert projects.selection_rules(tmp_path).unknown == ()


def test_doctor_says_whether_it_is_on_and_why(tmp_cwd, monkeypatch):
    monkeypatch.setenv(full_speed.ENV, "0")

    (found,) = doctor._full_speed_findings("win32")

    assert found.what.endswith("off, by REPO_TASKS_FULL_SPEED=0")
    assert doctor._full_speed_findings("linux") == []


def _throttling() -> list[int]:
    """What Windows holds for this process: version, what is ours to say, what is throttled."""
    import ctypes  # noqa: PLC0415
    from ctypes import wintypes  # noqa: PLC0415

    # pyrefly: ignore[missing-attribute]
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.GetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    state = (wintypes.ULONG * 3)(1, 0, 0)
    assert kernel32.GetProcessInformation(kernel32.GetCurrentProcess(), 4, ctypes.byref(state), ctypes.sizeof(state))
    return list(state)


@pytest.mark.skipif(sys.platform != "win32", reason="power throttling is Windows'")
def test_windows_holds_no_throttling_after_the_call():
    assert full_speed.unthrottle() is None
    assert _throttling() == [1, 1, 0]


@pytest.mark.skipif(sys.platform != "win32", reason="power throttling is Windows'")
def test_the_plugin_has_already_asked_for_this_very_run(request: pytest.FixtureRequest):
    """An xdist worker too, where the run has them: nothing here calls anything first. The fixture
    above has cleared the variable, so only the repo's file could have said no."""
    if not full_speed.setting({}, request.config.rootpath)[0]:
        pytest.skip("switched off in repo-tasks.toml")
    assert _throttling() == [1, 1, 0]
