"""Tests for repo_tasks.layering_probes, with each tool's report supplied as text.

What these pin is the reading of a report — a base that was not applied, a load that failed, a probe a
repo's own setting makes uninformative — and not the tools' behaviour, which `tests/integration/
test_layering_integration.py` runs for real. The reports below are trimmed from real runs on
2026-12-21 (ruff 0.16.3, dprint 0.56.1, pyrefly 1.5.3, Biome 2.6.11)."""

import json
from pathlib import Path

from invoke import MockContext, Result

from repo_tasks import configs, layering_probes
from repo_tasks.layering import BIOME, DPRINT, PYREFLY, RUFF

_RUFF_LOADED = (
    'Resolved settings for: "ruff.toml"\n'
    "linter.line_length = 120\n"
    "linter.flake8_tidy_imports.banned_api = {\n"
    "\tsrc = import the installed package,\n"
    "\tsys.path = import from the installed distribution,\n"
    "}\n"
    "linter.isort.section_order = [\n\tknown { type = future },\n\tknown { type = standard_library },\n]\n"
)
_RUFF_DEFAULTS = (
    'Resolved settings for: "ruff.toml"\nlinter.line_length = 88\n'
    "linter.isort.section_order = [\n\tknown { type = standard_library },\n]\n"
)
_RUFF = "ruff check --show-settings ruff.toml"

_DPRINT = "dprint output-resolved-config --config-discovery=ignore-descendants"
_DPRINT_LOADED = json.dumps({"markdown": {"textWrap": "always", "lineWidth": 100}, "toml": {"lineWidth": 120}})

_PYREFLY = "pyrefly --color never dump-config --full --max-files 1"
_PYREFLY_LOADED = (
    'Configuration at `pyrefly.toml`\n    preset = "strict"\n    [[sub-config]]\n'
    "    matches = 'C:\\repo\\tests\\**\\*'\n"
)
_PYREFLY_TIER_LOST = _PYREFLY_LOADED.replace("C:\\repo\\tests", "C:\\repo\\.repo-tasks\\tests")


def _everywhere(_tool: str) -> str:
    return "/usr/bin/tool"


def _nowhere(_tool: str) -> None:
    return None


def _repo(tmp_cwd: Path, *tools: str) -> None:
    """A pulled repo whose files extend their bases, for the tools named."""
    configs.pull.body(MockContext(run=True), source=None)
    for tool in {"ruff", "dprint", "pyrefly"} - set(tools):
        (tmp_cwd / {"ruff": "ruff.toml", "dprint": "dprint.json", "pyrefly": "pyrefly.toml"}[tool]).unlink(
            missing_ok=True
        )
    if "pyrefly" in tools:
        (tmp_cwd / "pyrefly.toml").write_text(
            'extends = ".repo-tasks/pyrefly-base.toml"\nproject-includes = ["src*"]\n', encoding="utf-8"
        )


def _probe(c: MockContext, tool: str) -> layering_probes.Probe:
    (probe,) = layering_probes.layering_probes(c, _everywhere)
    assert tool in probe.what
    return probe


def test_ruff_that_resolves_the_bases_settings_is_loading_it(tmp_cwd):
    _repo(tmp_cwd, "ruff")

    probe = _probe(MockContext(run={_RUFF: Result(stdout=_RUFF_LOADED)}), "ruff")

    assert probe.level == "ok"
    assert "ruff loads .repo-tasks/ruff-base.toml" in probe.what


def test_ruff_on_its_defaults_is_a_failure_because_the_file_exists_and_the_gate_still_passes(tmp_cwd):
    """The silent shape: `extend` present, the tool reading something else. Exit 0 and no message."""
    _repo(tmp_cwd, "ruff")

    probe = _probe(MockContext(run={_RUFF: Result(stdout=_RUFF_DEFAULTS)}), "ruff")

    assert probe.level == "fail"
    assert "line-length = 120" in probe.what
    assert probe.fix is not None


