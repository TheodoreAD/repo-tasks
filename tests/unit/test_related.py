"""Tests for repo_tasks.related, the pure selector, against small trees written under tmp_path.

The tree below has one chain three modules deep (`top` -> `mid` -> `leaf`, tested through `top`),
one module only a name connects to its test (`solo`), one that nothing reaches (`orphan`), and one
a test loads by string (`dyn`). Each case changes one thing and asserts what is selected and why,
and each fall-back asserts that the file which caused it is named — the half of the contract a
selector cannot get wrong silently."""

from pathlib import Path

import pytest

from repo_tasks import projects
from repo_tasks.related import (
    Coupling,
    Rules,
    explain_lines,
    find_misses,
    heavy_problems,
    outside_selection,
    resolve_heavy,
    rules_problems,
    scope_lines,
    select,
    select_everything,
    summary_line,
    wide_causes,
)

_LEAF = "src/pkg/leaf.py"
_MID = "src/pkg/mid.py"
_TOP = "src/pkg/top.py"
_TEST_TOP = "tests/unit/test_top.py"
_TEST_OTHER = "tests/unit/test_other.py"
_TEST_SOLO = "tests/unit/test_solo.py"
_TEST_DOCS = "tests/unit/test_docs.py"
_TEST_LOADER = "tests/unit/test_loader.py"

_TREE = {
    "src/pkg/__init__.py": '"""pkg"""\n',
    _LEAF: "VALUE = 1\n",
    _MID: "from .leaf import VALUE\n",
    _TOP: "from pkg.mid import VALUE\n",
    "src/pkg/other.py": "OTHER = 2\n",
    "src/pkg/solo.py": "SOLO = 3\n",
    "src/pkg/orphan.py": "ORPHAN = 4\n",
    "src/pkg/dyn.py": "DYN = 5\n",
    "tests/__init__.py": "",
    "tests/unit/__init__.py": "",
    _TEST_TOP: "from pkg import top\n\n\ndef test_top():\n    assert top.VALUE\n",
    _TEST_OTHER: "from pkg.other import OTHER\n\n\ndef test_other():\n    assert OTHER\n",
    _TEST_SOLO: "def test_solo():\n    pass\n",
    _TEST_DOCS: 'README = "README.md"\n\n\ndef test_docs():\n    assert README\n',
    _TEST_LOADER: 'import importlib\n\n\ndef test_loader():\n    importlib.import_module("pkg.dyn")\n',
    "README.md": "# readme\n",
}

_ALL_TESTS = tuple(sorted(path for path in _TREE if path.startswith("tests/unit/test_")))


def _write(root: Path, files: dict[str, str]) -> None:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    _write(tmp_path, _TREE)
    return tmp_path


def test_a_changed_test_selects_itself_and_only_itself(tree):
    selection = select(tree, [_TEST_OTHER])
    assert selection.tests == (_TEST_OTHER,)
    assert selection.reasons[_TEST_OTHER] == {_TEST_OTHER: "test changed"}
    assert selection.fallback is None


def test_a_changed_module_selects_the_test_that_imports_it_directly(tree):
    selection = select(tree, ["src/pkg/other.py"])
    assert selection.tests == (_TEST_OTHER,)
    assert selection.reasons["src/pkg/other.py"][_TEST_OTHER] == "direct import of src/pkg/other.py"


def test_a_change_two_import_hops_away_reaches_the_test(tree):
    # test_top -> top -> mid: the test never mentions `mid`.
    selection = select(tree, [_MID])
    assert selection.tests == (_TEST_TOP,)
    assert "2 hops" in selection.reasons[_MID][_TEST_TOP]


def test_the_closure_is_transitive_and_not_cut_to_one_hop(tree):
    """The pin on the main risk. `leaf` is imported by `mid` alone, so a closure of one hop selects
    no test for it at all — a green run on a change that breaks `test_top`. Three hops here, and
    this fails the moment the walk stops short of them."""
    selection = select(tree, [_LEAF])
    assert _TEST_TOP in selection.tests
    assert "3 hops" in selection.reasons[_LEAF][_TEST_TOP]
    assert selection.indirect == ()


def test_a_leaf_change_selects_fewer_than_every_test(tree):
    # The other half of the same risk: a selector that always answers "everything" is safe and
    # useless.
    selection = select(tree, [_LEAF])
    assert len(selection.tests) < selection.total
    assert _TEST_OTHER not in selection.tests


def test_a_module_is_covered_by_the_test_named_for_it(tree):
    selection = select(tree, ["src/pkg/solo.py"])
    assert selection.tests == (_TEST_SOLO,)
    assert selection.reasons["src/pkg/solo.py"][_TEST_SOLO] == "named for src/pkg/solo.py"


def test_a_package_init_is_covered_by_test_init(tree):
    _write(tree, {"tests/unit/test_init.py": "def test_init():\n    pass\n"})
    # `__init__` is imported by everything under it, so the importers come too; the name is the
    # point here.
    selection = select(tree, ["src/pkg/__init__.py"])
    assert selection.reasons["src/pkg/__init__.py"]["tests/unit/test_init.py"] == "named for src/pkg/__init__.py"


def test_importing_a_package_init_reaches_every_importer_of_its_modules(tree):
    # `from pkg import top` runs pkg/__init__.py, so a change there can break any test under pkg.
    selection = select(tree, ["src/pkg/__init__.py"])
    assert {_TEST_TOP, _TEST_OTHER} <= set(selection.tests)


def test_relative_imports_resolve_against_the_package(tree):
    # `mid` imports `.leaf` and nothing else names `leaf`; the edge exists only if `.leaf` resolved.
    selection = select(tree, [_LEAF])
    assert _MID in selection.reasons[_LEAF][_TEST_TOP]


@pytest.mark.parametrize(
    ("changed", "named"),
    [
        ("pyproject.toml", "pyproject.toml"),
        ("uv.lock", "uv.lock"),
        ("pytest.ini", "pytest.ini"),
        ("tests/unit/conftest.py", "tests/unit/conftest.py"),
        ("src/pkg/conftest.py", "src/pkg/conftest.py"),
        ("src/pkg/gone.py", "src/pkg/gone.py"),
        ("docs/unmentioned.md", "docs/unmentioned.md"),
    ],
    ids=["pyproject", "lock", "pytest-ini", "tests-conftest", "nested-conftest", "deleted-source", "unmentioned-doc"],
)
def test_what_cannot_be_attributed_falls_back_to_every_test_and_names_the_file(tree, changed, named):
    selection = select(tree, [changed])
    assert selection.everything
    assert selection.tests == _ALL_TESTS
    assert selection.fallback is not None
    assert named in selection.fallback


