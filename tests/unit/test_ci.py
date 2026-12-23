"""Tests for repo_tasks.ci: the commands `status` and `check-actions` build, plus the real logic —
deciding which conclusion is worth stopping for, which run's conclusion counts, which annotations
are worth printing, and when a pinned action counts as behind."""

import json
import shutil

import pytest
from invoke import Exit, MockContext, Result

from repo_tasks import ci


def _listing(*runs: dict[str, object]) -> MockContext:
    return MockContext(run=Result(stdout=json.dumps(list(runs)), exited=0))


def _run(
    conclusion: str | None = "success",
    status: str = "completed",
    run_id: int | None = None,
    **extra: str,
) -> dict[str, object]:
    entry: dict[str, object] = {
        "status": status,
        "workflowName": "CI",
        "headBranch": "main",
        "createdAt": "2026-08-26T10:00:00Z",
        "url": "https://github.com/o/r/actions/runs/1",
        **extra,
    }
    if conclusion is not None:
        entry["conclusion"] = conclusion
    # Absent unless asked for, so the tests that predate annotations keep making exactly one call.
    if run_id is not None:
        entry["databaseId"] = run_id
    return entry


def test_status_builds_the_gh_command_with_branch_and_limit():
    c = _listing(_run())
    ci.status.body(c, branch="develop", limit=3)
    c.run.assert_called_once_with(
        f"gh run list --branch develop --limit 3 --json {ci._FIELDS}",
        echo=True,
        warn=True,
        hide=True,
        # gh colours JSON into a pipe under CLICOLOR_FORCE, which json.loads cannot read.
        env={"CLICOLOR_FORCE": "0"},
    )


def test_status_passes_when_the_latest_run_succeeded(capsys):
    ci.status.body(_listing(_run()))
    assert "success" in capsys.readouterr().out


def test_status_stops_when_the_latest_run_failed(capsys):
    with pytest.raises(Exit) as exc_info:
        ci.status.body(_listing(_run(conclusion="failure")))
    assert exc_info.value.code == 1
    assert "most recent main run failed" in str(exc_info.value.message)


def test_status_ignores_an_older_failure(capsys):
    # An older failure that has since been fixed is history, not a reason to block the next push.
    ci.status.body(_listing(_run(), _run(conclusion="failure")))
    assert "failure" in capsys.readouterr().out


def test_status_does_not_stop_on_a_cancelled_run():
    # Usually the concurrency group doing its job when a newer push superseded an older run.
    ci.status.body(_listing(_run(conclusion="cancelled")))


def test_status_tolerates_a_run_still_in_progress(capsys):
    # No conclusion yet — reported by its status rather than treated as unknown-and-failed.
    ci.status.body(_listing(_run(conclusion=None, status="in_progress")))
    assert "in_progress" in capsys.readouterr().out


def test_status_reports_a_repo_with_no_runs(capsys):
    ci.status.body(MockContext(run=Result(stdout="[]", exited=0)))
    assert "no runs recorded" in capsys.readouterr().out


def test_status_surfaces_a_gh_failure_rather_than_parsing_nothing():
    # An unauthenticated gh, or a repo with no remote, must not read as "no runs".
    c = MockContext(run=Result(stdout="", stderr="gh: not authenticated\n", exited=4))
    with pytest.raises(Exit) as exc_info:
        ci.status.body(c)
    assert exc_info.value.code == 4


def _annotated(*, jobs: str, annotations: list[dict[str, str]], run_id: int = 7) -> MockContext:
    """A context answering all three calls `status` makes when the run carries a databaseId: the
    run listing, that run's job ids, and each job's annotations. Keyed by command, because a single
    Result would answer the run listing to every one of them."""
    listing = json.dumps([_run(run_id=run_id)])
    return MockContext(
        run={
            f"gh run list --branch main --limit 10 --json {ci._FIELDS}": Result(stdout=listing, exited=0),
            f'gh api repos/{{owner}}/{{repo}}/actions/runs/{run_id}/jobs --jq ".jobs[].id"': Result(
                stdout=jobs, exited=0
            ),
            "gh api repos/{owner}/{repo}/check-runs/11/annotations": Result(stdout=json.dumps(annotations), exited=0),
            "gh api repos/{owner}/{repo}/check-runs/12/annotations": Result(stdout=json.dumps(annotations), exited=0),
        }
    )


