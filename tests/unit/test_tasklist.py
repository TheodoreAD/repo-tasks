"""Tests for `repo_tasks.tasklist`, the grouped `inv help` and what a bare `inv` prints: what a
summary is, what is never cut, what the daily commands are, and that a consumer's own hand-built
namespace is the one described.

Namespaces here are synthetic, with tasks that lack a docstring and tasks whose first sentence is
long, because the shipped ones were fixed and a list that only ever sees tidy input cannot fail."""

import inspect
import io
import json
import re
from pathlib import Path

import pytest
from invoke import Collection, Context, Exit, Program, task

import repo_tasks
from repo_tasks import tasklist
from repo_tasks.requirements import NETWORK, requires

# Longer than any sentence in the shipped docstrings after the 2026-12-21 audit (the longest is 177).
# A ceiling and not a target: the list wraps what it is given, so this guards the reading cost.
_LONGEST_SENTENCE = 180
# The longest first paragraph left after the same audit is 363 characters; a paragraph is the unit
# `inv help --topic <task>` shows, which is five or six lines at 80 columns.
_LONGEST_PARAGRAPH = 400

_LONG = (
    "Rebuild the thing against the interpreter this project declares in its configuration file, "
    "which is the fix the checker names and the one a stale environment needs."
)


@task
def quick(c: Context):
    """Do the quick thing. It has a second sentence that the list never shows."""


@task
def undocumented(c: Context):
    pass


def _wordy_body(c: Context):
    pass


# Set rather than written, since an f-string is an expression and not a docstring.
_wordy_body.__doc__ = f"{_LONG} The second sentence is not in the list."
wordy = task(_wordy_body)


@task(help={"loud": "Say more", "name": "Who to greet"})
def greet(c: Context, loud: bool = False, name: str = "world"):
    """Greet someone.

    A second paragraph, with the rest.

    A third, with the reasons."""


@requires(NETWORK)
@task
def fetch(c: Context):
    """Fetch the thing."""


def _consumer() -> Collection:
    """What a consumer's `tasks.py` builds by hand: its own tasks, one area from a module with a
    docstring and one built bare, and the listing task beside them."""
    root = Collection(quick, tasklist.show)
    documented = Collection("build")
    documented.__doc__ = "Build things.\n\nWith detail that is not shown."
    documented.add_task(undocumented, name="everything")
    documented.add_task(wordy, name="wordy")
    root.add_collection(documented)
    bare = Collection("misc")
    bare.add_task(greet)
    bare.add_task(fetch)
    root.add_collection(bare)
    return root


@pytest.mark.parametrize(
    ("doc", "expected"),
    [
        ("Do it. And then more.", "Do it."),
        ("Do it\n    across two lines. Then more.", "Do it across two lines."),
        ("One sentence only.\n\nSecond paragraph. Ignored.", "One sentence only."),
        ("Is it ready? Yes.", "Is it ready?"),
        ("Run `inv quality.check` first. Then the rest.", "Run `inv quality.check` first."),
        ("Pass --flag (e.g. --all) to widen it. More.", "Pass --flag (e.g. --all) to widen it."),
        ("Use a cache, i.e. `uv`. The rest.", "Use a cache, i.e. `uv`."),
        ("See version 1.2 for the old way. More.", "See version 1.2 for the old way."),
        ("Ends with no full stop", "Ends with no full stop"),
        ("Opens a paragraph with no stop\nthat runs on", "Opens a paragraph with no stop that runs on"),
        ("A `code. span` holds a dot. Next.", "A `code. span` holds a dot."),
        ("Lowercase follows. so this goes on. Done.", "Lowercase follows. so this goes on."),
    ],
)
def test_the_summary_is_the_first_complete_sentence(doc, expected):
    assert tasklist.first_sentence(doc) == expected


@pytest.mark.parametrize("doc", [None, "", "   \n  ", "\n\n"])
def test_a_missing_docstring_is_a_visible_placeholder_and_not_a_blank(doc):
    assert tasklist.first_sentence(doc) == tasklist.PLACEHOLDER