def test_a_renamed_source_file_falls_back_through_its_old_path(tree):
    # `git diff --no-renames` lists the old path and the new one; the old one is gone from disk.
    (tree / "src/pkg/solo.py").rename(tree / "src/pkg/renamed.py")
    selection = select(tree, ["src/pkg/solo.py", "src/pkg/renamed.py"])
    assert selection.fallback is not None
    assert "src/pkg/solo.py was deleted or renamed" in selection.fallback


def test_a_file_that_does_not_parse_falls_back_and_names_it(tree):
    _write(tree, {"src/pkg/broken.py": "def (\n"})
    selection = select(tree, ["src/pkg/broken.py"])
    assert selection.tests == _ALL_TESTS
    assert selection.fallback is not None
    assert "src/pkg/broken.py does not parse" in selection.fallback


def test_a_broken_file_nobody_changed_still_means_the_graph_cannot_be_trusted(tree):
    _write(tree, {"tests/unit/helpers.py": "class (\n"})
    selection = select(tree, ["src/pkg/other.py"])
    assert selection.fallback is not None
    assert "tests/unit/helpers.py" in selection.fallback


def test_more_than_one_trigger_is_counted_after_the_first_is_named(tree):
    selection = select(tree, ["pyproject.toml", "uv.lock"])
    assert selection.fallback is not None
    assert selection.fallback.startswith("pyproject.toml")
    assert "(and 1 more)" in selection.fallback


def test_a_non_python_file_a_test_mentions_selects_that_test_and_does_not_fall_back(tree):
    selection = select(tree, ["README.md"])
    assert selection.tests == (_TEST_DOCS,)
    assert selection.fallback is None
    assert selection.reasons["README.md"][_TEST_DOCS].startswith("text mention of ")


def test_a_deleted_test_selects_nothing_and_is_not_a_fallback(tree):
    (tree / _TEST_SOLO).unlink()
    selection = select(tree, [_TEST_SOLO])
    assert selection.fallback is None
    assert selection.tests == ()
    assert selection.unattributed == ()


def test_a_module_loaded_by_string_is_reported_unattributed_not_dropped(tree):
    # importlib.import_module("pkg.dyn") is invisible to an ast walk. The file must land in
    # `unattributed`, which --explain prints, rather than nowhere.
    selection = select(tree, ["src/pkg/dyn.py"])
    assert selection.unattributed == ("src/pkg/dyn.py",)
    assert selection.tests == ()
    assert selection.fallback is None


def test_a_module_no_test_reaches_is_unattributed(tree):
    selection = select(tree, ["src/pkg/orphan.py"])
    assert selection.unattributed == ("src/pkg/orphan.py",)


def test_a_depth_bound_reports_what_it_cut_instead_of_dropping_it(tree):
    selection = select(tree, [_LEAF], depth=1)
    assert selection.tests == ()
    assert selection.indirect == (_TEST_TOP,)
    assert "beyond depth:\n  " + _TEST_TOP in "\n".join(explain_lines(selection))


def test_a_test_reached_in_range_by_another_file_is_not_called_indirect(tree):
    selection = select(tree, [_LEAF, _TOP], depth=1)
    assert _TEST_TOP in selection.tests
    assert selection.indirect == ()


def test_the_integration_tier_is_not_selected_and_its_change_is_listed_as_outside_the_tier(tree):
    _write(tree, {"tests/integration/test_slow.py": "from pkg.other import OTHER\n"})
    selection = select(tree, ["src/pkg/other.py", "tests/integration/test_slow.py"])
    assert selection.tests == (_TEST_OTHER,)
    assert selection.out_of_tier == ("tests/integration/test_slow.py",)
    assert selection.unattributed == ()
    assert selection.fallback is None
    text = "\n".join(explain_lines(selection))
    assert "tests/integration/test_slow.py\n  (outside the unit tier: not run here)" in text
    assert "outside the unit tier:\n  tests/integration/test_slow.py" in text


def test_a_conftest_in_another_tier_cannot_reach_the_unit_tests_and_does_not_fall_back(tree):
    _write(tree, {"tests/integration/conftest.py": "import pytest\n"})
    selection = select(tree, ["tests/integration/conftest.py"])
    assert selection.fallback is None
    assert selection.out_of_tier == ("tests/integration/conftest.py",)


@pytest.mark.parametrize("path", ["tests/conftest.py", "tests/unit/conftest.py", "tests/unit/sub/conftest.py"])
def test_a_conftest_at_or_above_the_tier_still_falls_back(tree, path):
    _write(tree, {path: "import pytest\n"})
    assert select(tree, [path]).fallback is not None


def test_a_helper_in_the_tier_that_no_test_imports_falls_back_because_it_may_load_by_name(tree):
    _write(tree, {"tests/unit/plugin.py": "X = 1\n"})
    selection = select(tree, ["tests/unit/plugin.py"])
    assert selection.fallback is not None
    assert "tests/unit/plugin.py is a helper under tests/unit that no test imports" in selection.fallback
    assert selection.tests == _ALL_TESTS


def test_a_source_module_no_test_imports_is_reported_and_not_a_fallback(tree):
    # The other half of the line above: only a helper in the tier may be loaded by pytest itself.
    selection = select(tree, ["src/pkg/orphan.py"])
    assert selection.fallback is None
    assert selection.unattributed == ("src/pkg/orphan.py",)


def test_a_flat_tests_directory_is_the_tier_when_there_is_no_unit_directory(tmp_path):
    _write(
        tmp_path,
        {
            "src/pkg/__init__.py": "",
            "src/pkg/thing.py": "THING = 1\n",
            "tests/test_thing_behaviour.py": "from pkg.thing import THING\n",
        },
    )
    selection = select(tmp_path, ["src/pkg/thing.py"])
    assert selection.tests == ("tests/test_thing_behaviour.py",)


def test_a_helper_module_under_tests_reaches_the_tests_that_import_it(tree):
    # With the default `prepend` import mode a bare `import support` finds tests/unit/support.py.
    _write(
        tree,
        {
            "tests/unit/support.py": "HELPER = 1\n",
            "tests/unit/test_uses_support.py": "import support\n",
        },
    )
    selection = select(tree, ["tests/unit/support.py"])
    assert selection.tests == ("tests/unit/test_uses_support.py",)


def test_no_changed_files_select_nothing(tree):
    selection = select(tree, [])
    assert selection.tests == ()
    assert selection.fallback is None
    assert summary_line(selection) == "no changed files, nothing to run"


def test_select_everything_is_a_fallback_shaped_selection(tree):
    selection = select_everything(tree, "no merge base with main")
    assert selection.tests == _ALL_TESTS
    assert selection.everything
    assert "no merge base with main" in summary_line(selection)


def test_the_summary_line_says_what_was_selected(tree):
    assert summary_line(select(tree, [_LEAF])) == "1 of 5 test files, for 1 changed file"


