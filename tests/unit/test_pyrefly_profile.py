"""Pins what the shipped `pyrefly-base.toml` (written to `.repo-tasks/`) actually does, by running pyrefly against it.

A type-checker profile is code nobody executes until a violation turns up: a kind misspelled, a
severity that does not fail the run, a tests tier that quietly stopped applying — each reads as a
green gate. So every claim the file makes is a case here, in both directions (the bad snippet is
reported as that kind, its clean twin passes), and in both tiers (source reports it, `tests/` does
or does not).

Three groups, each stating what it protects:

- **The rules**: one violating and one clean snippet per kind the profile names, written into one
  project and checked in a single pyrefly run so the whole table costs one process.
- **The shape**: how the base and a consumer's file combine — `extends`, the tests tier, a local
  override, a warning failing the run, `required-version` — including the traps measured on 1.5.3
  (a path in the base is relative to the base's own directory, so the tests tier is `../tests/**`
  and the base must sit exactly one level below the repo; a child's own `[[sub-config]]` replaces
  the tests tier). Those are pinned as they behave so that a pyrefly release fixing one is
  noticed, and `contributing/type-checker-selection.md` corrected, rather than discovered later.
- **The gaps**: what basedpyright's profile enforced and pyrefly 1.5.3 cannot. Each is a strict
  `xfail`, so the release that closes it turns the test red and the profile can start using it.

pyrefly is the pinned `repo-tasks-quality` dependency, so it is run as `python -m pyrefly` with this
interpreter: the test checks what a consumer's gate would run, not whatever is on `PATH`.
"""

import json
import re
import subprocess
import sys
import textwrap
import tomllib
from dataclasses import dataclass
from importlib import resources
from importlib.metadata import version
from pathlib import Path
from typing import cast

import pytest
from packaging.specifiers import SpecifierSet
from packaging.version import Version

_BASE = Path(str(resources.files("repo_tasks"))) / "configs" / "pyrefly-base.toml"
_CHILD = 'extends = ".repo-tasks/pyrefly-base.toml"\nproject-includes = ["src*", "tests*"]\npython-version = "3.12"\n'


@dataclass(frozen=True)
class Result:
    code: int
    # (kind, severity) per diagnostic, keyed by the path pyrefly printed (forward slashes).
    found: dict[str, set[tuple[str, str]]]
    output: str

    def kinds(self, path: str) -> set[str]:
        return {kind for kind, _ in self.found.get(path, set())}

    @property
    def all_kinds(self) -> set[str]:
        return {kind for pairs in self.found.values() for kind, _ in pairs}


def _write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


