"""The pull-request plumbing both branching models share. The flows that use it are pinned in
test_gitflow.py and test_trunkflow.py; this is each helper on its own."""

import re

import pytest
from invoke import MockContext, Result

from repo_tasks import pullrequest, shell

PR_URL = "https://github.com/example/repo/pull/7"


@pytest.fixture(autouse=True)
def posix_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shell, "WINDOWS", False)


def test_open_pr_pushes_the_branch_then_opens_the_pull_request():
    c = MockContext(
        run={
            "git push -u origin feature/x": Result(exited=0),
            "gh pr create --base develop --head feature/x --title 'A title' --body 'A body'": Result(
                stdout=f"{PR_URL}\n", exited=0
            ),
        }
    )
    assert pullrequest.open_pr(c, "feature/x", "develop", "A title", "A body") == PR_URL
    assert c.run.call_args_list[0][0][0] == "git push -u origin feature/x"


def test_open_pr_quotes_a_title_that_carries_shell_syntax():
    """A title and a body are text, and a double-quoted shell string runs what `$(...)` encloses."""
    c = MockContext(
        run={re.compile(r"git push .*"): Result(exited=0), re.compile(r"gh pr create .*"): Result(stdout="u\n")}
    )
    pullrequest.open_pr(c, "feature/x", "develop", "fix $(hostname)", "body")
    create = c.run.call_args_list[-1][0][0]
    assert "--title 'fix $(hostname)'" in create


@pytest.mark.parametrize("state", ["OPEN", "CLOSED", None])
def test_require_merged_refuses_anything_but_a_merged_pull_request(state):
    result = Result(exited=1) if state is None else Result(stdout=f"{state}\n", exited=0)
    c = MockContext(run={"gh pr view release/1.0.0 --json state --jq .state": result})
    with pytest.raises(ValueError, match="not merged yet"):
        pullrequest.require_merged(c, "release/1.0.0", "main")


def test_require_merged_accepts_a_merged_pull_request():
    c = MockContext(run={"gh pr view release/1.0.0 --json state --jq .state": Result(stdout="MERGED\n", exited=0)})
    pullrequest.require_merged(c, "release/1.0.0", "main")


def test_require_tag_absent_names_the_cause_when_the_tag_exists():
    c = MockContext(run={"git tag --list v1.0.0": Result(stdout="v1.0.0\n", exited=0)})
    with pytest.raises(ValueError, match=r"v1\.0\.0 already exists.*sync/v1\.0\.0"):
        pullrequest.require_tag_absent(c, "v1.0.0")


def test_require_tag_absent_passes_when_there_is_no_such_tag():
    pullrequest.require_tag_absent(MockContext(run={"git tag --list v1.0.0": Result(stdout="", exited=0)}), "v1.0.0")


def test_pr_text_prefers_what_it_is_given_and_reads_the_body_from_a_file(tmp_path):
    body = tmp_path / "body.md"
    body.write_text("From a file.\n", encoding="utf-8")
    assert pullrequest.pr_text("Mine", str(body), "Default", "Placeholder") == ("Mine", "From a file.\n")


def test_visible_words_do_not_count_a_formats_hidden_comments():
    text = "<!-- prs:v1 -->\nOne two three.\n<!-- prs:data\n{ a: 1, b: 2 }\n-->\nfour"
    assert pullrequest.visible_words(text) == 4


def test_a_tables_punctuation_is_not_counted_as_words():
    table = "| Kind | Reaches |\n| --- | --- |\n| **code** | shipped |"
    assert pullrequest.visible_words(table) == 4


def test_a_description_over_the_reviewable_length_is_opened_but_says_so(tmp_path, capsys):
    body = tmp_path / "long.md"
    body.write_text("word " * (pullrequest.REVIEWABLE_WORDS + 50), encoding="utf-8")
    title, text = pullrequest.pr_text("Mine", str(body), "Default", "Placeholder")
    assert (title, len(text.split())) == ("Mine", pullrequest.REVIEWABLE_WORDS + 50)  # the PR still opens
    out = capsys.readouterr().out
    assert f"{pullrequest.REVIEWABLE_WORDS + 50} words" in out
    assert "leave the reasoning to the commits" in out


