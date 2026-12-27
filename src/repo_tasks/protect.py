"""Branch protection as code: the rulesets and repository settings `contributing/git-operations.md` describes.

Which merge method each branch allows is what keeps a gitflow repository's history reconvergent. A release,
a hotfix and a sync pull request must merge with a merge commit, a feature squashes, and a protected trunk
squashes everything, and GitHub enforces `allowed_merge_methods` per **target** branch, so the rule is a
ruleset on each. Written once here and applied by `protect.apply`, it is the same on every repository and
checked by `protect.status`, instead of a JSON file pasted by hand from a document.

Every ruleset has an empty bypass list, so the owner is bound too: a protection the owner can switch off
for themselves in the middle of a release is the one that is off when it matters.
"""

import json
import tempfile
from pathlib import Path
from typing import NotRequired, TypedDict, cast

from invoke import Context, task
from invoke.exceptions import UnexpectedExit

from .projects import develop_branch, trunk_branch
from .refusal import Refusal
from .requirements import GH, NETWORK, requires


class Rule(TypedDict):
    type: str
    parameters: NotRequired[dict[str, object]]


class _RefName(TypedDict):
    include: list[str]
    exclude: list[str]


class _Conditions(TypedDict):
    ref_name: _RefName


class Ruleset(TypedDict):
    name: str
    target: str
    enforcement: str
    conditions: _Conditions
    bypass_actors: list[object]
    rules: list[Rule]


# The methods each branch allows, by branching model. `develop` cannot be merge-only or squash-only: a ruleset sees
# the branch a pull request goes into and never the one it comes from, and the sync pull request into `develop` must
# be a merge commit while a feature squashes. The choice there is whoever merges's.
GITFLOW_MAIN = ["merge"]
GITFLOW_DEVELOP = ["squash", "merge"]
TRUNK_MAIN = ["squash"]

_SETTINGS: dict[str, object] = {
    "allow_merge_commit": True,
    "allow_squash_merge": True,
    "allow_rebase_merge": False,  # a rebase rewrites the commits, so the branch is no ancestor of the trunk
    "delete_branch_on_merge": True,
}


def ruleset(name: str, branch: str, methods: list[str], checks: list[str] | None = None) -> Ruleset:
    """One ruleset: a pull request is required, only `methods` may merge it, and no one bypasses it. With `checks`
    the named status checks must also pass, without requiring the branch to be up to date: after a release merged
    with a merge commit the trunk holds a commit the next release branch lacks, and a strict check would leave it
    BEHIND (measured on a throwaway repository, 2026-12-22)."""
    rules: list[Rule] = [
        {
            "type": "pull_request",
            "parameters": {
                "required_approving_review_count": 0,
                "dismiss_stale_reviews_on_push": False,
                "require_code_owner_review": False,
                "require_last_push_approval": False,
                "required_review_thread_resolution": False,
                "allowed_merge_methods": methods,
            },
        },
        {"type": "non_fast_forward"},
        {"type": "deletion"},
    ]
    if checks:
        rules.append(
            {
                "type": "required_status_checks",
                "parameters": {
                    "strict_required_status_checks_policy": False,
                    "required_status_checks": [{"context": check} for check in checks],
                },
            }
        )
    return {
        "name": name,
        "target": "branch",
        "enforcement": "active",
        "conditions": {"ref_name": {"include": [f"refs/heads/{branch}"], "exclude": []}},
        "bypass_actors": [],
        "rules": rules,
    }


def _open_to_pushes(item: Ruleset) -> Ruleset:
    """The ruleset without its pull request rule: what is left refuses a force push and a deletion. It keeps
    its name, so that `apply` turns one into the other in place, and the name stays true: with rebasing off
    in the settings, a pull request there is still squashed or merged."""
    return {**item, "rules": [rule for rule in item["rules"] if rule["type"] != "pull_request"]}


