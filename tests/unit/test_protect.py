"""`repo_tasks.protect`: the rulesets and settings, as data, and how they are sent. The data is what
`contributing/git-operations.md` says; whether GitHub enforces it is shown on a real repository by the
trunk and gitflow twins, so this is each function on its own."""

import json
import re

import pytest
from invoke import MockContext, Result
from invoke.exceptions import UnexpectedExit

from repo_tasks import protect
from repo_tasks.refusal import Refusal


def test_a_gitflow_repository_gets_a_ruleset_per_branch_with_the_methods_that_branch_needs():
    main, develop = protect.desired("gitflow", "main", "develop")
    assert protect.allowed_methods(main) == ["merge"]  # a release or hotfix lands here, and it must be a merge commit
    assert sorted(protect.allowed_methods(develop)) == ["merge", "squash"]  # features squash, the sync merges


def test_a_trunk_repository_gets_one_ruleset_that_squashes():
    (main,) = protect.desired("trunk", "main", "develop")
    assert protect.allowed_methods(main) == ["squash"]


def test_the_branch_names_are_the_repositorys_own():
    main, develop = protect.desired("gitflow", "master", "integration")
    assert main["conditions"]["ref_name"]["include"] == ["refs/heads/master"]
    assert develop["conditions"]["ref_name"]["include"] == ["refs/heads/integration"]


def test_no_ruleset_lets_anyone_bypass_it_and_none_lets_a_force_push_or_deletion_through():
    for item in protect.desired("gitflow", "main", "develop"):
        assert item["bypass_actors"] == []
        assert item["enforcement"] == "active"
        kinds = {rule["type"] for rule in item["rules"]}
        assert {"pull_request", "non_fast_forward", "deletion"} <= kinds


def test_required_checks_are_never_strict_because_that_leaves_the_next_release_behind():
    (main,) = protect.desired("trunk", "main", "develop", ["check", "guard"])
    assert not protect.is_strict(main)
    assert protect.check_contexts(main) == ["check", "guard"]


def test_a_repository_with_no_checks_requires_none():
    for item in protect.desired("gitflow", "main", "develop"):
        assert protect.check_contexts(item) == []


def test_develop_can_take_direct_pushes_and_keeps_its_name_and_the_other_two_rules():
    main, develop = protect.desired("gitflow", "main", "develop", develop_direct=True)
    assert [rule["type"] for rule in develop["rules"]] == ["non_fast_forward", "deletion"]
    before_main, before_develop = protect.desired("gitflow", "main", "develop")
    assert main == before_main  # a release still comes by pull request
    assert develop["name"] == before_develop["name"]  # so that applying it replaces the other in place


@pytest.mark.parametrize(("model", "checks"), [("trunk", None), ("gitflow", ["check"])])
def test_direct_pushes_are_refused_where_they_could_not_work(model, checks):
    with pytest.raises(ValueError, match="--develop-direct is for the gitflow model"):
        protect.desired(model, "main", "develop", develop_checks=checks, develop_direct=True)


@pytest.mark.parametrize(
    ("live", "wanted", "says"),
    [
        (False, True, "develop-takes-squash-and-merge requires a pull request, and should take direct pushes"),
        (True, False, "develop-takes-squash-and-merge takes direct pushes, and should require a pull request"),
        (True, True, None),
    ],
)
def test_status_says_when_develop_is_stricter_or_looser_than_wanted(live, wanted, says):
    rulesets = protect.desired("gitflow", "main", "develop", develop_direct=live)
    c = MockContext(
        run={
            "gh api repos/{owner}/{repo}/rulesets": Result(
                stdout=json.dumps([{"id": n, "name": item["name"]} for n, item in enumerate(rulesets)])
            ),
            **{
                f"gh api repos/{{owner}}/{{repo}}/rulesets/{n}": Result(stdout=json.dumps(item))
                for n, item in enumerate(rulesets)
            },
            "gh api repos/{owner}/{repo}": Result(stdout=json.dumps(protect._SETTINGS)),
        }
    )
    if says is None:
        protect.status.body(c, develop_direct=wanted)
        return
    with pytest.raises(SystemExit) as raised:
        protect.status.body(c, develop_direct=wanted)
    assert str(raised.value) == f"[protect] {says}"