def test_a_task_without_a_docstring_shows_the_placeholder_in_the_list():
    text = tasklist.describe(_consumer(), everything=True, width=100)

    assert re.search(rf"everything\s+{re.escape(tasklist.PLACEHOLDER)}", text)


def test_a_long_first_sentence_is_wrapped_and_never_cut():
    text = tasklist.describe(_consumer(), everything=True, width=60)

    # Every word survives, in order, across however many lines it took.
    flattened = " ".join(text.split())
    assert _LONG in flattened
    assert "The second sentence is not in the list" not in flattened


def test_no_line_is_wider_than_the_width_it_was_asked_for():
    for width in (50, 72, 100):
        text = tasklist.describe(_consumer(), everything=True, width=width)

        assert max(len(line) for line in text.splitlines()) <= width, width


def test_the_overview_counts_each_area_and_describes_it_by_its_first_sentence():
    text = tasklist.describe(_consumer(), width=100)

    assert re.search(r"build \(2\)\s+Build things\.", text)
    assert "With detail that is not shown" not in text
    # An area built bare carries the class's own docstring, which says nothing about this namespace.
    assert re.search(rf"misc \(2\)\s+{re.escape(tasklist.PLACEHOLDER)}", text)
    assert "A collection of executable tasks" not in text


def test_the_overview_does_not_list_every_task_but_all_does():
    short = tasklist.describe(_consumer(), width=100)
    everything = tasklist.describe(_consumer(), everything=True, width=100)

    assert "wordy" not in short
    assert "wordy" in everything
    assert "inv help --all" in short
    assert "inv help --all" not in everything


def test_the_daily_commands_come_first_and_only_those_that_exist_are_named(monkeypatch):
    monkeypatch.setattr(tasklist, "DAILY", ("nothing.here", "quick", "misc.greet"))

    text = tasklist.describe(_consumer(), width=100)

    assert text.index("Daily commands") < text.index("Areas")
    daily = text[: text.index("Areas")]
    assert re.search(r"inv quick\s+Do the quick thing\.", daily)
    assert re.search(r"inv misc\.greet\s+Greet someone\.", daily)
    assert "nothing.here" not in text


def test_a_namespace_with_none_of_the_daily_commands_has_no_daily_section(monkeypatch):
    monkeypatch.setattr(tasklist, "DAILY", ("nothing.here",))

    assert "Daily commands" not in tasklist.describe(_consumer(), width=100)


def test_a_daily_command_is_not_repeated_among_the_top_level_commands(monkeypatch):
    monkeypatch.setattr(tasklist, "DAILY", ("quick",))

    text = tasklist.describe(_consumer(), width=100)

    assert len(re.findall(r"inv quick\b", text)) == 1


def test_every_daily_command_names_a_task_in_this_packages_own_namespace():
    names = set(repo_tasks.ns.task_names)

    assert set(tasklist.DAILY) <= names
    assert len(tasklist.DAILY) == 5


def test_every_shipped_task_has_a_docstring_and_a_first_sentence_short_enough_to_read():
    entries, areas = tasklist.collect(repo_tasks.ns)

    missing = [e.name for e in entries if e.summary == tasklist.PLACEHOLDER]
    long = {e.name: len(e.summary) for e in entries if len(e.summary) > _LONGEST_SENTENCE}
    long.update({a.name: len(a.summary) for a in areas if len(a.summary) > _LONGEST_SENTENCE})

    assert missing == []
    assert long == {}


def test_every_shipped_first_paragraph_is_short_enough_to_be_the_whole_of_a_tasks_help():
    """What `inv help --topic <task>` prints is the first paragraph, so a paragraph that is a page
    of history (`quality.check`'s was 5 lines, `gitflow.support-start`'s 593 characters) makes the
    short form the long one."""
    long = {
        name: len(paragraphs[0])
        for name in repo_tasks.ns.task_names
        if (paragraphs := tasklist.doc_paragraphs(inspect.getdoc(repo_tasks.ns[name])))
        and len(paragraphs[0]) > _LONGEST_PARAGRAPH
    }

    assert long == {}


