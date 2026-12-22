"""What a person sees when a task refuses: the message, exit code 1, no traceback."""

import pytest
from invoke import Collection, Program, task

from repo_tasks.refusal import Refusal


def test_a_refusal_reaches_the_person_as_its_message_and_exit_code_1(tmp_cwd, capsys):
    @task
    def finish(c):
        raise Refusal("not on a release/* branch — check it out first")

    with pytest.raises(SystemExit) as stopped:
        Program(namespace=Collection(finish), name="inv", binary="inv").run(["inv", "finish"])
    assert stopped.value.code == 1
    captured = capsys.readouterr()
    assert captured.err == "not on a release/* branch — check it out first\n"
    assert captured.out == ""


def test_a_refusal_is_still_a_value_error_with_its_message():
    with pytest.raises(ValueError, match=r"^why$"):
        raise Refusal("why")