def test_the_summary_line_counts_what_it_could_not_attribute(tree):
    line = summary_line(select(tree, ["src/pkg/other.py", "src/pkg/orphan.py"]))
    assert "1 unattributed" in line


def test_the_summary_line_names_the_file_that_forced_a_fallback(tree):
    line = summary_line(select(tree, ["uv.lock"]))
    assert line.startswith("every test (5)")
    assert "uv.lock" in line


def test_explain_lists_each_file_its_tests_and_both_trailing_lists(tree):
    lines = explain_lines(select(tree, ["src/pkg/solo.py", "src/pkg/orphan.py"]))
    text = "\n".join(lines)
    assert "src/pkg/solo.py\n  tests/unit/test_solo.py  <- named for src/pkg/solo.py" in text
    assert "src/pkg/orphan.py\n  (no test)" in text
    assert "unattributed:\n  src/pkg/orphan.py" in text
    assert lines[-6:] == [
        "beyond depth:",
        "  none",
        "outside the unit tier:",
        "  none",
        "skipped heavy:",
        "  none",
    ]


def test_explain_names_the_kind_of_each_reason(tree):
    text = "\n".join(
        explain_lines(select(tree, [_LEAF, _MID, "src/pkg/solo.py", "README.md", "tests/unit/test_other.py"]))
    )
    assert f"{_TEST_TOP}  <- transitive import of {_LEAF} via src/pkg/top.py -> src/pkg/mid.py (3 hops)" in text
    assert f"{_TEST_TOP}  <- transitive import of {_MID} via src/pkg/top.py (2 hops)" in text
    assert f"{_TEST_SOLO}  <- named for src/pkg/solo.py" in text
    assert f"{_TEST_DOCS}  <- text mention of README.md" in text
    assert f"{_TEST_OTHER}  <- test changed" in text


def test_a_direct_import_is_called_direct(tree):
    selection = select(tree, ["src/pkg/other.py"])
    assert selection.reasons["src/pkg/other.py"][_TEST_OTHER].startswith("direct import of ")


def test_explain_says_why_a_depth_bound_cut_each_test(tree):
    selection = select(tree, [_LEAF], depth=1)
    assert selection.cut_reasons[_TEST_TOP] == (
        f"beyond depth 1: transitive import of {_LEAF} via src/pkg/top.py -> src/pkg/mid.py (3 hops)"
    )
    text = "\n".join(explain_lines(selection))
    assert f"beyond depth:\n  {_TEST_TOP}  <- beyond depth 1: transitive import of {_LEAF}" in text


def test_explain_says_a_fallback_file_forced_every_test_instead_of_no_test(tree):
    lines = explain_lines(select(tree, ["uv.lock", "docs/unmentioned.md"]))
    assert "uv.lock\n  (every test, because it changed (configuration every test runs under))" in "\n".join(lines)
    assert "docs/unmentioned.md\n  (every test, because it is not mapped to any test" in "\n".join(lines)
    assert "(no test)" not in lines


def test_explain_still_says_no_test_for_a_file_that_only_nothing_reaches(tree):
    assert "  (no test)" in explain_lines(select(tree, ["src/pkg/orphan.py"]))


def test_explain_prints_none_for_an_empty_unattributed_list(tree):
    text = "\n".join(explain_lines(select(tree, ["src/pkg/solo.py"])))
    tail = "unattributed:\n  none\nbeyond depth:\n  none\noutside the unit tier:\n  none\nskipped heavy:\n  none"
    assert tail in text


def test_the_summary_line_says_when_a_change_selects_nothing(tree):
    _write(tree, {"tests/integration/test_slow.py": "X = 1\n"})
    line = summary_line(select(tree, ["tests/integration/test_slow.py"]))
    assert line == "0 of 5 test files, for 1 changed file, nothing to run; 1 outside the unit tier"


def test_what_the_selection_left_out_is_every_other_test_of_the_tier(tree):
    selection = select(tree, ["src/pkg/solo.py"])
    assert outside_selection(tree, selection) == tuple(test for test in _ALL_TESTS if test != _TEST_SOLO)


def test_a_failure_outside_the_selection_is_a_miss_naming_the_file_its_text_names(tree):
    # test_loader loads pkg.dyn by string: no import links them, but the text names the module.
    selection = select(tree, ["src/pkg/dyn.py"])
    (miss,) = find_misses(tree, selection, [_TEST_LOADER])
    assert miss.test == _TEST_LOADER
    assert miss.suspects == ("src/pkg/dyn.py",)
    assert "names pkg.dyn" in miss.basis
    assert "no import shows it" in miss.basis


def test_a_miss_blames_a_file_a_test_reads_by_path_when_another_rule_already_covered_the_file(tree):
    # `_mentions` only runs for a file nothing else reached, so a test that reads solo.py by path
    # is not selected once test_solo is: exactly the miss `--verify` exists to show.
    _write(tree, {"tests/unit/test_reads_solo.py": 'PATH = "src/pkg/solo.py"\n'})
    selection = select(tree, ["src/pkg/solo.py"])
    assert selection.tests == (_TEST_SOLO,)
    (miss,) = find_misses(tree, selection, ["tests/unit/test_reads_solo.py"])
    assert miss.suspects == ("src/pkg/solo.py",)
    assert "names src/pkg/solo.py" in miss.basis


def test_a_miss_with_nothing_named_blames_the_files_no_rule_mapped(tree):
    selection = select(tree, ["src/pkg/orphan.py", "src/pkg/solo.py"])
    (miss,) = find_misses(tree, selection, [_TEST_OTHER])
    assert miss.suspects == ("src/pkg/orphan.py",)
    assert miss.basis == "no rule maps the file to any test"


def test_a_miss_where_every_file_selected_something_blames_them_all_and_says_so(tree):
    selection = select(tree, ["src/pkg/solo.py", "src/pkg/other.py"])
    (miss,) = find_misses(tree, selection, [_TEST_LOADER])
    assert miss.suspects == ("src/pkg/other.py", "src/pkg/solo.py")
    assert "every changed file selected some test" in miss.basis


def test_a_failing_test_the_selection_did_contain_is_not_a_miss(tree):
    selection = select(tree, ["src/pkg/solo.py"])
    assert find_misses(tree, selection, [_TEST_SOLO]) == []


def test_a_failing_test_is_reported_once_however_many_times_it_failed(tree):
    selection = select(tree, ["src/pkg/solo.py"])
    assert len(find_misses(tree, selection, [_TEST_LOADER, _TEST_LOADER])) == 1


def test_a_test_file_that_cannot_be_read_is_still_a_miss(tree):
    selection = select(tree, ["src/pkg/solo.py"])
    (miss,) = find_misses(tree, selection, ["tests/unit/test_gone.py"])
    assert miss.test == "tests/unit/test_gone.py"
    assert miss.suspects == ("src/pkg/solo.py",)