def test_a_description_within_the_reviewable_length_says_nothing(tmp_path, capsys):
    body = tmp_path / "short.md"
    body.write_text("word " * pullrequest.REVIEWABLE_WORDS, encoding="utf-8")
    _ = pullrequest.pr_text(None, str(body), "Default", "Placeholder")
    assert capsys.readouterr().out == ""


def test_pr_text_falls_back_to_the_placeholder():
    assert pullrequest.pr_text(None, None, "Default", "Placeholder") == ("Default", "Placeholder")


@pytest.mark.parametrize("still_on_origin", [True, False])
def test_delete_finished_branch_removes_it_locally_and_on_origin_only_if_it_is_there(still_on_origin):
    c = MockContext(
        run={
            "git branch -D release/1.0.0": Result(exited=0),
            "git ls-remote --heads origin release/1.0.0": Result(
                stdout="abc\trefs/heads/release/1.0.0\n" if still_on_origin else ""
            ),
            "git push origin --delete release/1.0.0": Result(exited=0),
        }
    )
    pullrequest.delete_finished_branch(c, "release/1.0.0")
    calls = [call[0][0] for call in c.run.call_args_list]
    assert calls[0] == "git branch -D release/1.0.0"
    assert ("git push origin --delete release/1.0.0" in calls) is still_on_origin


def test_pr_text_takes_the_title_a_pr_scribe_description_holds_unless_given_one(tmp_path):
    body = tmp_path / "pr.md"
    body.write_text("<!-- prs:v1 -->\n<!-- prs:title Release 0.2.0: sync -->\n\nWhat ships.\n", encoding="utf-8")
    assert pullrequest.pr_text(None, str(body), "Default", "")[0] == "Release 0.2.0: sync"
    assert pullrequest.pr_text("Mine", str(body), "Default", "")[0] == "Mine"


def test_a_long_pr_scribe_description_is_left_to_its_own_check(tmp_path, capsys):
    body = tmp_path / "pr.md"
    body.write_text("<!-- prs:v1 -->\n" + "word " * (pullrequest.REVIEWABLE_WORDS + 1), encoding="utf-8")
    _ = pullrequest.pr_text(None, str(body), "Default", "")
    assert capsys.readouterr().out == ""


def test_a_draft_is_opened_as_one():
    command = "gh pr create --base main --head release/1 --title T --body B --draft"
    c = MockContext(
        run={"git push -u origin release/1": Result(exited=0), command: Result(stdout=f"{PR_URL}\n", exited=0)}
    )
    assert pullrequest.open_pr(c, "release/1", "main", "T", "B", draft=True) == PR_URL


def test_update_pr_changes_only_what_it_is_given(tmp_path):
    body = tmp_path / "pr.md"
    body.write_text("Described.\n", encoding="utf-8")
    with_body = f"gh pr edit {PR_URL} --body-file {body.as_posix()}"
    with_title = f"gh pr edit {PR_URL} --title New"
    c = MockContext(run={with_body: Result(exited=0), with_title: Result(exited=0)})
    pullrequest.update_pr(c, PR_URL, None, None)
    assert c.run.call_args_list == []
    pullrequest.update_pr(c, PR_URL, None, str(body))
    pullrequest.update_pr(c, PR_URL, "New", None)
    assert [call[0][0] for call in c.run.call_args_list] == [with_body, with_title]


def test_mark_ready_takes_the_pull_request_out_of_draft():
    c = MockContext(run={f"gh pr ready {PR_URL}": Result(exited=0)})
    pullrequest.mark_ready(c, PR_URL)
    c.run.assert_called_once()