def _check(root: Path, *args: str) -> Result:
    proc = subprocess.run(
        [sys.executable, "-m", "pyrefly", "check", "--output-format", "json", "--color", "never", *args],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    found: dict[str, set[tuple[str, str]]] = {}
    start = proc.stdout.find("{")
    if start >= 0:
        document = cast(dict[str, list[dict[str, object]]], json.loads(proc.stdout[start:]))
        for entry in document["errors"]:
            found.setdefault(str(entry["path"]).replace("\\", "/"), set()).add(
                (str(entry["name"]), str(entry["severity"]))
            )
    return Result(proc.returncode, found, proc.stdout + proc.stderr)


def _project(root: Path, files: dict[str, str], *, child: str = _CHILD, base: str | None = None) -> Path:
    """A consumer: the shipped base in `.repo-tasks/` and its own `pyrefly.toml` extending it, as a pull lays them."""
    (root / ".repo-tasks").mkdir(parents=True, exist_ok=True)
    (root / ".repo-tasks" / "pyrefly-base.toml").write_text(
        base if base is not None else _BASE.read_text(encoding="utf-8"), encoding="utf-8"
    )
    (root / "pyrefly.toml").write_text(child, encoding="utf-8")
    _write(root, files)
    return root


@dataclass(frozen=True)
class Rule:
    """One basedpyright rule's replacement: the kind pyrefly reports, a snippet that breaks it and a clean twin."""

    kind: str
    bad: str
    good: str
    # The tests tier switches this kind off (annotation discipline), rather than keeping it as a bug-finder.
    relaxed_in_tests: bool = False

    @property
    def stem(self) -> str:
        return self.kind.replace("-", "_")


def _s(text: str) -> str:
    return textwrap.dedent(text).lstrip("\n")


_ENUM = """
    from enum import Enum


    class C(Enum):
        A = 1
        B = 2


"""

RULES = [
    Rule(
        "explicit-any",
        _s("""
            from typing import Any


            def f(x: Any) -> int:
                return 1
        """),
        _s("""
            def f(x: int) -> int:
                return x
        """),
    ),
    Rule(
        "no-any-return-explicit",
        _s("""
            import json


            def f() -> int:
                return json.loads('1')
        """),
        _s("""
            import json


            def f() -> int:
                return int(json.loads('1'))
        """),
        relaxed_in_tests=True,
    ),
    Rule(
        "unreachable",
        _s("""
            def f() -> None:
                return None
                print("never")
        """),
        _s("""
            def f() -> None:
                return None
        """),
    ),
    Rule(
        "redundant-condition",
        _s("""
            def g() -> bool:
                return True


            if g:
                pass
        """),
        _s("""
            def g() -> bool:
                return True


            if g():
                pass
        """),
    ),
    Rule(
        "incompatible-comparison",
        _s("""
            def f(x: int) -> bool:
                return x == 'a'
        """),
        _s("""
            def f(x: int) -> bool:
                return x == 1
        """),
    ),
    Rule(
        "unnecessary-comparison",
        _s("""
            if True is not False:
                pass
        """),
        _s("""
            def f(a: bool) -> None:
                if a is not False:
                    pass
        """),
    ),
    Rule(
        "unused-ignore",
        "x: int = 1  # pyrefly: ignore[bad-assignment]\n",
        "x: int = ''  # pyrefly: ignore[bad-assignment]\n",
    ),
    Rule("unused-type-ignore", "x: int = 1  # type: ignore\n", "x: int = ''  # type: ignore\n"),
    Rule("unused-import", "import os\n", "import os\n\nprint(os.name)\n"),
    Rule(
        "unused-variable",
        _s("""
            def f() -> None:
                x = 1
        """),
        _s("""
            def f() -> int:
                x = 1
                return x
        """),
    ),
    Rule(
        "unused-coroutine",
        _s("""
            async def g() -> int:
                return 1


            async def f() -> None:
                g()
        """),
        _s("""
            async def g() -> int:
                return 1


            async def f() -> None:
                await g()
        """),
    ),
    Rule(
        "redundant-cast",
        _s("""
            from typing import cast

            x: int = 42
            y = cast(int, x)
        """),
        _s("""
            from typing import cast

            obj: object = 'h'
            s = cast(str, obj)
        """),
    ),
    Rule(
        "non-exhaustive-match",
        _s(
            _ENUM
            + """
    def f(c: C) -> None:
        match c:
            case C.A:
                pass
"""
        ),
        _s(
            _ENUM
            + """
    def f(c: C) -> None:
        match c:
            case C.A:
                pass
            case C.B:
                pass
"""
        ),
    ),
    Rule(
        "redefinition",
        _s("""
            def f(x: int) -> None:
                x: str = str(x)
        """),
        _s("""
            def f(x: int) -> None:
                y: str = str(x)
                print(y)
        """),
    ),
    Rule(
        "protected-access",
        _s("""
            class A:
                _x = 1


            v = A()._x
        """),
        _s("""
            class A:
                x = 1


            v = A().x
        """),
        relaxed_in_tests=True,
    ),
    Rule(
        "implicit-any-type-argument",
        _s("""
            def f(x: list) -> None:
                pass
        """),
        _s("""
            def f(x: list[int]) -> None:
                pass
        """),
    ),
    Rule(
        "not-required-key-access",
        _s("""
            from typing import TypedDict


            class T(TypedDict, total=False):
                a: int


            def f(t: T) -> int:
                return t['a']
        """),
        _s("""
            from typing import TypedDict


            class T(TypedDict, total=False):
                a: int


            def f(t: T) -> int:
                return t.get('a', 0)
        """),
    ),
    Rule(
        "implicit-any-parameter",
        _s("""
            def f(x):
                return x
        """),
        _s("""
            def f(x: int) -> int:
                return x
        """),
        relaxed_in_tests=True,
    ),
    Rule(
        "missing-override-decorator",
        _s("""
            class A:
                def f(self) -> int:
                    return 1


            class B(A):
                def f(self) -> int:
                    return 2
        """),
        _s("""
            from typing import override


            class A:
                def f(self) -> int:
                    return 1


            class B(A):
                @override
                def f(self) -> int:
                    return 2
        """),
    ),
]
_IDS = [r.kind for r in RULES]
_KEPT = [r for r in RULES if not r.relaxed_in_tests]
_RELAXED = [r for r in RULES if r.relaxed_in_tests]


@pytest.fixture(scope="module")
def table(tmp_path_factory: pytest.TempPathFactory) -> Result:
    """Every rule's bad and good snippet in both tiers, checked once."""
    files: dict[str, str] = {}
    for rule in RULES:
        for tier in ("src", "tests"):
            files[f"{tier}/{rule.stem}_bad.py"] = rule.bad
            files[f"{tier}/{rule.stem}_good.py"] = rule.good
    result = _check(_project(tmp_path_factory.mktemp("table"), files))
    assert result.found, (
        f"the table project reported nothing at all, so no assertion below means anything:\n{result.output}"
    )
    return result


# --- the rules --------------------------------------------------------------------------------


@pytest.mark.parametrize("rule", RULES, ids=_IDS)
def test_source_reports_each_kind_the_profile_names(table: Result, rule: Rule):
    assert rule.kind in table.kinds(f"src/{rule.stem}_bad.py")


@pytest.mark.parametrize("rule", RULES, ids=_IDS)
def test_the_clean_twin_of_each_snippet_is_clean_in_both_tiers(table: Result, rule: Rule):
    for tier in ("src", "tests"):
        assert table.kinds(f"{tier}/{rule.stem}_good.py") == set(), f"{rule.kind} twin in {tier}"


@pytest.mark.parametrize("rule", _KEPT, ids=[r.kind for r in _KEPT])
def test_tests_keep_every_kind_that_finds_a_bug_in_a_test(table: Result, rule: Rule):
    assert rule.kind in table.kinds(f"tests/{rule.stem}_bad.py")


@pytest.mark.parametrize("rule", _RELAXED, ids=[r.kind for r in _RELAXED])
def test_tests_switch_off_only_the_kinds_that_measure_annotation_discipline(table: Result, rule: Rule):
    assert rule.kind not in table.kinds(f"tests/{rule.stem}_bad.py")
    assert rule.kind in table.kinds(f"src/{rule.stem}_bad.py")


def test_every_kind_the_profile_names_exists_in_the_installed_pyrefly():
    """A kind this release does not know is a hard config error, so a typo or a 1.6-only name must
    fail here rather than in a consumer. The list comes from pyrefly's own rejection message."""
    rejected = subprocess.run(
        [sys.executable, "-m", "pyrefly", "check", "--error", "no-such-kind", "--color", "never"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    listing = re.search(r"\[possible values: ([^\]]+)\]", rejected.stderr)
    assert listing, rejected.stderr
    known = {kind.strip() for kind in listing.group(1).split(",")}
    profile = tomllib.loads(_BASE.read_text(encoding="utf-8"))
    named = set(cast(dict[str, str], profile["errors"]))
    for sub in cast(list[dict[str, dict[str, str]]], profile["sub-config"]):
        named |= set(sub["errors"])
    assert named - known == set()


def test_the_shipped_file_declares_nothing_that_differs_per_repo():
    """The file ships byte-identical, so a tree list or a Python floor in it would be every repo's."""
    profile = tomllib.loads(_BASE.read_text(encoding="utf-8"))
    for key in ("project-includes", "python-version", "python-platform", "python-interpreter-path"):
        assert key not in profile


def test_the_pin_admits_the_installed_pyrefly_and_refuses_the_next_minor():
    pin = SpecifierSet(cast(str, tomllib.loads(_BASE.read_text(encoding="utf-8"))["required-version"]))
    installed = Version(version("pyrefly"))
    assert installed in pin
    assert Version(f"{installed.major}.{installed.minor + 1}.0") not in pin


# --- the shape --------------------------------------------------------------------------------


def test_a_consumer_file_that_only_extends_the_base_inherits_the_profile(tmp_path: Path):
    root = _project(tmp_path, {"src/m.py": "import os\n"})
    assert _check(root).kinds("src/m.py") == {"unused-import"}


def test_an_import_of_the_global_repo_tasks_tool_is_not_reported(tmp_path: Path):
    # `--skip-interpreter-query` leaves no site-packages, so neither module can be found, and only
    # the profile's list silences the first.
    imports = 'from repo_tasks import ns\nimport repo_tasks.runner\n\n__all__ = ["ns", "repo_tasks"]\n'
    project = _project(
        tmp_path,
        {"src/pkg/tasks.py": imports, "src/pkg/other.py": 'import no_such_module\n__all__ = ["no_such_module"]\n'},
    )
    result = _check(project, "--skip-interpreter-query", "--python-version", "3.12")
    assert result.kinds("src/pkg/tasks.py") == set(), result.output
    assert result.kinds("src/pkg/other.py") == {"missing-import"}, result.output


def test_a_warning_fails_the_run(tmp_path: Path):
    """`implicit-any-type-argument` is a warning in the profile, and `min-severity` is what turns that into exit 1."""
    root = _project(tmp_path, {"src/m.py": "def f(x: list) -> None:\n    pass\n"})
    result = _check(root)
    assert ("implicit-any-type-argument", "warn") in result.found["src/m.py"]
    assert result.code == 1


def test_a_consumer_lowers_one_kind_locally_without_forking_the_profile(tmp_path: Path):
    child = _CHILD + '\n[errors]\nimplicit-any-type-argument = "ignore"\n'
    root = _project(tmp_path, {"src/m.py": "def f(x: list) -> None:\n    pass\nimport os\n"}, child=child)
    assert _check(root).kinds("src/m.py") == {"unused-import"}


def test_a_consumer_can_raise_a_kind_the_profile_leaves_at_its_default(tmp_path: Path):
    child = _CHILD + '\n[errors]\nunused-parameter = "error"\n'
    root = _project(tmp_path, {"src/m.py": "def f(x: int) -> int:\n    return 1\n"}, child=child)
    assert "unused-parameter" in _check(root).kinds("src/m.py")


def test_a_pyrefly_ignore_comment_silences_exactly_the_named_kind(tmp_path: Path):
    source = "import os  # pyrefly: ignore[unused-import]\nx: int = ''  # pyrefly: ignore[unused-import]\n"
    result = _check(_project(tmp_path, {"src/m.py": source}))
    # line 1 is silenced; line 2 names the wrong kind, so its real error survives and the comment is itself unused
    assert result.kinds("src/m.py") == {"bad-assignment", "unused-ignore"}


def test_a_pyright_ignore_comment_is_not_honoured(tmp_path: Path):
    """The 84 `# pyright: ignore` comments in this repo would silently stop suppressing anything."""
    result = _check(_project(tmp_path, {"src/m.py": "x: int = ''  # pyright: ignore[reportAssignmentType]\n"}))
    assert result.kinds("src/m.py") == {"bad-assignment"}


def test_enabling_pyright_comments_makes_them_suppress_but_never_reports_them_unused(tmp_path: Path):
    """The transition setting: `enabled-ignores` lets old comments keep working during a migration, at the
    cost of a stale one never being found."""
    child = _CHILD + 'enabled-ignores = ["type", "pyrefly", "pyright"]\n'
    source = (
        "x: int = ''  # pyright: ignore[reportAssignmentType]\ny: int = 1  # pyright: ignore[reportAssignmentType]\n"
    )
    result = _check(_project(tmp_path, {"src/m.py": source}, child=child))
    assert result.all_kinds == set()


def test_a_required_version_outside_the_range_stops_the_run(tmp_path: Path):
    base = _BASE.read_text(encoding="utf-8").replace('required-version = ">=1.5.3,<1.6"', 'required-version = ">=99"')
    result = _check(_project(tmp_path, {"src/m.py": "import os\n"}, base=base))
    assert result.code != 0
    assert "required-version" in result.output or "99" in result.output
    assert result.found == {}


def _base_in_another_directory(tmp_path: Path, child: str, files: dict[str, str]) -> Path:
    package = tmp_path / "package"
    package.mkdir()
    (package / "pyrefly-base.toml").write_text(_BASE.read_text(encoding="utf-8"), encoding="utf-8")
    consumer = tmp_path / "consumer"
    _write(consumer, {"pyrefly.toml": child, **files})
    return consumer


def test_a_base_in_another_directory_silently_loses_the_tests_tier(tmp_path: Path):
    """The trap that dictates the layout. With its own `project-includes` the child checks its files,
    but the base's `../tests/**` tier resolves against the base's folder, so a base that is not one
    level below the repo gives no consumer test the tier and every untyped fixture is an error. If a
    release resolves it against the child, the base's paths stop depending on where it sits: update
    `.repo-tasks/` and delete this."""
    child = 'extends = "../package/pyrefly-base.toml"\nproject-includes = ["src*", "tests*"]\npython-version = "3.12"\n'
    consumer = _base_in_another_directory(tmp_path, child, {"tests/t.py": "def f(x):\n    return x\n"})
    assert "implicit-any-parameter" in _check(consumer).kinds("tests/t.py")


def test_a_child_that_declares_its_own_sub_config_loses_the_tests_tier(tmp_path: Path):
    """Lists replace rather than merge. A consumer adding a `[[sub-config]]` must restate the tests
    tier or every untyped fixture becomes an error. Pinned so a release that merges them is noticed."""
    child = _CHILD + '\n[[sub-config]]\nmatches = "src/generated/**"\n\n[sub-config.errors]\nunused-import = "ignore"\n'
    root = _project(tmp_path, {"tests/t.py": "def f(x):\n    return x\n"}, child=child)
    assert "implicit-any-parameter" in _check(root).kinds("tests/t.py")


def test_the_tests_tier_applies_when_the_child_does_not_restate_it(tmp_path: Path):
    root = _project(tmp_path, {"tests/t.py": "def f(x):\n    return x\n"})
    assert _check(root).kinds("tests/t.py") == set()


def test_a_tests_tier_written_for_the_repo_root_never_applies_from_the_dot_directory(tmp_path: Path):
    """Why the base says `../tests/**`: written `tests/**`, as it was when the base sat at the root, it
    resolves to `.repo-tasks/tests/**` and silently matches nothing. Pinned as it behaves, on 1.5.3."""
    base = _BASE.read_text(encoding="utf-8").replace('matches = "../tests/**"', 'matches = "tests/**"')
    root = _project(tmp_path, {"tests/t.py": "def f(x):\n    return x\n"}, base=base)
    assert "implicit-any-parameter" in _check(root).kinds("tests/t.py")


def test_the_shipped_tests_tier_is_written_for_its_own_directory():
    assert 'matches = "../tests/**"' in _BASE.read_text(encoding="utf-8")


def test_files_outside_project_includes_are_not_checked(tmp_path: Path):
    root = _project(tmp_path, {"src/m.py": "import os\n", "scripts/s.py": "import os\n"})
    assert set(_check(root).found) == {"src/m.py"}


def test_the_platform_is_one_per_run_so_windows_only_modules_need_a_directive(tmp_path: Path):
    """basedpyright defaults to the platform "All"; pyrefly checks one. A Windows-only module in a
    Linux-configured repo reports its `winreg` use as missing attributes, and the file-level directive
    is the cost. Pinned because the answer decides whether such a repo needs per-file directives."""
    source = "import winreg\n\nkey = winreg.HKEY_CURRENT_USER\n"
    child = _CHILD + 'python-platform = "linux"\n'
    assert "missing-attribute" in _check(_project(tmp_path / "linux", {"src/w.py": source}, child=child)).kinds(
        "src/w.py"
    )
    child = _CHILD + 'python-platform = "windows"\n'
    assert _check(_project(tmp_path / "windows", {"src/w.py": source}, child=child)).kinds("src/w.py") == set()


def test_a_file_level_directive_silences_one_kind_across_the_file(tmp_path: Path):
    source = "# pyrefly: ignore-errors[missing-attribute]\nimport winreg\n\nkey = winreg.HKEY_CURRENT_USER\nimport os\n"
    child = _CHILD + 'python-platform = "linux"\n'
    result = _check(_project(tmp_path, {"src/w.py": source}, child=child))
    assert result.kinds("src/w.py") == {"unused-import"}


# --- the gaps ---------------------------------------------------------------------------------


def _reports_something(tmp_path: Path, files: dict[str, str]) -> bool:
    return bool(_check(_project(tmp_path, files)).found)


@pytest.mark.xfail(strict=True, reason="reportUnnecessaryIsInstance: pyrefly adds `redundant-type-check` in 1.6.0")
def test_gap_isinstance_of_the_declared_type_is_not_reported(tmp_path: Path):
    assert _reports_something(
        tmp_path, {"src/m.py": "def f(x: int) -> int:\n    if isinstance(x, int):\n        return 1\n    return 2\n"}
    )


@pytest.mark.xfail(strict=True, reason="reportUnusedFunction and reportUnusedClass have no pyrefly kind")
def test_gap_an_unused_private_function_is_not_reported(tmp_path: Path):
    assert _reports_something(tmp_path, {"src/m.py": "def _never_called() -> int:\n    return 1\n"})


@pytest.mark.xfail(strict=True, reason="reportImportCycles: pyrefly adds `import-cycle` in 1.6.0")
def test_gap_an_import_cycle_is_not_reported(tmp_path: Path):
    files = {"src/a.py": "import b\n\nx = b\n", "src/b.py": "import a\n\ny = a\n"}
    assert _reports_something(tmp_path, files)


@pytest.mark.xfail(strict=True, reason="reportPropertyTypeMismatch: pyrefly adds `property-type-mismatch` in 1.6.0")
def test_gap_a_property_setter_that_disagrees_with_its_getter_is_not_reported(tmp_path: Path):
    source = (
        "class A:\n    @property\n    def v(self) -> int:\n        return 1\n\n    @v.setter\n"
        "    def v(self, value: str) -> None:\n        pass\n"
    )
    assert _reports_something(tmp_path, {"src/m.py": source})


@pytest.mark.xfail(strict=True, reason="pyrefly does not treat code after a `sys.platform` early return as unreachable")
def test_gap_code_after_a_platform_early_return_is_still_checked(tmp_path: Path):
    source = (
        "import sys\n\n\ndef f() -> None:\n    if sys.platform != 'win32':\n        return\n"
        "    import winreg\n\n    winreg.HKEY_CURRENT_USER\n"
    )
    child = _CHILD + 'python-platform = "linux"\n'
    assert not _check(_project(tmp_path, {"src/m.py": source}, child=child)).found


@pytest.mark.xfail(
    strict=True, reason="an installed library with no stubs and no py.typed is silent, where basedpyright warns"
)
def test_gap_an_untyped_installed_library_is_not_reported(tmp_path: Path):
    site = tmp_path / "site"
    _write(site, {"untyped_lib/__init__.py": "def f(x):\n    return x\n"})
    child = _CHILD + f'search-path = ["{site.as_posix()}"]\n'
    assert _check(_project(tmp_path / "p", {"src/m.py": "import untyped_lib\n\nuntyped_lib.f(1)\n"}, child=child)).found
