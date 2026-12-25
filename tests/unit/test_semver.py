"""The version rules of `semver.check`, one case per rule and per kind of branch. `check` is pure, so a
rule that is wrong fails here and not in a release. The readers that feed it are tested in test_tags.py."""

import pytest
from invoke import MockContext, Result

from repo_tasks import semver
from repo_tasks.semver import _develop_or_none
from repo_tasks.version import Version

V = Version.parse


def _released(*versions: str) -> list[Version]:
    return sorted((V(v) for v in versions), key=Version.key)


def _check(branch, current, released=("1.3.0",), reachable: str | None = "1.3.0", trunk="main", develop="develop"):
    return semver.check(branch, current, trunk, develop, _released(*released), V(reachable) if reachable else None)


# ---------------------------------------------------------------------------
# develop: a development version above every release
# ---------------------------------------------------------------------------


def test_develop_on_a_development_version_above_the_latest_release_is_right():
    assert _check("develop", "1.4.0.dev0") == []


def test_develop_holding_a_released_number_is_the_careless_merge_this_exists_to_catch():
    problems = _check("develop", "1.3.0")
    assert len(problems) == 2
    assert "not a development version" in problems[0]
    assert "not above the latest release v1.3.0" in problems[1]


def test_develop_holding_a_candidate_is_wrong():
    assert "not a development version" in _check("develop", "1.4.0rc1")[0]


def test_develop_below_a_release_made_elsewhere_is_wrong_even_as_a_development_version():
    # a hotfix 1.3.1 shipped while develop sat at 1.3.0.dev0 would be a stale line
    assert "not above the latest release v1.3.1" in _check("develop", "1.3.0.dev0", released=("1.3.0", "1.3.1"))[0]


def test_a_repo_with_no_release_yet_asks_only_for_a_development_version():
    assert _check("develop", "0.1.0.dev0", released=(), reachable=None) == []
    assert "not a development version" in _check("develop", "0.1.0", released=(), reachable=None)[0]


# ---------------------------------------------------------------------------
# the trunk, release and hotfix lines, support, and everything else
# ---------------------------------------------------------------------------


def test_the_trunk_holds_a_final_version_not_below_the_latest_release_it_contains():
    assert _check("main", "1.3.0") == []
    assert _check("main", "1.3.1") == []  # the merge landed and the tag is not pushed yet
    assert "not final" in _check("main", "1.4.0rc1")[0]
    assert "not final" in _check("main", "1.4.0.dev0")[0]
    assert "backwards" in _check("main", "1.2.9")[0]


def test_a_release_branch_holds_a_candidate_or_the_final_of_the_version_it_is_named_for():
    assert _check("release/1.4.0", "1.4.0rc2") == []
    assert _check("release/1.4.0", "1.4.0") == []
    assert "named for 1.4.0" in _check("release/1.4.0", "1.5.0rc1")[0]
    assert "named for 1.4.0" in _check("release/1.4.0", "1.4.0.dev0")[0]


def test_a_release_branch_must_ship_something_above_the_latest_release():
    assert "not above v1.3.0" in _check("release/1.3.0", "1.3.0rc1")[0]


def test_a_hotfix_is_checked_like_a_release_line():
    assert _check("hotfix/1.3.1", "1.3.1") == []
    assert "named for 1.3.1" in _check("hotfix/1.3.1", "1.3.2")[0]


@pytest.mark.parametrize(
    "held", ["1.5.0.dev0", "1.5.0rc1", "1.5.0"], ids=["develop", "open release", "finished release"]
)
def test_a_sync_branch_is_above_the_version_it_carries(held):
    assert _check("sync/v1.4.0", held) == []


@pytest.mark.parametrize("held", ["1.4.0", "1.4.0rc2", "1.4.0.dev0"])
def test_a_sync_branch_resolved_to_the_released_side_is_caught(held):
    """A person resolving its conflict by hand picks a side of the version line, and this is the wrong one."""
    (problem,) = _check("sync/v1.4.0", held)
    assert "must stay above 1.4.0" in problem
    assert "inv gitflow.release-finalize" in problem
    assert "inv semver.set-next" in problem  # finalize deleted the branch, and the sync is made by hand


def test_a_support_line_holds_shipped_patches_and_never_goes_backwards():
    line = {"released": ("1.2.4", "1.2.5", "1.3.0"), "reachable": "1.2.5"}
    assert _check("support/1.2.x", "1.2.5", **line) == []
    assert "not final" in _check("support/1.2.x", "1.2.6rc1", **line)[0]
    assert "below the latest release it contains (v1.2.5)" in _check("support/1.2.x", "1.2.4", **line)[0]


def test_a_support_patch_is_named_for_the_version_it_ships_and_is_above_the_line():
    line = {"released": ("1.2.4", "1.2.5", "1.3.0"), "reachable": "1.2.5"}
    assert _check("support-hotfix/1.2.x/1.2.6", "1.2.6", **line) == []
    assert "named for 1.2.6" in _check("support-hotfix/1.2.x/1.2.6", "1.2.7", **line)[0]
    assert "not above v1.2.5" in _check("support-hotfix/1.2.x/1.2.5", "1.2.5", **line)[0]


def test_a_feature_branch_may_not_carry_a_number_a_tag_already_names():
    assert _check("feature/x", "1.4.0.dev0") == []
    assert "tag already names" in _check("feature/x", "1.3.0")[0]