def test_a_failed_load_quotes_the_tools_own_message(tmp_cwd):
    _repo(tmp_cwd, "ruff")
    failed = Result(stderr="ruff failed\n  Cause: Failed to load extended configuration nope.toml\n", exited=2)

    probe = _probe(MockContext(run={_RUFF: failed}), "ruff")

    assert probe.level == "fail"
    assert "ruff failed" in probe.what
    assert "inv configs.pull" in (probe.fix or "")


def test_a_setting_the_repos_own_file_also_sets_cannot_vouch_for_the_base(tmp_cwd):
    """`line-length = 90` in ruff.toml makes the report say 90 whether or not the base loaded, so that
    sentinel is skipped, and the others still have to hold."""
    _repo(tmp_cwd, "ruff")
    (tmp_cwd / "ruff.toml").write_text('extend = ".repo-tasks/ruff-base.toml"\nline-length = 90\n', encoding="utf-8")
    report = _RUFF_LOADED.replace("line_length = 120", "line_length = 90")

    probe = _probe(MockContext(run={_RUFF: Result(stdout=report)}), "ruff")

    assert probe.level == "ok"
    assert "line-length" not in probe.what.split("resolved:")[1]


def test_ruff_with_every_sentinel_overridden_is_still_ok_on_a_clean_exit(tmp_cwd):
    _repo(tmp_cwd, "ruff")
    (tmp_cwd / "ruff.toml").write_text(
        'extend = ".repo-tasks/ruff-base.toml"\nline-length = 90\n[lint.isort]\nsection-order = ["future"]\n'
        "[lint.flake8-tidy-imports.banned-api]\n",
        encoding="utf-8",
    )

    probe = _probe(MockContext(run={_RUFF: Result(stdout=_RUFF_DEFAULTS)}), "ruff")

    assert probe.level == "warn"  # it loads, but the empty table lifts every shipped ban
    assert "leaves out:" in probe.what
    assert "sys.path" in probe.what


def test_ruff_with_the_bases_bans_restated_beside_its_own_is_ok(tmp_cwd):
    _repo(tmp_cwd, "ruff")
    base = (tmp_cwd / ".repo-tasks" / "ruff-base.toml").read_text(encoding="utf-8")
    header = "\n[lint.flake8-tidy-imports.banned-api]\n"  # the header's comment names the table too
    bans = header + base.split(header, 1)[1].split("\n[", 1)[0]
    (tmp_cwd / "ruff.toml").write_text(
        f'extend = ".repo-tasks/ruff-base.toml"\n{bans}\n"os.system" = {{ msg = "no" }}\n', encoding="utf-8"
    )

    probe = _probe(MockContext(run={_RUFF: Result(stdout=_RUFF_LOADED)}), "ruff")

    assert probe.level == "ok"


def test_dprint_that_resolves_the_bases_plugin_settings_is_loading_it(tmp_cwd):
    _repo(tmp_cwd, "dprint")

    probe = _probe(MockContext(run={_DPRINT: Result(stdout=_DPRINT_LOADED)}), "dprint")

    assert probe.level == "ok"


def test_dprint_without_the_bases_plugins_is_a_failure(tmp_cwd):
    _repo(tmp_cwd, "dprint")

    probe = _probe(MockContext(run={_DPRINT: Result(stdout=json.dumps({"json": {"lineWidth": 120}}))}), "dprint")

    assert probe.level == "fail"
    assert "markdown.textWrap" in probe.what


def test_dprint_with_a_cold_plugin_cache_is_a_warning_not_a_failure_and_never_downloads(tmp_cwd):
    """The check stays offline: it points dprint at a proxy nothing listens on, so a cold cache fails
    fast instead of fetching, and that failure is told apart from a config that does not load."""
    _repo(tmp_cwd, "dprint")
    cold = Result(
        stderr="Error resolving plugin https://plugins.dprint.dev/json-0.23.0.wasm: Error downloading", exited=12
    )
    c = MockContext(run={_DPRINT: cold})

    probe = _probe(c, "dprint")

    assert probe.level == "warn"
    assert "not verified" in probe.what
    assert "127.0.0.1" in layering_probes._NO_NETWORK["HTTPS_PROXY"]