def desired(
    model: str,
    trunk: str,
    develop: str,
    main_checks: list[str] | None = None,
    develop_checks: list[str] | None = None,
    develop_direct: bool = False,
) -> list[Ruleset]:
    """The rulesets a repository of this branching model should have. Raises on a model it does not know, and
    on `develop_direct` where it could not hold: a trunk repository has no `develop`, and a required check
    refuses a direct push, which has no run yet."""
    if develop_direct and (model != "gitflow" or develop_checks):
        raise Refusal("--develop-direct is for the gitflow model, and without --develop-checks")
    if model == "trunk":
        return [ruleset(f"{trunk}-takes-squash-only", trunk, TRUNK_MAIN, main_checks)]
    if model == "gitflow":
        on_develop = ruleset(f"{develop}-takes-squash-and-merge", develop, GITFLOW_DEVELOP, develop_checks)
        return [
            ruleset(f"{trunk}-takes-merge-commits-only", trunk, GITFLOW_MAIN, main_checks),
            _open_to_pushes(on_develop) if develop_direct else on_develop,
        ]
    raise Refusal(f"unknown model {model!r}: gitflow or trunk")


def allowed_methods(item: Ruleset) -> list[str]:
    """The merge methods a ruleset (ours, or one read back from GitHub, which has the same shape) allows."""
    for rule in item["rules"]:
        if rule["type"] == "pull_request":
            return cast(list[str], rule.get("parameters", {}).get("allowed_merge_methods", []))
    return []


def takes_pushes(item: Ruleset) -> bool:
    """Whether the ruleset lets a commit in without a pull request."""
    return all(rule["type"] != "pull_request" for rule in item["rules"])


def check_contexts(item: Ruleset) -> list[str]:
    """The status checks a ruleset requires, by name."""
    for rule in item["rules"]:
        if rule["type"] == "required_status_checks":
            wanted = cast(list[dict[str, str]], rule.get("parameters", {}).get("required_status_checks", []))
            return [entry["context"] for entry in wanted]
    return []


def is_strict(item: Ruleset) -> bool:
    """Whether the ruleset requires the branch to be up to date before a pull request merges."""
    for rule in item["rules"]:
        if rule["type"] == "required_status_checks":
            return bool(rule.get("parameters", {}).get("strict_required_status_checks_policy"))
    return False


def _split(text: str) -> list[str]:
    return [part.strip() for part in text.split(",") if part.strip()]


def _existing(c: Context) -> dict[str, int]:
    """The repository's rulesets, by name. The whole list is read and parsed here, because filtering it in
    `gh`'s own jq needs a quoted expression, and a quote that works in one shell breaks in another."""
    result = c.run("gh api repos/{owner}/{repo}/rulesets", hide=True, warn=True)
    if not result.ok:
        # GitHub's words for a private repository on the free plan. Any other failure is shown as it came.
        if "Upgrade to GitHub" in result.stderr:
            raise Refusal(
                "[protect] GitHub keeps rulesets for public repositories and paid plans, so this repository can have"
                " none (HTTP 403). `protect.apply` sets the merge settings before it gets here, and those are set."
            )
        raise UnexpectedExit(result)
    listed = cast(list[dict[str, object]], json.loads(result.stdout))
    return {str(item["name"]): cast(int, item["id"]) for item in listed}


