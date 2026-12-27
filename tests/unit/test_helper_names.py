"""Tests for repo_tasks.helper_names: which of a test helper's users a change to it can reach."""

import pytest

from repo_tasks.helper_names import (
    changed_names,
    fixture_modules,
    fixture_names,
    names_taken,
    requested,
    users,
)

_BEFORE = """from pkg import world

SIZE = 3


def room():
    return SIZE


def hall():
    return room()


def yard():
    return 1
"""
_MODULES = frozenset({"builders", "unit.builders", "tests.unit.builders"})


@pytest.mark.parametrize(
    ("after", "expected"),
    [
        (_BEFORE, set()),
        (_BEFORE.replace("return 1", "return 2"), {"yard"}),
        (_BEFORE.replace("SIZE = 3", "SIZE = 4"), {"SIZE", "room", "hall"}),
        (_BEFORE + "\n\ndef shed():\n    return 0\n", {"shed"}),
    ],
    ids=["nothing", "one", "and-what-refers-to-it", "added"],
)
def test_the_changed_names_are_the_edited_ones_and_what_refers_to_them(after, expected):
    assert changed_names(_BEFORE, after) == expected


def test_a_statement_that_defines_no_name_means_it_cannot_be_told():
    assert changed_names(_BEFORE, _BEFORE + "\nprint(SIZE)\n") is None


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("from builders import room, yard\n", {"room", "yard"}),
        ("import builders\nbuilders.room()\n", {"room"}),
        ("from tests.unit import builders\nbuilders.hall()\n", {"hall"}),
        ("from builders import *\n", None),
        ("import builders\nuse(builders)\n", None),
        ("import tests.unit.builders\n", None),
    ],
    ids=["names", "attribute", "from-package", "star", "passed-around", "dotted-import"],
)
def test_the_names_a_file_takes(source, expected):
    assert names_taken(source, _MODULES) == expected


def test_fixtures_go_by_their_declared_name_and_are_asked_by_argument_or_mark():
    game = "@pytest.fixture\ndef game():\n    pass\n"
    conftest = f'import pytest\n\n\n{game}\n\n@fixture(name="town")\ndef _t():\n    pass\n'
    assert fixture_names(conftest) == {"game", "town"}
    test = 'import pytest\n\n\n@pytest.mark.usefixtures("town")\ndef test_a(game):\n    pass\n'
    assert requested(test) == {"town", "game"}


def test_only_the_users_of_a_changed_name_are_reached_a_conftest_through_its_fixtures():
    after = _BEFORE.replace("return 1", "return 2")
    conftest = "import pytest\nfrom builders import yard\n\n\n@pytest.fixture\ndef garden():\n    return yard()\n"
    tests = {
        "tests/unit/test_yard.py": "from builders import yard\n",
        "tests/unit/test_room.py": "from builders import room\n",
        "tests/unit/test_garden.py": "def test_a(garden):\n    pass\n",
    }
    importers = {path: (source, "") for path, source in tests.items() if "builders" in source}
    importers["tests/unit/conftest.py"] = (conftest, "tests.unit")
    asks = {path: requested(source) for path, source in tests.items()}
    found = users(_MODULES, _BEFORE, after, importers, tests, asks, {})
    assert found == {"tests/unit/test_yard.py", "tests/unit/test_garden.py"}


def test_another_helper_passing_a_name_on_means_every_user():
    after = _BEFORE.replace("return 1", "return 2")
    importers = {"tests/unit/other.py": ("from builders import yard\n", "tests.unit")}
    assert users(_MODULES, _BEFORE, after, importers, {}, {}, {}) is None


def test_a_fixture_brings_only_the_modules_it_names_through_the_conftests_own_definitions():
    conftest = """import pytest
from pkg import hooks, state, town, world

if TYPE_CHECKING:
    from pkg.types import Game

SEED = world.seed()


def build():
    return town.build(SEED)


def pytest_configure(config):
    hooks.install()


@pytest.fixture
def game():
    return build()


@pytest.fixture(name="saved")
def _saved(game) -> Game:
    import pkg.save

    return pkg.save.write(game)


@pytest.fixture
def flying():
    return state.flight()
"""
    known = frozenset({"pkg", "pkg.hooks", "pkg.state", "pkg.town", "pkg.world", "pkg.types", "pkg.save"})
    brought = fixture_modules(conftest, "tests.unit", known)
    assert brought["game"] == {"pkg.town", "pkg.world"}
    assert brought["saved"] == {"pkg.town", "pkg.world", "pkg.types", "pkg.save"}
    assert brought["flying"] == {"pkg.state"}


_ROUTE = "def route():\n    return 1\n\n\n"


@pytest.mark.parametrize(
    "other",
    [
        "def other(route):\n    return route\n",
        "def other(*route):\n    return route\n",
        "def other():\n    route = 2\n    return route\n",
        "def other():\n    for route in ():\n        print(route)\n",
        "def other(path):\n    with open(path) as route:\n        return route\n",
        "def other():\n    return [route for route in ()]\n",
        "def other():\n    import route\n\n    return route\n",
        "def other():\n    return lambda route: route\n",
        "def other(route):\n    def inner():\n        return route\n\n    return inner\n",
    ],
    ids=["parameter", "star", "assigned", "loop", "with", "comprehension", "import", "lambda", "closure"],
)
def test_a_local_name_is_not_a_use_of_the_definition_it_shares_it_with(other):
    before, after = _ROUTE + other, _ROUTE.replace("1", "2") + other
    assert changed_names(before, after) == {"route"}


@pytest.mark.parametrize(
    "user",
    [
        "def user():\n    return route()\n",
        "def user(route=route):\n    return route\n",
        "def user():\n    global route\n    route = route\n",
        "def user():\n    [route for route in ()]\n    return route()\n",
        "class user:\n    route = 1\n\n    def m(self):\n        return route()\n",
        "@pytest.fixture\ndef user(route):\n    return route\n",
        "@pytest.fixture\ndef user(route):\n    return 1\n",
        "def test_user(route):\n    assert route\n",
        "@route\ndef user():\n    return 1\n",
    ],
    ids=["call", "default", "global", "comprehension", "method", "fixture", "fixture-unused", "test", "decorator"],
)
def test_a_real_use_of_a_changed_definition_is_still_followed(user):
    before, after = _ROUTE + user, _ROUTE.replace("1\n", "2\n", 1) + user
    found = changed_names(before, after) or frozenset()
    assert found & {"user", "test_user"}