def test_dprint_with_a_missing_base_fails_with_the_tools_message(tmp_cwd):
    _repo(tmp_cwd, "dprint")
    missing = Result(stderr="Error canonicalizing path '.repo-tasks/dprint-base.json'", exited=11)

    probe = _probe(MockContext(run={_DPRINT: missing}), "dprint")

    assert probe.level == "fail"
    assert "canonicalizing" in probe.what


def test_pyrefly_whose_tests_tier_resolves_into_the_dot_directory_is_a_failure(tmp_cwd):
    """The near-silent trap: a base written `tests/**` applies to nothing and says nothing."""
    _repo(tmp_cwd, "pyrefly")

    probe = _probe(MockContext(run={_PYREFLY: Result(stdout=_PYREFLY_TIER_LOST)}), "pyrefly")

    assert probe.level == "fail"
    assert "tests tier" in probe.what


def test_pyrefly_with_the_tests_tier_applied_is_loading_the_base(tmp_cwd):
    _repo(tmp_cwd, "pyrefly")

    assert _probe(MockContext(run={_PYREFLY: Result(stdout=_PYREFLY_LOADED)}), "pyrefly").level == "ok"


def test_a_pyrefly_child_whose_includes_match_nothing_fails_here_rather_than_exiting_zero(tmp_cwd):
    _repo(tmp_cwd, "pyrefly")
    nothing = Result(stderr="No Python files matched pattern `C:\\repo\\nope*`", exited=1)

    probe = _probe(MockContext(run={_PYREFLY: nothing}), "pyrefly")

    assert probe.level == "fail"
    assert "No Python files matched" in probe.what


def test_a_pyrefly_child_with_its_own_sub_config_is_not_blamed_for_the_tier_it_replaced(tmp_cwd):
    _repo(tmp_cwd, "pyrefly")
    (tmp_cwd / "pyrefly.toml").write_text(
        'extends = ".repo-tasks/pyrefly-base.toml"\nproject-includes = ["src*"]\n[[sub-config]]\nmatches = "x/**"\n',
        encoding="utf-8",
    )

    assert _probe(MockContext(run={_PYREFLY: Result(stdout=_PYREFLY_TIER_LOST)}), "pyrefly").level == "ok"


def test_a_tool_that_is_not_on_path_is_said_once_and_not_run(tmp_cwd):
    _repo(tmp_cwd, "ruff")

    (probe,) = layering_probes.layering_probes(MockContext(), _nowhere)

    assert probe.level == "warn"
    assert "ruff is not on PATH" in probe.what


def test_a_file_that_does_not_extend_is_not_probed_because_inactive_layering_already_says_so(tmp_cwd):
    _repo(tmp_cwd, "ruff")
    (tmp_cwd / "ruff.toml").write_text("line-length = 90\n", encoding="utf-8")

    assert layering_probes.layering_probes(MockContext(), _everywhere) == []


def test_a_missing_base_is_a_failure_without_running_the_tool(tmp_cwd):
    _repo(tmp_cwd, "ruff")
    (tmp_cwd / ".repo-tasks" / "ruff-base.toml").unlink()

    (probe,) = layering_probes.layering_probes(MockContext(), _everywhere)

    assert probe.level == "fail"
    assert "extends nothing" in probe.what
    assert probe.fix == "inv configs.pull"


def test_a_repo_that_has_not_pulled_has_nothing_to_probe(tmp_cwd):
    assert layering_probes.layering_probes(MockContext(), _everywhere) == []


# --- Biome: per declared JavaScript root ----------------------------------------------------------