_DEPRECATION = {
    "annotation_level": "warning",
    "message": (
        "Node.js 20 is deprecated. The following actions target Node.js 20 but are being\n"
        "forced to run on Node.js 24: actions/checkout@v4."
    ),
}


def test_status_prints_a_warning_annotation_on_a_green_run(capsys):
    # The whole point: the run passed, and the deprecation is only visible here.
    c = _annotated(jobs="11\n", annotations=[_DEPRECATION])
    ci.status.body(c)
    out = capsys.readouterr().out
    assert "success" in out
    assert "warning: Node.js 20 is deprecated." in out
    # Re-wrapped onto one line, so a multi-line upstream message stays greppable.
    assert "deprecated. The following actions" in out


def test_status_asks_gh_for_uncoloured_json_wherever_it_parses_json():
    """gh colours JSON into a pipe under `CLICOLOR_FORCE`, and `json.loads` cannot read the result.
    The two calls whose raw JSON is parsed must switch that off; the `--jq` call returns bare ids and
    does not need to."""
    c = _annotated(jobs="11\n", annotations=[_DEPRECATION])
    ci.status.body(c)
    envs = {call.args[0]: call.kwargs.get("env") for call in c.run.call_args_list}
    assert envs[f"gh run list --branch main --limit 10 --json {ci._FIELDS}"] == {"CLICOLOR_FORCE": "0"}
    assert envs["gh api repos/{owner}/{repo}/check-runs/11/annotations"] == {"CLICOLOR_FORCE": "0"}


def test_status_says_a_matrix_deprecation_once(capsys):
    # Every job of a matrix carries the same annotation; five jobs must not mean five lines.
    c = _annotated(jobs="11\n12\n", annotations=[_DEPRECATION])
    ci.status.body(c)
    assert capsys.readouterr().out.count("Node.js 20 is deprecated") == 1


def test_status_ignores_notice_level_annotations(capsys):
    c = _annotated(jobs="11\n", annotations=[{"annotation_level": "notice", "message": "cache restored"}])
    ci.status.body(c)
    assert "cache restored" not in capsys.readouterr().out


def test_status_does_not_stop_on_an_annotation():
    # An annotation is upstream naming a deadline, not a break — reporting only, by design.
    ci.status.body(_annotated(jobs="11\n", annotations=[_DEPRECATION]))


def test_status_skips_annotations_when_the_listing_has_no_run_id(capsys):
    # Nothing to ask about, and no second call worth making.
    c = _listing(_run())
    ci.status.body(c)
    assert "warning" not in capsys.readouterr().out


def test_status_survives_a_token_that_cannot_read_check_runs(capsys):
    # The status report is the task's real job; a missing scope must not turn it into an error.
    listing = json.dumps([_run(run_id=7)])
    c = MockContext(
        run={
            f"gh run list --branch main --limit 10 --json {ci._FIELDS}": Result(stdout=listing, exited=0),
            'gh api repos/{owner}/{repo}/actions/runs/7/jobs --jq ".jobs[].id"': Result(
                stdout="", stderr="HTTP 403", exited=1
            ),
        }
    )
    ci.status.body(c)
    assert "success" in capsys.readouterr().out


# --- check-actions -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("pinned", "latest", "expected"),
    [
        # A bare major is a moving tag: it already resolves to the newest release under it, so it
        # is current however far the patch line has moved. This is the case a naive string or
        # full-tuple comparison gets wrong, and it is the common one.
        ("v7", "v7.0.1", False),
        ("v7.0.1", "v7.0.1", False),
        # A real major behind, at both precisions the family actually writes.
        ("v9.0.0", "v10.0.1", True),
        ("v3", "v4.6.0", True),
        # Fewer digits upstream than in the pin still ranks, rather than falling off the end.
        ("v9.0.0", "v10", True),
        # A zero-major action, which several devcontainer/CI actions are.
        ("v0.3", "v0.4", True),
        ("v0.3", "v0.3.2", False),
        # No version at all on one side: unrankable, and saying so beats guessing.
        ("main", "v7.0.1", None),
        ("v7", "release-2026-08", None),
    ],
)
def test_is_behind_compares_at_the_precision_the_pin_states(pinned, latest, expected):
    assert ci._is_behind(pinned, latest) is expected