# A heavy test that imports the whole package, and one named for a module of it.
_TEST_BIG = "tests/unit/test_big.py"
_TEST_OTHER_HEAVY = "tests/unit/test_other_heavy.py"


@pytest.fixture
def heavy_tree(tree: Path) -> Path:
    _write(
        tree,
        {
            _TEST_BIG: "from pkg import top, other\n\n\ndef test_big():\n    pass\n",
            _TEST_OTHER_HEAVY: "from pkg.other import OTHER\n",
        },
    )
    return tree


_HEAVY = frozenset({_TEST_BIG, _TEST_OTHER_HEAVY})


def test_a_heavy_test_reached_only_by_an_import_is_skipped_and_says_so(heavy_tree):
    selection = select(heavy_tree, ["src/pkg/other.py"], heavy=_HEAVY)
    assert selection.tests == (_TEST_OTHER,)
    assert set(selection.skipped_heavy) == _HEAVY
    assert selection.skipped_heavy[_TEST_BIG].startswith("direct import of src/pkg/other.py; heavy, runs in")
    assert selection.fallback is None


def test_a_heavy_test_that_changed_runs(heavy_tree):
    selection = select(heavy_tree, [_TEST_BIG], heavy=_HEAVY)
    assert selection.tests == (_TEST_BIG,)
    assert selection.skipped_heavy == {}


def test_a_heavy_test_named_for_the_changed_module_runs_even_though_it_imports_it(heavy_tree):
    # `test_other_heavy.py` imports other.py as well as being named for it; the name makes it the
    # module's own area, and an import never makes a heavy test run on its own.
    _write(heavy_tree, {"tests/unit/test_other.py": "def test_other():\n    pass\n"})
    selection = select(heavy_tree, ["src/pkg/other.py"], heavy=frozenset({"tests/unit/test_other.py"}))
    assert "tests/unit/test_other.py" in selection.tests
    assert selection.skipped_heavy == {}


def test_a_heavy_test_that_mentions_the_changed_file_runs(heavy_tree):
    _write(heavy_tree, {"tests/unit/test_readme_heavy.py": 'README = "README.md"\n'})
    selection = select(heavy_tree, ["README.md"], heavy=frozenset({"tests/unit/test_readme_heavy.py"}))
    assert "tests/unit/test_readme_heavy.py" in selection.tests


def test_all_heavy_runs_what_would_have_been_skipped(heavy_tree):
    selection = select(heavy_tree, ["src/pkg/other.py"], heavy=_HEAVY, include_heavy=True)
    assert set(selection.tests) >= _HEAVY
    assert selection.skipped_heavy == {}


def test_a_heavy_test_another_file_selects_by_its_own_area_is_not_skipped(heavy_tree):
    selection = select(heavy_tree, ["src/pkg/other.py", _TEST_BIG], heavy=_HEAVY)
    assert _TEST_BIG in selection.tests
    assert _TEST_BIG not in selection.skipped_heavy


def test_a_file_whose_only_tests_are_heavy_has_tests_and_is_not_unattributed(heavy_tree):
    _write(
        heavy_tree,
        {"src/pkg/rare.py": "RARE = 1\n", "tests/unit/test_rare_heavy.py": "from pkg.rare import RARE\n"},
    )
    selection = select(heavy_tree, ["src/pkg/rare.py"], heavy=frozenset({"tests/unit/test_rare_heavy.py"}))
    assert selection.tests == ()
    assert selection.unattributed == ()
    assert "tests/unit/test_rare_heavy.py" in selection.skipped_heavy


def test_a_fallback_runs_the_heavy_tests_too(heavy_tree):
    selection = select(heavy_tree, ["uv.lock"], heavy=_HEAVY)
    assert selection.everything
    assert set(selection.tests) >= _HEAVY
    assert selection.skipped_heavy == {}


def test_a_repo_with_no_heavy_list_skips_nothing(heavy_tree):
    selection = select(heavy_tree, ["src/pkg/other.py"])
    assert set(selection.tests) >= _HEAVY


def test_explain_lists_each_heavy_test_under_its_file_and_in_its_own_list(heavy_tree):
    lines = explain_lines(select(heavy_tree, ["src/pkg/other.py"], heavy=_HEAVY))
    text = "\n".join(lines)
    assert f"  {_TEST_BIG}  <- direct import of src/pkg/other.py; heavy, runs in the full gate" in text
    assert f"skipped heavy:\n  {_TEST_BIG}  <- direct import" in text
    assert "(no test)" not in lines
    assert "2 heavy skipped (--all-heavy runs them)" in lines[0]


def test_the_heavy_tests_a_selection_skips_are_what_verify_runs(heavy_tree):
    selection = select(heavy_tree, ["src/pkg/other.py"], heavy=_HEAVY)
    assert set(outside_selection(heavy_tree, selection)) >= _HEAVY


def test_a_heavy_entry_resolves_as_a_path_or_a_glob_over_the_unit_tier(heavy_tree):
    files, unmatched = resolve_heavy(heavy_tree, ["tests/unit/test_big.py", "tests/unit/test_*_heavy.py"])
    assert files == _HEAVY
    assert unmatched == ()


def test_the_double_star_crosses_directories(heavy_tree):
    _write(heavy_tree, {"tests/unit/slow/test_deep.py": "def test_deep():\n    pass\n"})
    files, _ = resolve_heavy(heavy_tree, ["tests/**/test_deep.py"])
    assert files == {"tests/unit/slow/test_deep.py"}


@pytest.mark.parametrize(
    "entry",
    [
        "tests/unit/test_gone.py",
        "tests/unit/*_nothing.py",
        "tests/integration/test_slow.py",
        "src/pkg/top.py",
        "../outside.py",
        "/etc/passwd",
        "C:/Windows/win.ini",
    ],
    ids=["missing", "glob-no-match", "other-tier", "not-a-test", "climbs-out", "absolute", "drive"],
)
def test_an_entry_that_matches_no_unit_test_is_reported_not_dropped(heavy_tree, entry):
    _write(heavy_tree, {"tests/integration/test_slow.py": "def test_slow():\n    pass\n"})
    files, unmatched = resolve_heavy(heavy_tree, [_TEST_BIG, entry])
    assert files == {_TEST_BIG}
    assert unmatched == (entry,)
    (problem,) = heavy_problems(heavy_tree, [_TEST_BIG, entry])
    assert f'"{entry}"' in problem
    assert "holds nothing back" in problem


def test_an_empty_heavy_list_reports_nothing(heavy_tree):
    assert resolve_heavy(heavy_tree, []) == (frozenset(), ())
    assert heavy_problems(heavy_tree, []) == []


# -- first-party Python outside src/ and tests/ -------------------------------------------------