def _send(c: Context, method: str, endpoint: str, payload: Ruleset | dict[str, object]) -> None:
    """`gh api` with a JSON body, which it reads from a file rather than from a shell argument."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "body.json"
        _ = path.write_text(json.dumps(payload), encoding="utf-8")
        c.run(f"gh api -X {method} {endpoint} --input {path}", hide=True, echo=True)


_MODEL_HELP = "gitflow (main takes merge commits only, develop both) or trunk (main takes squash only)"
_DIRECT_HELP = "Let commits be pushed to `develop` without a pull request; force pushes and deletion stay refused"


@requires(GH, NETWORK)
@task(
    help={
        "model": _MODEL_HELP,
        "main_checks": "Status checks the trunk requires, comma separated (none by default)",
        "develop_checks": "Status checks `develop` requires, comma separated (none by default)",
        "develop_direct": _DIRECT_HELP,
        "dry_run": "Print what would be sent and change nothing",
    }
)
def apply(
    c: Context,
    model: str = "gitflow",
    main_checks: str = "",
    develop_checks: str = "",
    develop_direct: bool = False,
    dry_run: bool = False,
):
    """Set the repository's merge methods and create or update its rulesets, for the current repository.

    Idempotent: a ruleset of the same name is updated in place, so running it twice leaves one. It never
    deletes one it does not know, so a protection added by hand survives. It does not touch the default
    branch, which is a decision about where pull requests land, not about how they merge."""
    wanted = desired(
        model, trunk_branch(), develop_branch(), _split(main_checks), _split(develop_checks), develop_direct
    )
    if dry_run:
        print(json.dumps({"settings": _SETTINGS, "rulesets": wanted}, indent=2))
        return
    _send(c, "PATCH", "repos/{owner}/{repo}", _SETTINGS)
    have = _existing(c)
    for item in wanted:
        if item["name"] in have:
            _send(c, "PUT", f"repos/{{owner}}/{{repo}}/rulesets/{have[item['name']]}", item)
        else:
            _send(c, "POST", "repos/{owner}/{repo}/rulesets", item)
    print(f"[protect] {len(wanted)} ruleset(s) applied: {', '.join(item['name'] for item in wanted)}")


@requires(GH, NETWORK)
@task(
    help={
        "model": _MODEL_HELP,
        "main_checks": "As for apply",
        "develop_checks": "As for apply",
        "develop_direct": "As for apply",
    }
)
def status(
    c: Context, model: str = "gitflow", main_checks: str = "", develop_checks: str = "", develop_direct: bool = False
):
    """Say what differs between the repository's rulesets and what `apply` would set. Changes nothing,
    and exits non-zero when anything differs, so it can gate a release."""
    wanted = desired(
        model, trunk_branch(), develop_branch(), _split(main_checks), _split(develop_checks), develop_direct
    )
    have = _existing(c)
    problems: list[str] = []
    for item in wanted:
        name = item["name"]
        if name not in have:
            problems.append(f"missing ruleset {name}")
            continue
        live = cast(
            Ruleset, json.loads(c.run(f"gh api repos/{{owner}}/{{repo}}/rulesets/{have[name]}", hide=True).stdout)
        )
        if live["enforcement"] != "active":
            problems.append(f"{name} is {live['enforcement']}, not active")
        if live["bypass_actors"]:
            problems.append(f"{name} lets someone bypass it")
        if takes_pushes(live) != takes_pushes(item):
            problems.append(
                f"{name} takes direct pushes, and should require a pull request"
                if takes_pushes(live)
                else f"{name} requires a pull request, and should take direct pushes"
            )
        elif sorted(allowed_methods(live)) != sorted(allowed_methods(item)):
            problems.append(f"{name} allows {allowed_methods(live)}, not {allowed_methods(item)}")
        if sorted(check_contexts(live)) != sorted(check_contexts(item)):
            problems.append(f"{name} requires {check_contexts(live)}, not {check_contexts(item)}")
        if is_strict(live):
            problems.append(f"{name} requires the branch to be up to date, which leaves the next release BEHIND")
    settings = cast(dict[str, object], json.loads(c.run("gh api repos/{owner}/{repo}", hide=True).stdout))
    problems += [
        f"{key} is {settings.get(key)}, not {value}" for key, value in _SETTINGS.items() if settings.get(key) != value
    ]
    if problems:
        raise SystemExit("\n".join(f"[protect] {p}" for p in problems))
    print("[protect] the rulesets and settings are as wanted")