def test_uses_reads_every_shape_a_workflow_writes():
    text = """
jobs:
  quality:
    steps:
      - uses: actions/checkout@v7
      - name: Install uv
        uses: "astral-sh/setup-uv@v10.0.1"
      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4
"""
    uses = ci._uses_in(text, "ci.yml")
    assert [(u.action, u.version) for u in uses] == [
        ("actions/checkout", "v7"),
        ("astral-sh/setup-uv", "v10.0.1"),
        # A SHA says nothing on its own; the version is the comment beside it.
        ("actions/checkout", "v4"),
    ]


def test_uses_reports_a_sha_pin_with_no_version_comment():
    # Its own finding: zizmor's unpinned-uses policy wants the comment, and without it nothing —
    # this task included — can say what the pin actually is.
    uses = ci._uses_in("      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262\n", "ci.yml")
    assert uses[0].version is None


def test_uses_skips_what_is_nobody_release_to_track():
    text = """
      - uses: ./.github/actions/setup
      - uses: docker://alpine:3.20
      - uses: actions/checkout@v7
"""
    assert [u.action for u in ci._uses_in(text, "ci.yml")] == ["actions/checkout"]


def test_uses_reduces_a_reusable_workflow_to_its_repo():
    uses = ci._uses_in("    uses: octo/org/.github/workflows/release.yml@v2\n", "release.yml")
    assert uses[0].action == "octo/org"


def test_reusable_pins_keeps_the_path_that_uses_in_deliberately_drops():
    """The two readers answer different questions off one grammar: `_uses_in` wants whose releases to
    track, so it reduces a ref to `owner/repo`; this wants *which workflow* is being called."""
    text = """
jobs:
  security:
    uses: TheodoreAD/repo-tasks/.github/workflows/security-reusable.yml@11d5960a326750d5838078e36cf38b85af677262
  other:
    uses: someone/else/.github/workflows/security-reusable.yml@v1
  build:
    steps:
      - uses: actions/checkout@v7
"""
    pins = ci.reusable_pins(text, ".github/workflows/security-reusable.yml")
    assert pins == ["11d5960a326750d5838078e36cf38b85af677262", "v1"]
    assert ci.reusable_pins(text, ".github/workflows/absent.yml") == []


def test_reusable_pins_ignores_a_matching_path_with_no_ref():
    # `uses:` without `@<ref>` is not a pin, and `_uses_in` skips it for the same reason.
    assert ci.reusable_pins("    uses: octo/org/.github/workflows/release.yml\n", "release.yml") == []


def test_check_actions_noops_cleanly_in_a_repo_with_no_workflows(capsys):
    c = MockContext(run=Result(stdout="", exited=0))
    ci.check_actions.body(c)
    assert "nothing to do" in capsys.readouterr().out


def _workflow_repo(tmp_path, body: str) -> MockContext:
    workflow = tmp_path / "ci.yml"
    workflow.write_text(body, encoding="utf-8")
    return MockContext(
        run={
            f'git ls-files --cached --others --exclude-standard -- "{tmp_path}/*.yml" "{tmp_path}/*.yaml"': Result(
                stdout=f"{workflow}\n", exited=0
            ),
            "gh api repos/astral-sh/setup-uv/releases/latest --jq .tag_name": Result(stdout="v10.0.1\n", exited=0),
            "gh api repos/actions/checkout/releases/latest --jq .tag_name": Result(stdout="v7.0.1\n", exited=0),
        }
    )