def test_an_unknown_model_is_refused():
    with pytest.raises(ValueError, match="gitflow or trunk"):
        protect.desired("github-flow", "main", "develop")


def test_rebase_merging_is_off_in_the_settings_because_it_rewrites_the_commits():
    assert protect._SETTINGS["allow_rebase_merge"] is False
    assert protect._SETTINGS["delete_branch_on_merge"] is True


def test_apply_creates_what_is_missing_and_updates_what_has_the_same_name(capsys):
    c = MockContext(
        run={
            "gh api repos/{owner}/{repo}/rulesets": Result(
                stdout=json.dumps([{"id": 77, "name": "main-takes-merge-commits-only"}])
            ),
            re.compile(r"gh api -X PATCH repos/\{owner\}/\{repo\} --input .*"): Result(),
            re.compile(r"gh api -X PUT repos/\{owner\}/\{repo\}/rulesets/77 --input .*"): Result(),
            re.compile(r"gh api -X POST repos/\{owner\}/\{repo\}/rulesets --input .*"): Result(),
        }
    )
    protect.apply.body(c, model="gitflow")
    commands = [call[0][0] for call in c.run.call_args_list]
    assert any("-X PUT" in x and "/rulesets/77" in x for x in commands)  # the one that exists is updated in place
    assert sum("-X POST" in x for x in commands) == 1  # develop's is created
    assert "2 ruleset(s) applied" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("stderr", "raised", "says"),
    [
        (
            "gh: Upgrade to GitHub Pro or make this repository public to enable this feature. (HTTP 403)",
            Refusal,
            "public repositories and paid plans",
        ),
        ("gh: Resource not accessible by personal access token (HTTP 403)", UnexpectedExit, "bad command exit code"),
    ],
)
def test_a_repository_that_cannot_have_rulesets_is_told_so_and_other_failures_stay_as_they_are(stderr, raised, says):
    c = MockContext(
        run={
            "gh api repos/{owner}/{repo}/rulesets": Result(stderr=stderr, exited=1),
            re.compile(r"gh api -X PATCH repos/\{owner\}/\{repo\} --input .*"): Result(),
        }
    )
    with pytest.raises(raised, match=says):
        protect.apply.body(c)


def test_a_dry_run_prints_the_rulesets_and_sends_nothing(capsys):
    c = MockContext(run={})
    protect.apply.body(c, model="trunk", dry_run=True)
    assert json.loads(capsys.readouterr().out)["rulesets"][0]["name"] == "main-takes-squash-only"
    assert c.run.call_args_list == []


def test_status_names_what_differs_and_exits_non_zero():
    live = json.dumps(
        {
            "enforcement": "active",
            "bypass_actors": [],
            "rules": [{"type": "pull_request", "parameters": {"allowed_merge_methods": ["squash"]}}],
        }
    )
    c = MockContext(
        run={
            "gh api repos/{owner}/{repo}/rulesets": Result(
                stdout=json.dumps([{"id": 5, "name": "main-takes-squash-only"}])
            ),
            "gh api repos/{owner}/{repo}/rulesets/5": Result(stdout=live),
            "gh api repos/{owner}/{repo}": Result(
                stdout=json.dumps(
                    {
                        "allow_merge_commit": True,
                        "allow_squash_merge": True,
                        "allow_rebase_merge": True,
                        "delete_branch_on_merge": True,
                    }
                )
            ),
        }
    )
    with pytest.raises(SystemExit) as raised:
        protect.status.body(c, model="trunk")
    assert "allow_rebase_merge is True" in str(raised.value)
    assert "main-takes-squash-only allows" not in str(raised.value)  # the methods are right
