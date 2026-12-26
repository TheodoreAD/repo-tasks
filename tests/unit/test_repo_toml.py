"""The `[test]` table as the pytest package reads it (`repo_tasks_pytest.repo_toml`)."""

import pytest

from repo_tasks_pytest.repo_toml import read_test_table


def test_the_table_is_read(tmp_path):
    (tmp_path / "repo-tasks.toml").write_text("[test]\nfull-speed = false\n", encoding="utf-8")

    assert read_test_table(tmp_path) == {"full-speed": False}


@pytest.mark.parametrize(
    "content",
    [None, "[test", 'test = "x"\n', ""],
    ids=["missing-file", "broken-file", "not-a-table", "no-table"],
)
def test_a_file_with_no_table_to_read_gives_an_empty_one(tmp_path, content):
    if content is not None:
        (tmp_path / "repo-tasks.toml").write_text(content, encoding="utf-8")

    assert read_test_table(tmp_path) == {}