def test_a_chain_through_a_root_package_reaches_the_test(tree):
    # test_art imports tasks/art.py, which imports pkg.solo: the walk used to stop at src/ and tests/,
    # so a change to solo.py never reached test_art through the tasks package.
    _write(
        tree,
        {
            "tasks/__init__.py": "",
            "tasks/art.py": "from pkg.orphan import ORPHAN\n",
            "tests/unit/test_art.py": "from tasks import art\n",
        },
    )
    selection = select(tree, ["src/pkg/orphan.py"])
    assert selection.tests == ("tests/unit/test_art.py",)
    assert selection.reasons["src/pkg/orphan.py"]["tests/unit/test_art.py"] == (
        "transitive import of src/pkg/orphan.py via tasks/art.py (2 hops)"
    )


def test_a_change_to_a_root_package_module_selects_the_tests_that_import_it(tree):
    _write(tree, {"tasks/art.py": "A = 1\n", "tests/unit/test_art.py": "from tasks.art import A\n"})
    assert select(tree, ["tasks/art.py"]).tests == ("tests/unit/test_art.py",)


def test_a_module_at_the_root_is_a_node_too(tree):
    _write(tree, {"helper.py": "H = 1\n", "tests/unit/test_uses_helper.py": "import helper\n"})
    assert select(tree, ["helper.py"]).tests == ("tests/unit/test_uses_helper.py",)


def test_two_root_files_that_share_a_stem_are_not_joined(tree):
    # Only `tests/` aliases every suffix of a dotted path, since only it lands on sys.path.
    _write(
        tree,
        {
            "tasks/util.py": "A = 1\n",
            "scripts/util.py": "B = 1\n",
            "tests/unit/test_scripts.py": "from scripts import util\n",
        },
    )
    assert select(tree, ["tasks/util.py"]).tests == ()


def test_a_root_script_no_test_imports_is_unattributed_and_not_a_fallback(tree):
    _write(tree, {"scripts/release.py": "RELEASE = 1\n"})
    selection = select(tree, ["scripts/release.py"])
    assert selection.fallback is None
    assert selection.unattributed == ("scripts/release.py",)


def test_a_test_that_names_a_root_script_by_its_path_still_selects_through_the_mention(tree):
    _write(
        tree,
        {"scripts/release.py": "RELEASE = 1\n", "tests/unit/test_cli.py": 'SCRIPT = "scripts/release.py"\n'},
    )
    selection = select(tree, ["scripts/release.py"])
    assert selection.tests == ("tests/unit/test_cli.py",)


def test_python_that_does_not_parse_outside_src_and_tests_is_not_a_reason_to_run_everything(tree):
    # A template's placeholders make its .py files invalid on purpose.
    _write(tree, {"template/app.py": "class {{ name }}:\n    pass\n"})
    assert select(tree, ["src/pkg/other.py"]).fallback is None


def test_python_that_does_not_parse_under_src_still_is(tree):
    _write(tree, {"src/pkg/broken.py": "class {{ name }}:\n"})
    selection = select(tree, ["src/pkg/other.py"])
    assert selection.fallback is not None
    assert "src/pkg/broken.py does not parse" in selection.fallback


@pytest.mark.parametrize("name", ["build", "dist", "site", "htmlcov", "node_modules", ".venv", ".hidden", "venv"])
def test_directories_that_hold_output_or_someone_elses_python_stay_out_of_the_graph(tree, name):
    # A file in the graph that nothing imports is `unattributed`; one outside it is "not mapped to any
    # test" and runs everything, which is what tells the two apart.
    _write(tree, {f"{name}/pkg/mod.py": "X = 1\n"})
    selection = select(tree, [f"{name}/pkg/mod.py"])
    assert selection.fallback is not None
    assert "is not mapped to any test" in selection.fallback


@pytest.mark.parametrize("name", ["setup.py", "setup.cfg", "noxfile.py"])
def test_the_build_and_session_files_change_everything_like_the_other_shared_configuration(tree, name):
    _write(tree, {name: "X = 1\n"})
    selection = select(tree, [name])
    assert selection.everything
    assert name in (selection.fallback or "")


# -- scopes, couplings, smoke and the other declarations ------------------------------------------

_INTEGRATION = "tests/integration/test_flow.py"


def _rules(**declared) -> Rules:
    return Rules(**declared)


def test_a_repo_that_declares_nothing_selects_the_same_in_the_default_scope(tree):
    assert select(tree, [_LEAF], rules=_rules()) == select(tree, [_LEAF])
    assert scope_lines(select(tree, [_LEAF])) == []


def test_a_branch_takes_a_direct_import_and_leaves_the_deeper_ones_to_the_merge(tree):
    _write(tree, {"tests/unit/test_mid_user.py": "from pkg import mid\n"})
    selection = select(tree, [_MID], scope="branch")
    assert selection.tests == ("tests/unit/test_mid_user.py",)
    assert selection.indirect == (_TEST_TOP,)
    assert selection.cut_reasons[_TEST_TOP].startswith("left to the merge: transitive import of")
    assert "1 left to the merge" in summary_line(selection)
    assert "`inv test.related --scope merge`" in scope_lines(selection)[0]


def test_a_branch_leaves_a_hub_to_the_merge_and_says_so(tree):
    for name in ("a", "b"):
        _write(tree, {f"tests/unit/test_{name}.py": "from pkg.other import OTHER\n"})
    selection = select(tree, ["src/pkg/other.py"], scope="branch", rules=_rules(hub=2))
    assert selection.tests == (_TEST_OTHER,)  # named for the module, so the hub does not hold it
    assert selection.hubs == {"src/pkg/other.py": 3}
    assert selection.unattributed == ()
    assert any("src/pkg/other.py is imported directly by 3 unit tests" in line for line in scope_lines(selection))


def test_a_branch_reads_no_text_and_says_the_mention_waits_for_the_merge(tree):
    rules = Rules(mentioned=("README.md",))
    selection = select(tree, ["README.md"], scope="branch", rules=rules)
    assert selection.tests == ()
    assert selection.cut_reasons[_TEST_DOCS] == "left to the merge: text mention of README.md"
    assert selection.left == {}
    assert select(tree, ["README.md"], scope="merge", rules=rules).tests == (_TEST_DOCS,)


def test_a_branch_ties_a_data_file_to_the_test_named_for_it(tree):
    _write(tree, {"data/solo.yaml": "a: 1\n"})
    assert select(tree, ["data/solo.yaml"], scope="branch").tests == (_TEST_SOLO,)


def test_a_branch_runs_no_heavy_file_whatever_picked_it(tree):
    selection = select(tree, [_TEST_OTHER], scope="branch", heavy=frozenset({_TEST_OTHER}))
    assert selection.tests == ()
    assert "left to the merge" in selection.skipped_heavy[_TEST_OTHER]
    everything = select(tree, [_TEST_OTHER], scope="branch", heavy=frozenset({_TEST_OTHER}), include_heavy=True)
    assert everything.tests == (_TEST_OTHER,)