def test_a_dev_build_is_never_a_committed_version():
    assert "never committed" in _check("develop", "1.4.0.dev3+gabc1234")[0]


def test_a_version_this_package_does_not_write_is_reported_by_name():
    assert "unsupported version" in _check("develop", "1.4")[0]


def test_in_a_trunk_based_repository_topic_branches_hold_the_released_version():
    """No develop branch exists, so a feature branch off the trunk carries the last release, as it must."""
    assert semver.check("feature/x", "1.3.0", "main", None, _released("1.3.0"), V("1.3.0")) == []
    assert "not final" in semver.check("main", "1.4.0.dev0", "main", None, _released("1.3.0"), V("1.3.0"))[0]


def test_a_repository_with_no_develop_branch_has_no_development_rule(facts, monkeypatch):
    monkeypatch.setattr(semver, "_develop_or_none", lambda c: None)
    facts["branch"] = "feature/x"
    facts["version"] = "1.3.0"
    semver.verify.body(MockContext())


@pytest.mark.parametrize(("refs", "expected"), [("refs/remotes/origin/develop\n", "develop"), ("", None)])
def test_the_development_branch_is_looked_for_here_and_on_origin(refs, expected):
    command = 'git for-each-ref --format="%(refname)" refs/heads/develop refs/remotes/origin/develop'
    assert _develop_or_none(MockContext(run={command: Result(stdout=refs, exited=0)})) == expected


def test_on_a_trunk_only_repository_the_trunk_is_never_asked_to_be_a_development_version():
    # trunkflow has no develop: the same branch is trunk and develop, and the trunk rule wins
    assert _check("main", "1.3.0", develop="main") == []


# ---------------------------------------------------------------------------
# the tasks: verify reads the facts, set_next writes one version through set_version
# ---------------------------------------------------------------------------


@pytest.fixture
def facts(monkeypatch):
    """Point the two tasks at a repository that has released 1.3.0, on a branch and version of the
    test's choosing, and record what `set_version` is asked to write."""
    state = {"branch": "develop", "version": "1.4.0.dev0", "written": []}
    monkeypatch.setattr(semver, "current_branch", lambda c: state["branch"])
    monkeypatch.setattr(semver, "_develop_or_none", lambda c: "develop")
    monkeypatch.setattr(semver, "current_version", lambda c, group=None: state["version"])
    monkeypatch.setattr(semver, "released_versions", lambda c: [V("1.3.0")])
    monkeypatch.setattr(semver, "latest_release", lambda c, ref=None: V("1.3.0"))
    monkeypatch.setattr(semver, "set_version", lambda c, new, group=None: state["written"].append(new))
    return state


def test_verify_passes_silently_for_a_branch_that_is_right(facts, capsys):
    semver.verify.body(MockContext())
    assert "is right for this branch" in capsys.readouterr().out


def test_verify_raises_every_problem_with_its_fix_when_develop_holds_a_released_number(facts):
    facts["version"] = "1.3.0"
    with pytest.raises(ValueError, match=r"not a development version.*\n.*not above the latest release v1.3.0"):
        semver.verify.body(MockContext())


def test_verify_can_check_as_another_branch(facts):
    facts["branch"] = "feature/x"
    facts["version"] = "1.3.0"
    with pytest.raises(ValueError, match="a tag already names"):
        semver.verify.body(MockContext())


@pytest.mark.parametrize(
    ("known", "expected"),
    [
        (["feature/x"], "feature/x"),  # a local branch is read as it is
        (["origin/feature/x"], "origin/feature/x"),  # a remote-only one through origin
        ([], "HEAD"),  # a pull request's detached checkout names its head branch and holds no ref for it
    ],
)
def test_the_tags_a_branch_contains_are_read_from_the_best_ref_there_is(known, expected):
    c = MockContext(
        run={
            f'git rev-parse --verify --quiet "{ref}"': Result(exited=0 if ref in known else 1)
            for ref in ("feature/x", "origin/feature/x")
        }
    )
    assert semver._history_of(c, "feature/x") == expected


def test_set_next_moves_a_released_number_to_the_next_development_version(facts):
    facts["version"] = "1.3.0"
    semver.set_next.body(MockContext())
    assert facts["written"] == ["1.4.0.dev0"]


def test_set_next_goes_on_by_the_part_the_repository_declares(facts, monkeypatch):
    monkeypatch.setattr(semver, "next_part", lambda: "patch")
    facts["version"] = "1.3.0"
    semver.set_next.body(MockContext())
    assert facts["written"] == ["1.3.1.dev0"]


def test_set_next_never_lowers_a_development_base_raised_on_purpose(facts):
    facts["version"] = "2.0.0.dev0"
    semver.set_next.body(MockContext())
    assert facts["written"] == []


def test_set_next_writes_nothing_when_the_file_already_says_it(facts, capsys):
    semver.set_next.body(MockContext())
    assert facts["written"] == []
    assert "nothing to write" in capsys.readouterr().out


def test_set_next_refuses_a_version_that_is_not_a_development_version_above_the_release(facts):
    with pytest.raises(ValueError, match="not a development version"):
        semver.set_next.body(MockContext(), version="1.4.0")
    with pytest.raises(ValueError, match="not above the latest release"):
        semver.set_next.body(MockContext(), version="1.3.0.dev0")