def test_check_actions_names_what_is_behind_and_counts_it(tmp_path, capsys):
    c = _workflow_repo(tmp_path, "      - uses: astral-sh/setup-uv@v9.0.0\n      - uses: actions/checkout@v7\n")
    ci.check_actions.body(c, path=str(tmp_path))
    out = capsys.readouterr().out
    assert "astral-sh/setup-uv@v9.0.0  BEHIND — latest v10.0.1" in out
    assert "actions/checkout@v7  current (latest v7.0.1)" in out
    assert "1 of 2 action(s) behind" in out


def test_check_actions_reports_an_action_that_publishes_no_releases(tmp_path, capsys):
    workflow = tmp_path / "ci.yml"
    workflow.write_text("      - uses: some/action@v1\n", encoding="utf-8")
    c = MockContext(
        run={
            f'git ls-files --cached --others --exclude-standard -- "{tmp_path}/*.yml" "{tmp_path}/*.yaml"': Result(
                stdout=f"{workflow}\n", exited=0
            ),
            "gh api repos/some/action/releases/latest --jq .tag_name": Result(stdout="", stderr="HTTP 404", exited=1),
        }
    )
    ci.check_actions.body(c, path=str(tmp_path))
    assert "publishes no releases" in capsys.readouterr().out


def test_check_actions_stops_when_gh_cannot_answer(tmp_path):
    c = _workflow_repo(tmp_path, "      - uses: actions/checkout@v7\n")
    c.set_result_for(
        "run",
        "gh api repos/actions/checkout/releases/latest --jq .tag_name",
        Result(stderr="To get started with GitHub CLI, please run:  gh auth login", exited=4),
    )
    with pytest.raises(Exit, match="gh auth login"):
        ci.check_actions.body(c, path=str(tmp_path))


_CHECKOUT_SHA = "3d3c42e5aac5ba805825da76410c181273ba90b1"
_OTHER_SHA = "11d5960a326750d5838078e36cf38b85af677262"


def _pinned_repo(tmp_path, body: str, tag_commits: dict[str, Result]) -> MockContext:
    workflow = tmp_path / "ci.yml"
    workflow.write_text(body, encoding="utf-8")
    return MockContext(
        run={
            f'git ls-files --cached --others --exclude-standard -- "{tmp_path}/*.yml" "{tmp_path}/*.yaml"': Result(
                stdout=f"{workflow}\n", exited=0
            ),
            "gh api repos/actions/checkout/releases/latest --jq .tag_name": Result(stdout="v7.0.1\n", exited=0),
            **tag_commits,
        }
    )


def test_uses_keeps_the_sha_a_pin_names():
    uses = ci._uses_in(f"      - uses: actions/checkout@{_CHECKOUT_SHA} # v7.0.1\n      - uses: a/b@v1\n", "ci.yml")
    assert [u.sha for u in uses] == [_CHECKOUT_SHA, None]


def test_check_actions_is_silent_about_a_true_pin_comment(tmp_path, capsys):
    c = _pinned_repo(
        tmp_path,
        f"      - uses: actions/checkout@{_CHECKOUT_SHA} # v7.0.1\n",
        {"gh api repos/actions/checkout/commits/v7.0.1 --jq .sha": Result(stdout=f"{_CHECKOUT_SHA}\n", exited=0)},
    )
    ci.check_actions.body(c, path=str(tmp_path))
    out = capsys.readouterr().out
    assert "UNTRUE" not in out
    assert "0 of 1 action(s) behind\n" in out


def test_check_actions_reports_a_comment_that_names_another_commit(tmp_path, capsys):
    """The case the currency verdict alone reads as current: the comment says the latest release,
    and the SHA beside it is something else."""
    c = _pinned_repo(
        tmp_path,
        f"      - uses: actions/checkout@{_OTHER_SHA} # v7.0.1\n",
        {"gh api repos/actions/checkout/commits/v7.0.1 --jq .sha": Result(stdout=f"{_CHECKOUT_SHA}\n", exited=0)},
    )
    ci.check_actions.body(c, path=str(tmp_path))
    out = capsys.readouterr().out
    expected = f"UNTRUE COMMENT — says v7.0.1, but v7.0.1 is {_CHECKOUT_SHA[:12]}"
    assert f"actions/checkout@{_OTHER_SHA[:12]}  {expected}" in out
    assert "1 SHA pin(s) whose version comment is untrue" in out


