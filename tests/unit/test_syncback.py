"""`syncback`'s two pure decisions: which conflicts are only a version (and so settled by the later one),
and what version a branch ends on after a merge. The git it runs around them is exercised against real
repositories in tests/integration/test_gitflow_lab.py."""

import pytest
from invoke import MockContext

from repo_tasks import syncback


def _conflict(ours: str, theirs: str, base: str | None = None) -> str:
    middle = f"||||||| base\n{base}\n" if base is not None else ""
    return f"<<<<<<< HEAD\n{ours}\n{middle}=======\n{theirs}\n>>>>>>> v1.0.0\n"


@pytest.mark.parametrize(
    ("ours", "theirs", "kept"),
    [
        ('version = "1.4.0.dev0"', 'version = "1.3.0"', 'version = "1.4.0.dev0"'),  # develop is ahead
        ('version = "1.3.0.dev0"', 'version = "1.3.0"', 'version = "1.3.0"'),  # the release is final
        ('version = "1.3.0rc2"', 'version = "1.3.1"', 'version = "1.3.1"'),  # a hotfix is above a candidate
        ('version = "1.4.0rc1"', 'version = "1.3.1"', 'version = "1.4.0rc1"'),  # a candidate above a hotfix
        ("version: 1.4.0-dev.0", "version: 1.3.0", "version: 1.4.0-dev.0"),  # a chart spells it in SemVer
        ('version = "1.3.0"', 'version = "1.3.0"', 'version = "1.3.0"'),  # a tie keeps ours
    ],
)
def test_a_conflict_that_is_only_a_version_keeps_the_later_one(ours, theirs, kept):
    text = f"before\n{_conflict(ours, theirs)}after\n"
    assert syncback.resolve_version_conflicts(text) == f"before\n{kept}\nafter\n"


def test_a_three_way_marker_with_a_base_section_is_read_the_same_way():
    text = _conflict('version = "1.4.0.dev0"', 'version = "1.3.0"', base='version = "1.2.0"')
    assert syncback.resolve_version_conflicts(text) == 'version = "1.4.0.dev0"\n'


def test_several_blocks_are_settled_independently():
    text = (
        _conflict('version = "1.4.0.dev0"', 'version = "1.3.0"') + "middle\n" + _conflict('v = "1.0.0"', 'v = "1.1.0"')
    )
    assert syncback.resolve_version_conflicts(text) == 'version = "1.4.0.dev0"\nmiddle\nv = "1.1.0"\n'


@pytest.mark.parametrize(
    "text",
    [
        _conflict("dependencies = [a]", "dependencies = [b]"),  # not a version
        _conflict('version = "1.3.0"', 'name = "x"'),  # lines differ by more than the version
        _conflict('version = "1.3.0"\nextra = 1', 'version = "1.3.1"'),  # a different number of lines
        _conflict('version = "1.3.0" # a', 'version = "1.3.1" # b'),  # a version and a comment that differs
        "<<<<<<< HEAD\nours\n=======\ntheirs\n",  # a marker that never closes
    ],
)
def test_anything_that_is_more_than_a_version_is_left_for_a_person(text):
    assert syncback.resolve_version_conflicts(text) is None


def test_text_with_no_conflict_comes_back_unchanged():
    assert syncback.resolve_version_conflicts("a\nb\n") == "a\nb\n"


def test_line_endings_are_kept():
    text = "a\r\n" + _conflict('version = "1.0.0"', 'version = "1.1.0"').replace("\n", "\r\n") + "b\r\n"
    assert syncback.resolve_version_conflicts(text) == 'a\r\nversion = "1.1.0"\r\nb\r\n'


@pytest.fixture
def versions(monkeypatch):
    """The version file as a test sets it, and a record of what `settle_version` wrote."""
    state = {"now": "1.3.0", "written": []}
    monkeypatch.setattr(syncback, "current_version", lambda c, group=None: state["now"])

    def write(c, new, group=None):
        state["written"].append(new)
        state["now"] = new
        return new

    monkeypatch.setattr(syncback, "set_version", write)
    return state


@pytest.mark.parametrize(
    ("before", "after", "tag", "develop", "expected"),
    [
        ("1.3.0.dev0", "1.3.0", "v1.3.0", True, "1.4.0.dev0"),  # a release: onto the next development version
        ("1.4.0.dev0", "1.3.1", "v1.3.1", True, "1.4.0.dev0"),  # a hotfix: develop keeps its own
        ("2.0.0.dev0", "1.3.0", "v1.3.0", True, "2.0.0.dev0"),  # a raised base is never lowered
        ("1.4.0rc1", "1.3.1", "v1.3.1", False, "1.4.0rc1"),  # a hotfix into a release: the candidate stays
        ("1.3.0", "1.4.0", "v1.4.0", True, "1.5.0.dev0"),  # develop that never held a dev version adopts one
    ],
)
def test_the_version_a_branch_ends_on_after_a_merge(versions, before, after, tag, develop, expected):
    versions["now"] = after
    assert syncback.settle_version(MockContext(), before, tag, develop, None) == expected


def test_nothing_is_written_when_the_merge_already_left_the_right_version(versions):
    versions["now"] = "1.4.0.dev0"
    syncback.settle_version(MockContext(), "1.4.0.dev0", "v1.3.1", True, None)
    assert versions["written"] == []


def test_a_release_branch_target_is_never_moved_to_a_development_version(versions):
    versions["now"] = "1.3.1"
    syncback.settle_version(MockContext(), "1.4.0rc1", "v1.3.1", False, None)
    assert versions["written"] == ["1.4.0rc1"]