@pytest.mark.parametrize("scope", ["merge", "branch"])
@pytest.mark.parametrize(
    "changed",
    ["pyproject.toml", "tests/unit/conftest.py", "src/pkg/gone.py", "docs/unmentioned.md"],
)
def test_a_narrowed_scope_never_runs_everything_and_lists_what_waits(tree, scope, changed):
    selection = select(tree, [changed], scope=scope)
    assert not selection.everything
    assert selection.tests == ()
    assert changed in selection.left
    assert any(f"left to the full gate: {changed}" in line for line in scope_lines(selection))
    assert f"{changed}\n  (left to the full gate, because it" in "\n".join(explain_lines(selection))


@pytest.mark.parametrize("scope", ["merge", "branch"])
def test_a_narrowed_scope_follows_a_deleted_module_to_what_still_imports_it(tree, scope):
    (tree / "src/pkg/other.py").unlink()
    selection = select(tree, ["src/pkg/other.py"], scope=scope)
    assert selection.tests == (_TEST_OTHER,)
    assert "src/pkg/other.py" in selection.left


def test_a_merge_bounds_the_depth_by_tier(tree):
    selection = select(tree, [_LEAF], scope="merge", rules=_rules(depth={"tests/unit": 2}))
    assert selection.indirect == (_TEST_TOP,)
    assert selection.unattributed == ()
    assert select(tree, [_LEAF], scope="safe", rules=_rules(depth={"tests/unit": 2})).tests == (_TEST_TOP,)


@pytest.mark.parametrize(("scope", "follows"), [("safe", True), ("merge", False), ("branch", False)])
def test_full_run_only_stops_the_importers_in_the_narrowed_scopes_alone(tree, scope, follows):
    _write(tree, {"tests/unit/test_user.py": "from pkg.other import OTHER\n"})
    selection = select(tree, ["src/pkg/other.py"], scope=scope, rules=_rules(full_run_only=("src/pkg/oth*.py",)))
    assert ("tests/unit/test_user.py" in selection.tests) is follows
    assert _TEST_OTHER in selection.tests  # named for the module, which waits for nothing
    assert ("src/pkg/other.py" in selection.left) is not follows


@pytest.mark.parametrize("scope", ["safe", "merge", "branch"])
def test_a_coupling_selects_its_tests_in_every_scope(tree, scope):
    rules = _rules(couplings=(Coupling("assets/**", ("tests/*/test_solo.py",), "maps"),))
    _write(tree, {"assets/maps/town.yaml": "a: 1\n"})
    selection = select(tree, ["assets/maps/town.yaml"], scope=scope, rules=rules)
    assert selection.tests == (_TEST_SOLO,)
    assert selection.reasons["assets/maps/town.yaml"][_TEST_SOLO] == "coupling for assets/maps/town.yaml: maps"
    assert selection.left == {}


def test_a_coupling_adds_to_a_mention_and_never_replaces_it(tree):
    rules = _rules(couplings=(Coupling("README.md", (_TEST_SOLO,), "docs"),))
    assert select(tree, ["README.md"], rules=rules).tests == (_TEST_DOCS, _TEST_SOLO)


def test_a_single_star_stays_in_one_directory(tree):
    rules = _rules(couplings=(Coupling("assets/*", (_TEST_SOLO,), "top level"),))
    _write(tree, {"assets/maps/town.yaml": "a: 1\n"})
    assert select(tree, ["assets/maps/town.yaml"], rules=rules).everything


def test_every_selection_includes_the_smoke_tests_but_a_change_of_nothing(tree):
    rules = _rules(smoke=(_TEST_SOLO,))
    selection = select(tree, ["src/pkg/other.py"], rules=rules)
    assert selection.tests == (_TEST_OTHER, _TEST_SOLO)
    assert f"smoke:\n  {_TEST_SOLO}" in "\n".join(explain_lines(selection))
    assert select(tree, [], rules=rules).tests == ()


def test_declared_tiers_are_selected_from_and_a_branch_takes_no_import_outside_the_unit_one(tree):
    _write(tree, {_INTEGRATION: "from pkg.other import OTHER\n"})
    rules = _rules(tiers=("tests/unit", "tests/integration"))
    merged = select(tree, ["src/pkg/other.py"], scope="merge", rules=rules)
    assert merged.tests == (_INTEGRATION, _TEST_OTHER)
    assert merged.tiers == ("tests/unit", "tests/integration")
    assert select(tree, ["src/pkg/other.py"], scope="branch", rules=rules).tests == (_TEST_OTHER,)
    assert resolve_heavy(tree, [_INTEGRATION], rules.tiers) == (frozenset({_INTEGRATION}), ())


@pytest.mark.parametrize(
    ("rules", "said"),
    [
        (Rules(tiers=("tests/e2e",)), "does not exist"),
        (Rules(couplings=(Coupling("a", ("tests/unit/test_gone.py",), "w"),)), "matches no test file"),
        (Rules(smoke=("tests/unit/test_gone.py",)), "matches no test file"),
        (Rules(unknown=("coupling",)), "is not one that is read"),
    ],
    ids=["tier", "coupling", "smoke", "key"],
)
def test_a_declaration_that_does_nothing_is_reported(tree, rules, said):
    (problem,) = rules_problems(tree, rules)
    assert said in problem


def test_one_cause_behind_many_test_files_is_named_with_the_count(tree):
    for name in ("a", "b"):
        _write(tree, {f"tests/unit/test_{name}.py": "from pkg.other import OTHER\n"})
    selection = select(tree, ["src/pkg/other.py"])
    assert wide_causes(selection, 2) == [("src/pkg/other.py", 3)]
    assert wide_causes(selection, 3) == []
    assert wide_causes(selection, 0) == []


def test_changed_files_under_one_coupling_count_as_one_cause(tree):
    _write(tree, {"assets/a.yaml": "", "assets/b.yaml": ""})
    rules = _rules(couplings=(Coupling("assets/*", ("tests/unit/test_[st]*.py",), "art"),))
    selection = select(tree, ["assets/a.yaml", "assets/b.yaml"], rules=rules)
    assert wide_causes(selection, 1) == [('the coupling "art"', 2)]


def test_a_deleted_file_a_test_mentions_still_selects_that_test(tree):
    (tree / "README.md").unlink()
    assert select(tree, ["README.md"]).tests == (_TEST_DOCS,)


# -- fixtures, one hop ---------------------------------------------------------------------------