_BIOME_RAGE = "npx --no-install biome rage --formatter"
_BIOME_CHECK = "npx --no-install biome check --max-diagnostics=0 --colors=off src/f.js"
_BIOME_LOADED = (
    "Biome Configuration:\n  Status:                       Loaded successfully.\n\n"
    "Formatter:\n  Indent style:                 Space\n  Indent width:                 2\n"
    "  Line width:                   120\n\nJavaScript Formatter:\n  Trailing commas:              All\n"
    "  Quote style:                  Double Quotes\n  Line width:                   unset\n"
)


def _biome_repo(tmp_cwd: Path) -> None:
    (tmp_cwd / "repo-tasks.toml").write_text('[javascript]\nroots = ["app"]\n', encoding="utf-8")
    configs.pull.body(MockContext(run=True), source=None)
    for stale in ("ruff.toml", "dprint.json", "pyrefly.toml"):
        (tmp_cwd / stale).unlink()
    (tmp_cwd / "app" / "node_modules" / ".bin").mkdir(parents=True)
    (tmp_cwd / "app" / "node_modules" / "dep").mkdir()
    (tmp_cwd / "app" / "node_modules" / "dep" / "index.js").write_text("", encoding="utf-8")
    (tmp_cwd / "app" / "src").mkdir()
    (tmp_cwd / "app" / "src" / "f.js").write_text("var a = 1\n", encoding="utf-8")


def _biome(c: MockContext) -> list[layering_probes.Probe]:
    return layering_probes.layering_probes(c, _everywhere)


def test_biome_that_loads_the_base_and_checks_files_is_fine(tmp_cwd):
    _biome_repo(tmp_cwd)
    c = MockContext(
        run={
            _BIOME_RAGE: Result(stdout=_BIOME_LOADED),
            _BIOME_CHECK: Result(stdout="Checked 3 files in 6ms.", exited=1),
        }
    )

    (probe,) = _biome(c)

    assert probe.level == "ok"
    assert "biome loads .repo-tasks/biome-base.json" in probe.what


def test_biome_reports_a_failed_load_that_it_exits_zero_on(tmp_cwd):
    """`biome rage` prints `Status: Failed to load` and exits 0, so the status line is what is read."""
    _biome_repo(tmp_cwd)
    failed = (
        "Biome Configuration:\n  Status:                       Failed to load\n"
        "  Error:                        The system cannot find the file specified.\n"
    )

    (probe,) = _biome(MockContext(run={_BIOME_RAGE: Result(stdout=failed)}))

    assert probe.level == "fail"
    assert "The system cannot find the file specified" in probe.what


def test_biome_that_ignores_a_source_file_of_its_own_root_is_a_failure_whatever_its_exit_code(tmp_cwd):
    """The trap that passed a broken file: the config loaded, nothing matched, exit 0. Asked about a
    source file by name, Biome answers `Checked 0 files` where it would have said `Checked 1 file`
    for the root, since it always checks its own biome.json."""
    _biome_repo(tmp_cwd)
    c = MockContext(
        run={_BIOME_RAGE: Result(stdout=_BIOME_LOADED), _BIOME_CHECK: Result(stdout="Checked 0 files in 1ms.")}
    )

    probes = _biome(c)

    assert [probe.level for probe in probes] == ["ok", "fail"]
    assert "biome ignores app/src/f.js" in probes[1].what


def test_a_biome_root_with_no_source_file_is_asked_only_for_its_settings(tmp_cwd):
    _biome_repo(tmp_cwd)
    (tmp_cwd / "app" / "src" / "f.js").unlink()  # node_modules still holds a .js file, which is not the root's own

    (probe,) = _biome(MockContext(run={_BIOME_RAGE: Result(stdout=_BIOME_LOADED)}))

    assert probe.level == "ok"


def test_biome_without_installed_tools_is_left_to_the_javascript_findings(tmp_cwd):
    _biome_repo(tmp_cwd)
    (tmp_cwd / "app" / "node_modules" / ".bin").rmdir()

    assert _biome(MockContext()) == []


def test_every_layer_has_a_probe_or_is_biome():
    assert set(layering_probes._PROBES) | {BIOME.tool} == {RUFF.tool, DPRINT.tool, PYREFLY.tool, BIOME.tool}
