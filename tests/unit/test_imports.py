"""Tests for repo_tasks.imports: the import graph report, against small trees under tmp_path."""

from pathlib import Path

import pytest
from invoke import Context, Exit

from repo_tasks import imports

_TREE = {
    "src/pkg/__init__.py": '"""pkg"""\n',
    "src/pkg/a.py": "from pkg import b\n",
    "src/pkg/b.py": "def later():\n    from pkg.c import C\n",
    "src/pkg/c.py": "from pkg import a\n\nC = 1\n\n\nclass Big:\n    def long(self):\n        return C\n",
    "src/pkg/typed.py": "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    from pkg import a\n",
    "tests/unit/test_a.py": "from pkg.a import b\n",
}


@pytest.fixture
def tree(tmp_cwd: Path) -> Path:
    for relative, text in _TREE.items():
        path = tmp_cwd / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return tmp_cwd


def test_an_edge_goes_to_the_module_imported_and_not_to_its_package(tree):
    graph = imports.build_graph(tree)
    assert graph.imports["src/pkg/a.py"] == {"src/pkg/b.py"}
    assert graph.imports["tests/unit/test_a.py"] == {"src/pkg/a.py"}


def test_an_import_inside_a_function_counts_and_one_for_the_type_checker_does_not(tree):
    graph = imports.build_graph(tree)
    assert graph.imports["src/pkg/b.py"] == {"src/pkg/c.py"}
    assert graph.imports["src/pkg/typed.py"] == frozenset()


def test_modules_that_import_each_other_are_one_cycle(tree):
    graph = imports.build_graph(tree)
    assert imports.cycles(graph, graph.imports) == [["src/pkg/a.py", "src/pkg/b.py", "src/pkg/c.py"]]


def test_a_chain_is_not_a_cycle(tree):
    (tree / "src/pkg/c.py").write_text("C = 1\n", encoding="utf-8")
    graph = imports.build_graph(tree)
    assert imports.cycles(graph, graph.imports) == []


def test_the_report_names_the_cycle_the_reach_the_selection_and_the_longest_definitions(tree):
    text = "\n".join(imports.report_lines(tree))
    assert "5 modules, 1 test files" in text
    assert "| 3 | `src/pkg` | `src/pkg/a.py`, `src/pkg/b.py`, `src/pkg/c.py` |" in text
    assert "| `src/pkg/c.py` | 1 |" in text
    assert "(scope safe)" in text
    assert "| `src/pkg/c.py` | 8 | `Big` 3 | `long` 2 |" in text


def test_the_same_tree_gives_the_same_report(tree):
    assert imports.report_lines(tree) == imports.report_lines(tree)


def test_write_rewrites_only_the_marked_block_and_leaves_a_formatted_one_alone(tree, capsys):
    doc = tree / "graph.md"
    block = "<!-- imports-report:start -->\nold\n<!-- imports-report:end -->"
    doc.write_text(f"# Graph\n\n{block}\n\nAfter.\n", encoding="utf-8")
    imports.report.body(Context(), write="graph.md")
    written = doc.read_text(encoding="utf-8")
    assert written.startswith("# Graph\n\n<!-- imports-report:start -->\n\n5 modules")
    assert written.endswith("<!-- imports-report:end -->\n\nAfter.\n")
    assert "old" not in written
    # What a markdown formatter does to a table must not make the next run rewrite it.
    doc.write_text(written.replace("| --- |", "| ------ |"), encoding="utf-8")
    capsys.readouterr()
    imports.report.body(Context(), write="graph.md")
    assert "already up to date" in capsys.readouterr().out


def test_write_refuses_a_doc_with_no_markers(tree):
    (tree / "graph.md").write_text("# Graph\n", encoding="utf-8")
    with pytest.raises(Exit, match="needs the lines"):
        imports.report.body(Context(), write="graph.md")


def test_the_report_counts_lazy_and_type_edges_and_says_what_a_cycle_couples(tmp_path):
    files = {
        "src/pkg/__init__.py": "",
        "src/pkg/a.py": "from pkg import b\n\n\ndef f():\n    from pkg import c\n",
        "src/pkg/b.py": "from pkg.sub import d\n",
        "src/pkg/c.py": "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    from pkg import a\n",
        "src/pkg/sub/__init__.py": "",
        "src/pkg/sub/d.py": "from pkg import a\n",
        "tests/unit/test_a.py": "from pkg import a\n",
    }
    for relative, text in files.items():
        (tmp_path / relative).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / relative).write_text(text, encoding="utf-8")
    text = "\n".join(imports.report_lines(tmp_path))
    assert "(1 only inside a function), 1 more only for type checkers." in text
    assert "`src/pkg`, `src/pkg/sub`" in text
    assert "0 modules select 250 test files or more" in text


def test_timing_imports_each_module_and_says_which_one_fails(tmp_path):
    files = {"src/pkg/__init__.py": "", "src/pkg/ok.py": "X = 1\n", "src/pkg/bad.py": "raise SystemExit(1)\n"}
    for relative, text in files.items():
        (tmp_path / relative).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / relative).write_text(text, encoding="utf-8")
    assert imports.load_seconds(tmp_path, "src/pkg/bad.py") is None