def _fixture_tree(root: Path) -> None:
    files = {
        "src/pkg/__init__.py": "",
        "src/pkg/world.py": "from pkg import deep\n",
        "src/pkg/deep.py": "D = 1\n",
        "tests/conftest.py": (
            "import pytest\nfrom pkg import world\n\n\n@pytest.fixture\ndef game():\n    return world\n\n\n"
            '@pytest.fixture(name="other")\ndef _other():\n    return world.D\n'
        ),
        "tests/unit/test_takes.py": "def test_a(game):\n    pass\n",
        "tests/unit/test_renamed.py": 'import pytest\n\n\n@pytest.mark.usefixtures("other")\ndef test_b():\n    pass\n',
        "tests/unit/test_plain.py": "def test_c(tmp_path):\n    pass\n",
    }
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


@pytest.mark.parametrize("scope", ["safe", "merge", "branch"])
def test_a_test_taking_a_fixture_depends_on_what_the_conftest_imports(tmp_path, scope):
    _fixture_tree(tmp_path)
    picked = select(tmp_path, ["src/pkg/world.py"], scope=scope)
    assert picked.tests == ("tests/unit/test_renamed.py", "tests/unit/test_takes.py")
    note = picked.reasons["src/pkg/world.py"]["tests/unit/test_takes.py"]
    assert note == "fixture import of src/pkg/world.py via tests/conftest.py"


def test_a_fixture_is_followed_one_hop_and_no_further(tmp_path):
    _fixture_tree(tmp_path)
    picked = select(tmp_path, ["src/pkg/deep.py"])
    assert picked.tests == ()
    assert picked.unattributed == ("src/pkg/deep.py",)


# -- the cache, ids, hubs, helpers ----------------------------------------------------------------