def test_a_docstring_is_split_into_one_line_paragraphs():
    assert tasklist.doc_paragraphs("One\n    two.\n\n    Three.") == ["One two.", "Three."]
    assert tasklist.doc_paragraphs(None) == []
    assert tasklist.doc_paragraphs("  \n ") == []


def test_every_shipped_area_has_a_description():
    _, areas = tasklist.collect(repo_tasks.ns)

    assert [a.name for a in areas if a.summary == tasklist.PLACEHOLDER] == []


def test_a_task_is_described_with_its_options_and_what_it_needs():
    text = tasklist.describe(_consumer(), "misc.greet", width=100)

    assert text.startswith("inv misc.greet")
    assert "Greet someone." in text
    assert re.search(r"--loud\s+Say more", text)
    assert re.search(r"--name=STRING\s+Who to greet", text)
    # Only the first paragraph is shown, with a pointer to the rest.
    assert "A second paragraph" not in text
    assert "2 more paragraphs: inv --help misc.greet" in text
    assert "Needs" not in text


def test_an_option_with_no_help_text_leaves_no_trailing_spaces():
    @task
    def bare(c: Context, quiet: bool = False):
        """Do it."""

    root = Collection(bare)

    text = tasklist.describe(root, "bare", width=80)

    assert "--quiet" in text
    assert [line for line in text.splitlines() if line != line.rstrip()] == []


def test_a_task_that_needs_something_says_so_and_one_without_options_says_none():
    text = tasklist.describe(_consumer(), "misc.fetch", width=100)

    assert re.search(r"Options\s+none", text)
    assert re.search(r"Needs\s+network", text)
    assert "more paragraph" not in text


def test_a_task_without_a_docstring_is_described_by_the_placeholder():
    assert tasklist.PLACEHOLDER in tasklist.describe(_consumer(), "build.everything", width=100)


def test_an_area_lists_its_tasks_by_the_name_to_type():
    text = tasklist.describe(_consumer(), "build", width=100)

    assert text.startswith("build - 2 tasks")
    assert "Build things." in text
    assert re.search(r"inv build\.wordy", text)
    assert "inv quick" not in text


def test_a_topic_accepts_a_trailing_dot():
    assert tasklist.describe(_consumer(), "build.", width=100).startswith("build - 2 tasks")


def test_an_unknown_topic_stops_with_the_closest_names():
    with pytest.raises(Exit) as stopped:
        tasklist.describe(_consumer(), "misc.gret", width=100)

    assert stopped.value.code == 1
    assert "no task or area named 'misc.gret'" in (stopped.value.message or "")
    assert "misc.greet" in (stopped.value.message or "")


def test_json_carries_the_daily_commands_areas_and_every_task(monkeypatch):
    monkeypatch.setattr(tasklist, "DAILY", ("quick",))

    data = json.loads(tasklist.describe(_consumer(), as_json=True))

    assert data["daily"] == ["quick"]
    assert {a["name"]: a["tasks"] for a in data["areas"]} == {"build": 2, "misc": 2}
    by_name = {t["name"]: t for t in data["tasks"]}
    assert by_name["quick"] == {"name": "quick", "area": "", "summary": "Do the quick thing.", "daily": True}
    assert by_name["build.everything"]["summary"] == tasklist.PLACEHOLDER
    assert by_name["misc.greet"]["daily"] is False


def test_json_for_one_task_adds_its_options_and_full_description():
    data = json.loads(tasklist.describe(_consumer(), "misc.greet", as_json=True))

    assert [t["name"] for t in data["tasks"]] == ["misc.greet"]
    assert any("--loud" in o["flags"] for o in data["options"])
    assert "A third, with the reasons." in data["description"]


@pytest.mark.parametrize(("columns", "expected"), [("200", 100), ("30", 50), ("72", 72)])
def test_the_width_follows_the_terminal_within_limits(monkeypatch, columns, expected):
    monkeypatch.setenv("COLUMNS", columns)

    assert tasklist.terminal_width() == expected