def test_check_actions_reports_a_comment_naming_a_tag_that_does_not_exist(tmp_path, capsys):
    c = _pinned_repo(
        tmp_path,
        f"      - uses: actions/checkout@{_CHECKOUT_SHA} # v7.9.9\n",
        {"gh api repos/actions/checkout/commits/v7.9.9 --jq .sha": Result(stderr="HTTP 422", exited=1)},
    )
    ci.check_actions.body(c, path=str(tmp_path))
    assert "says v7.9.9, but v7.9.9 is not a tag of actions/checkout" in capsys.readouterr().out


def test_check_actions_does_not_stop_on_a_behind_action(tmp_path):
    # Report-only by design: nobody's commit runs this, so a non-zero exit blocks nothing and would
    # only train its reader to ignore it.
    c = _workflow_repo(tmp_path, "      - uses: astral-sh/setup-uv@v9.0.0\n")
    ci.check_actions.body(c, path=str(tmp_path))


def test_require_gh_returns_silently_when_gh_is_present(monkeypatch, capsys):
    monkeypatch.setattr(shutil, "which", lambda _: "/usr/bin/gh")
    ci._require_gh()
    assert capsys.readouterr().out == ""


def test_require_gh_names_the_cli_and_never_the_dependency_group(monkeypatch, capsys):
    """The remediation `configs.require_tool` prints is wrong for `gh` and only for `gh`: that
    message names the repo-tasks-quality manifest and tells the reader to sync a dependency group,
    and no dependency group has ever supplied the GitHub CLI. A consumer following it would run
    three commands and find nothing changed."""
    monkeypatch.setattr(shutil, "which", lambda _: None)
    with pytest.raises(Exit) as exc_info:
        ci._require_gh()
    assert exc_info.value.code == 1
    out = capsys.readouterr().out
    assert "cli.github.com" in out
    assert "gh auth login" in out
    assert "dependency-groups.dev" not in out
    assert "repo-tasks-quality" not in out


_COMMIT = "a" * 40


def _promotable(runs: list[dict[str, str]]) -> MockContext:
    return MockContext(
        run={
            "git fetch --quiet origin main": Result(),
            "git rev-parse origin/main": Result(stdout=f"{_COMMIT}\n"),
            f"gh run list --commit {_COMMIT} --limit 50 --json {ci._FIELDS}": Result(stdout=json.dumps(runs)),
            f"git push origin {_COMMIT}:refs/heads/ci-v1": Result(),
        },
        repeat=True,
    )


def _ran(status: str, conclusion: str) -> dict[str, str]:
    return {"workflowName": "Canary", "status": status, "conclusion": conclusion, "headBranch": "main"}


def test_promote_moves_the_branch_of_the_callers_when_everything_is_green(tmp_cwd, monkeypatch, capsys):
    monkeypatch.setattr(shutil, "which", lambda _: "/usr/bin/gh")
    c = _promotable([_ran("completed", "success"), _ran("completed", "skipped")])
    ci.promote.body(c)
    c.run.assert_any_call(f"git push origin {_COMMIT}:refs/heads/ci-v1", echo=True)
    assert "every caller has it" in capsys.readouterr().out


@pytest.mark.parametrize(
    "runs",
    [
        [],
        [_ran("completed", "success"), _ran("completed", "failure")],
        [_ran("completed", "success"), _ran("completed", "cancelled")],
        [_ran("completed", "success"), _ran("in_progress", "")],
    ],
    ids=["nothing-ran", "one-failed", "one-cancelled", "one-still-runs"],
)
def test_promote_leaves_the_branch_alone_otherwise(tmp_cwd, monkeypatch, runs):
    monkeypatch.setattr(shutil, "which", lambda _: "/usr/bin/gh")
    c = _promotable(runs)
    with pytest.raises(Exit):
        ci.promote.body(c)
    assert not any("git push" in str(call) for call in c.run.call_args_list)