def _write(root: Path, files: dict[str, str]) -> None:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def test_the_graph_is_cached_outside_the_tree_and_follows_a_changed_file(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    repo = tmp_path / "repo"
    _write(repo, {"src/pkg/a.py": "A = 1\n", "src/pkg/b.py": "B = 1\n", "tests/unit/test_x.py": "from pkg import a\n"})
    assert select(repo, ["src/pkg/b.py"]).tests == ()
    assert len(list((tmp_path / "cache" / "repo-tasks" / "related").glob("*.json"))) == 1
    assert sorted(path.name for path in repo.iterdir()) == ["src", "tests"]
    (repo / "tests/unit/test_x.py").write_text("from pkg import b\n", encoding="utf-8")
    assert select(repo, ["src/pkg/b.py"]).tests == ("tests/unit/test_x.py",)


def test_a_damaged_cache_only_costs_the_parsing(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    repo = tmp_path / "repo"
    _write(repo, {"src/pkg/a.py": "A = 1\n", "tests/unit/test_x.py": "from pkg import a\n"})
    first = select(repo, ["src/pkg/a.py"])
    next((tmp_path / "cache" / "repo-tasks" / "related").glob("*.json")).write_text("{", encoding="utf-8")
    assert select(repo, ["src/pkg/a.py"]).tests == first.tests


@pytest.mark.parametrize("scope", ["merge", "safe"])
def test_an_id_in_quotes_is_a_mention_in_a_narrowed_scope_and_the_bare_word_never_is(tmp_path, scope):
    _write(
        tmp_path,
        {
            "data/towns/harrow.yaml": "x: 1\n",
            "tests/unit/test_quoted.py": 'NAME = "harrow"\n',
            "tests/unit/test_folder.py": "# towns/harrow\n",
            "tests/unit/test_word.py": "# a harrow is a farm tool\n",
        },
    )
    picked = select(tmp_path, ["data/towns/harrow.yaml"], scope=scope)
    if scope == "safe":
        assert picked.everything
    else:
        assert picked.tests == ("tests/unit/test_folder.py", "tests/unit/test_quoted.py")


_HUB_TREE = {
    "src/pkg/leaf.py": "L = 1\n",
    "src/pkg/hub.py": "from pkg import leaf\n",
    "src/pkg/mid.py": "from pkg import hub\n",
    "src/pkg/one.py": "from pkg import hub\n",
    "src/pkg/two.py": "from pkg import hub\n",
    "tests/unit/test_chain.py": "from pkg import mid\n",
    "tests/unit/test_near.py": "from pkg import hub\n",
}


@pytest.mark.parametrize(
    ("changed", "rules", "expected"),
    [
        ("src/pkg/leaf.py", Rules(), ("tests/unit/test_chain.py", "tests/unit/test_near.py")),
        ("src/pkg/leaf.py", Rules(hub=2), ("tests/unit/test_near.py",)),
        ("src/pkg/hub.py", Rules(hub=2), ("tests/unit/test_near.py",)),
    ],
    ids=["no-hub-declared", "no-long-chain-through-it", "the-hub-itself-direct-only"],
)
def test_merge_follows_no_long_chain_through_a_declared_hub(tmp_path, changed, rules, expected):
    _write(tmp_path, _HUB_TREE)
    picked = select(tmp_path, [changed], scope="merge", rules=rules)
    assert picked.tests == expected
    assert select(tmp_path, [changed], rules=rules).tests == ("tests/unit/test_chain.py", "tests/unit/test_near.py")


@pytest.mark.parametrize("scope", ["safe", "merge"])
def test_a_changed_helper_reaches_the_takers_of_what_changed_in_a_narrowed_scope(tmp_path, scope):
    before = "def room():\n    return 1\n\n\ndef yard():\n    return 1\n"
    _write(
        tmp_path,
        {
            "tests/unit/builders.py": before.replace("yard():\n    return 1", "yard():\n    return 2"),
            "tests/unit/test_room.py": "from builders import room\n",
            "tests/unit/test_yard.py": "from builders import yard\n",
        },
    )
    picked = select(tmp_path, ["tests/unit/builders.py"], scope=scope, before={"tests/unit/builders.py": before})
    if scope == "safe":
        assert picked.tests == ("tests/unit/test_room.py", "tests/unit/test_yard.py")
    else:
        assert picked.tests == ("tests/unit/test_yard.py",)
        note = picked.reasons["tests/unit/builders.py"]["tests/unit/test_yard.py"]
        assert note == "takes a changed name of tests/unit/builders.py"


@pytest.mark.parametrize(
    ("scope", "expected"),
    [("safe", ("tests/unit/test_eager.py", "tests/unit/test_lazy.py")), ("merge", ("tests/unit/test_eager.py",))],
)
def test_a_narrowed_scope_skips_what_a_package_init_imports_inside_a_function(tmp_path, scope, expected):
    _write(
        tmp_path,
        {
            "src/pkg/__init__.py": "def run():\n    from pkg import slow\n",
            "src/pkg/slow.py": "S = 1\n",
            "src/pkg/fast.py": "F = 1\n",
            "tests/unit/test_eager.py": "from pkg import slow\n",
            "tests/unit/test_lazy.py": "from pkg import fast\n",
        },
    )
    assert select(tmp_path, ["src/pkg/slow.py"], scope=scope).tests == expected


@pytest.mark.parametrize(
    ("scope", "expected"),
    [("safe", ("tests/unit/test_game.py", "tests/unit/test_town.py")), ("merge", ("tests/unit/test_town.py",))],
)
def test_in_a_narrowed_scope_a_fixture_brings_only_what_it_names(tmp_path, scope, expected):
    conftest = """import pytest
from pkg import hooks, town


def pytest_configure(config):
    hooks.install()


@pytest.fixture
def game():
    return 1


@pytest.fixture
def square():
    return town.square()
"""
    _write(
        tmp_path,
        {
            "src/pkg/hooks.py": "H = 1\n",
            "src/pkg/town.py": "T = 1\n",
            "tests/unit/conftest.py": conftest,
            "tests/unit/test_game.py": "def test_a(game):\n    pass\n",
            "tests/unit/test_town.py": "def test_a(square):\n    pass\n",
        },
    )
    assert select(tmp_path, ["src/pkg/town.py"], scope=scope).tests == expected
    assert select(tmp_path, ["src/pkg/hooks.py"], scope=scope).tests == (expected if scope == "safe" else ())


@pytest.mark.parametrize("scope", ["safe", "merge", "branch"])
def test_a_narrowed_scope_ties_a_data_file_to_names_holding_its_id_and_to_any_case(tmp_path, scope):
    _write(
        tmp_path,
        {
            "data/doors.ink": "x\n",
            "tests/unit/test_iso_doors.py": "def test_a():\n    pass\n",
            "tests/unit/test_quoted.py": 'NAME = "Doors"\n',
            "tests/unit/test_other.py": "X = 1\n",
        },
    )
    picked = select(tmp_path, ["data/doors.ink"], scope=scope)
    expected = {
        "safe": None,
        "merge": ("tests/unit/test_iso_doors.py", "tests/unit/test_quoted.py"),
        "branch": ("tests/unit/test_iso_doors.py",),
    }[scope]
    if expected is None:
        assert picked.everything
    else:
        assert picked.tests == expected


def test_a_document_is_tied_to_no_test_by_its_name(tmp_path):
    _write(tmp_path, {"docs/doors.md": "x\n", "tests/unit/test_iso_doors.py": 'N = "Doors"\n'})
    assert select(tmp_path, ["docs/doors.md"], scope="merge").tests == ()


@pytest.mark.parametrize(
    ("scope", "mentioned", "expected"),
    [
        ("safe", (), ("tests/unit/test_heavy.py", "tests/unit/test_light.py")),
        ("merge", (), ()),
        ("merge", ("docs/**",), ("tests/unit/test_light.py",)),
    ],
    ids=["safe", "merge-unread", "merge-mentioned"],
)
def test_a_narrowed_scope_reads_a_document_by_name_only_where_the_repo_says(tmp_path, scope, mentioned, expected):
    cite = '"""See docs/canon.md."""\n'
    _write(tmp_path, {"docs/canon.md": "x\n", "tests/unit/test_light.py": cite, "tests/unit/test_heavy.py": cite})
    heavy = frozenset({"tests/unit/test_heavy.py"})
    picked = select(tmp_path, ["docs/canon.md"], scope=scope, rules=Rules(mentioned=mentioned), heavy=heavy)
    assert picked.tests == expected
    if scope == "merge" and not mentioned:
        assert picked.left["docs/canon.md"].startswith("is a document")


@pytest.mark.parametrize("data", ["tests/unit/golden/notes.md", "assets/notes.txt", "notes.txt"])
def test_a_text_file_and_anything_under_tests_is_data_and_not_a_document(tmp_path, data):
    _write(tmp_path, {data: "x\n", "tests/unit/test_out.py": 'G = "notes"\n'})
    assert select(tmp_path, [data], scope="merge").tests == ("tests/unit/test_out.py",)


@pytest.mark.parametrize("changed", ["data/a.yaml", "data/b.yaml"])
def test_one_coupling_may_list_several_changed_paths(tmp_path, changed):
    toml = '[[test.couplings]]\nchanged = ["data/a.yaml", "data/b.yaml"]\ntests = ["tests/unit/test_x.py"]\nwhy = "w"\n'
    _write(tmp_path, {"repo-tasks.toml": toml, changed: "x\n", "tests/unit/test_x.py": "X = 1\n"})
    rules = projects.selection_rules(tmp_path)
    assert select(tmp_path, [changed], scope="merge", rules=rules).tests == ("tests/unit/test_x.py",)


def test_a_helper_change_no_test_takes_selects_nothing_and_is_not_left_over(tmp_path):
    before = "def room():\n    return 1\n"
    _write(
        tmp_path,
        {
            "tests/unit/builders.py": before + "\n\ndef shed():\n    return 0\n",
            "tests/unit/test_room.py": "from builders import room\n",
        },
    )
    picked = select(tmp_path, ["tests/unit/builders.py"], scope="merge", before={"tests/unit/builders.py": before})
    assert (picked.tests, picked.unattributed, picked.left) == ((), (), {})


@pytest.mark.parametrize("scope", ["merge", "branch"])
def test_not_ids_takes_a_data_files_bare_name_away_and_says_what_that_cost(tmp_path, scope):
    _write(
        tmp_path,
        {
            "assets/colony.yaml": "x\n",
            "tests/unit/test_colony.py": "X = 1\n",
            "tests/unit/test_colony_growth.py": "X = 1\n",
            "tests/unit/test_quoted.py": 'N = "colony"\n',
            "tests/unit/test_reads.py": 'P = "assets/colony.yaml"\n',
        },
    )
    picked = select(tmp_path, ["assets/colony.yaml"], scope=scope, rules=Rules(not_ids=("assets/**",)))
    mentioning = ("tests/unit/test_reads.py",) if scope == "merge" else ()
    assert picked.tests == mentioning
    silenced = picked.silenced["assets/colony.yaml"]
    assert "tests/unit/test_colony.py" in silenced
    assert any(line.startswith("not-ids: the name of assets/colony.yaml") for line in scope_lines(picked))


def test_not_ids_leaves_a_python_module_named_for_its_test(tmp_path):
    _write(tmp_path, {"src/pkg/colony.py": "X = 1\n", "tests/unit/test_colony.py": "X = 1\n"})
    picked = select(tmp_path, ["src/pkg/colony.py"], scope="merge", rules=Rules(not_ids=("**",)))
    assert picked.tests == ("tests/unit/test_colony.py",)
    assert picked.silenced == {}


def test_not_ids_is_read_from_repo_tasks_toml(tmp_path):
    _write(tmp_path, {"repo-tasks.toml": '[test]\nnot-ids = ["assets/**"]\n'})
    rules = projects.selection_rules(tmp_path)
    assert (rules.not_ids, rules.unknown) == (("assets/**",), ())