def test_the_width_is_80_where_nothing_says(monkeypatch):
    monkeypatch.delenv("COLUMNS", raising=False)
    monkeypatch.setattr("shutil.get_terminal_size", lambda fallback: type("S", (), {"columns": fallback[0]})())

    assert tasklist.terminal_width() == 80


class _Terminal:
    """A stream that says it is a terminal; `wants_style` asks nothing else of it."""

    def isatty(self) -> bool:
        return True


def test_headings_are_bold_only_on_a_terminal_and_never_with_no_color(monkeypatch):
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("TERM", "xterm")

    assert tasklist.wants_style(_Terminal()) is True
    assert tasklist.wants_style(io.StringIO()) is False

    monkeypatch.setenv("NO_COLOR", "1")
    assert tasklist.wants_style(_Terminal()) is False

    monkeypatch.delenv("NO_COLOR")
    monkeypatch.setenv("TERM", "dumb")
    assert tasklist.wants_style(_Terminal()) is False


def test_plain_output_carries_no_escape_codes():
    assert "\033" not in tasklist.describe(_consumer(), everything=True, width=100, style=False)
    assert "\033[1m" in tasklist.describe(_consumer(), width=100, style=True)


def _run(namespace: Collection, *argv: str, capsys: pytest.CaptureFixture[str]) -> str:
    Program(namespace=namespace, binary="inv").run(["inv", *argv], exit=False)
    return capsys.readouterr().out


def test_help_describes_the_namespace_invoke_loaded_and_not_this_packages_own(tmp_cwd: Path, capsys):
    out = _run(_consumer(), "help", "--all", capsys=capsys)

    assert "inv quick" in out
    assert "build - 2 tasks" in out
    # The point of reading the running namespace: nothing of repo-tasks' own appears.
    assert "quality" not in out
    assert "precommit" not in out


def test_help_flags_reach_the_task_through_invoke(tmp_cwd: Path, capsys):
    out = _run(_consumer(), "help", "--json", capsys=capsys)

    assert {t["name"] for t in json.loads(out)["tasks"]} >= {"quick", "build.wordy", "misc.greet"}


def test_help_with_a_topic_through_invoke_describes_that_task(tmp_cwd: Path, capsys):
    out = _run(_consumer(), "help", "--topic", "misc.greet", capsys=capsys)

    assert out.startswith("inv misc.greet")


def test_outside_inv_the_listing_stops_and_says_what_to_run(c):
    with pytest.raises(Exit) as stopped:
        tasklist.show.body(c)

    assert "run `inv help`" in (stopped.value.message or "")


def test_a_bare_inv_prints_the_short_list_where_the_namespace_lists_help(tmp_cwd: Path, capsys):
    out = _run(_consumer(), capsys=capsys)

    assert "Areas" in out
    assert "inv help --all" in out
    # invoke's own fallback for a namespace with no default task, which this replaces.
    assert "Usage:" not in out
    assert "Core options" not in out
    # The short form: areas with a count, not every task.
    assert "wordy" not in out


def test_a_bare_inv_prints_what_the_same_namespace_prints_for_help(tmp_cwd: Path, capsys):
    assert _run(_consumer(), capsys=capsys) == _run(_consumer(), "help", capsys=capsys)


def test_a_namespace_without_help_keeps_invokes_own_bare_screen(tmp_cwd: Path, capsys):
    out = _run(Collection(quick), capsys=capsys)

    assert "Core options" in out
    assert "Areas" not in out


def test_this_packages_root_defaults_to_help_and_the_list_says_so(tmp_cwd: Path, capsys):
    assert repo_tasks.ns.default == "help"

    out = _run(repo_tasks.ns, "--list", capsys=capsys)

    assert "Default task: help" in out


def test_a_consumer_with_a_default_task_of_its_own_is_refused_when_it_adds_help():
    @task(default=True)
    def mine(c: Context):
        """Its own default."""

    with pytest.raises(ValueError, match="cannot be the default because 'mine' already is"):
        Collection(mine, tasklist.show)
