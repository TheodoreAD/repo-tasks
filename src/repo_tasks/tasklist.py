"""`inv help`: the task list a person can read. The daily commands first, each with one complete
sentence; then the rest grouped by area, with a count; `--all` for every task, `--topic` for one area
or one task, `--json` for a script. Also what a bare `inv` runs, so the first screen in a repo is this
and not invoke's own list of every task of every collection with each summary cut at a fixed width.

Every line comes from the docstrings and the namespace that was loaded, never from a second list: a
task is described by the first sentence of its own docstring, an area by the first sentence of its
module's. Measured 2026-12-21 across six consumers, `inv -l` was 230 to 435 lines with summaries cut
mid-sentence and nothing marking the five commands that matter; see
`contributing/task-list.md` for what this replaces, what it cannot, and what was rejected.

The namespace it describes is the one the running `inv` loaded, so a consumer that hand-builds its own
root `Collection` gets its own tasks described, not this package's. That is found by walking up to the
`Executor` that is running the task (`_invoked_collection`), because invoke hands a task a `Context`
and no collection."""

import difflib
import inspect
import json
import os
import re
import shutil
import sys
import textwrap
from dataclasses import dataclass

from invoke import Collection, Context, Exit, task
from invoke.executor import Executor
from invoke.parser import ParserContext

from .requirements import effective

# What a task or an area with no docstring says in the list, so the gap is visible in the one place
# everybody reads and not only to whoever opens the file (tox's `[no description]`, which this follows).
PLACEHOLDER = "[no description]"

# The commands a developer runs every day, in the order they are run: the narrowed gate while
# working, the full gate before a commit, the CI-style gate that writes nothing, the unit tier alone,
# and the check to run first when one of them misbehaves. Names, not tasks: a consumer that never
# wired a module (no `test`, no `quality`) is listed without the missing ones, and
# `tests/unit/test_tasklist.py` pins that every name resolves in this package's own namespace, so a
# rename here fails the gate and not the next person to read the list.
DAILY: tuple[str, ...] = (
    "quality.related",
    "quality.precommit",
    "quality.check",
    "test.unit",
    "doctor",
)

# The columns of terminal the list uses at most, and at least. Past the first, a wide terminal gives a
# line nobody reads across; below the second, a narrow one gives one word per line.
_MAX_WIDTH = 100
_MIN_WIDTH = 50
_FALLBACK_WIDTH = 80
_INDENT = 2
_GAP = 2

# A dot that ends one of these does not end a sentence.
_ABBREVIATIONS = ("e.g", "i.e", "vs", "etc", "cf", "approx")


@dataclass(frozen=True)
class Entry:
    """One task, as the list shows it."""

    name: str  # dotted, as it is typed after `inv`
    area: str  # everything before the last dot; empty for a top-level task
    summary: str


@dataclass(frozen=True)
class Area:
    """One namespace and what it holds."""

    name: str
    summary: str
    entries: tuple[Entry, ...]


def doc_paragraphs(doc: str | None) -> list[str]:
    """A docstring's paragraphs, each on one line. The first is what `inv help --topic <task>` shows
    and the rest is `inv --help <task>`'s: `contributing/task-module-conventions.md`, "A docstring is
    read in three places"."""
    if not doc or not doc.strip():
        return []
    return [" ".join(p.split()) for p in re.split(r"\n\s*\n", doc.strip())]


def first_sentence(doc: str | None) -> str:
    """The first complete sentence of a docstring, on one line; `PLACEHOLDER` when there is none.

    Only the first paragraph is read, and a full stop inside a backtick span, after `e.g.` or before
    a lowercase word does not end the sentence. A paragraph with no full stop at all is returned
    whole: cutting it would be the fault this exists to remove."""
    if doc is None:
        return PLACEHOLDER
    paragraph = re.split(r"\n\s*\n", doc.strip(), maxsplit=1)[0]
    flat = " ".join(paragraph.split())
    if not flat:
        return PLACEHOLDER
    in_code = False
    for index, char in enumerate(flat):
        if char == "`":
            in_code = not in_code
            continue
        if in_code or char not in ".!?":
            continue
        rest = flat[index + 1 :]
        if not rest:
            return flat
        if not rest[0].isspace() or rest.lstrip()[:1].islower():
            continue
        if flat[:index].lower().endswith(_ABBREVIATIONS):
            continue
        return flat[: index + 1]
    return flat


def _doc_of(obj: object) -> str | None:
    """A task's docstring, cleaned of indentation. A collection answers for its module's, set on the
    instance by `Collection.from_module`; one built by hand carries only the class's, which says
    nothing about this namespace and is dropped."""
    if isinstance(obj, Collection):
        return inspect.cleandoc(obj.__dict__["__doc__"]) if obj.__dict__.get("__doc__") else None
    return inspect.getdoc(obj)


def _area_of(name: str) -> str:
    return name.rpartition(".")[0]


def collect(root: Collection) -> tuple[list[Entry], list[Area]]:
    """Every task in `root` and every area, whatever the depth, sorted by name. Top-level tasks are
    in the first list and in no area."""
    entries = [Entry(name, _area_of(name), first_sentence(_doc_of(root[name]))) for name in sorted(root.task_names)]
    areas: list[Area] = []
    for area in sorted({e.area for e in entries if e.area}):
        try:
            summary = first_sentence(_doc_of(root.subcollection_from_path(area)))
        except KeyError:
            summary = PLACEHOLDER
        areas.append(Area(area, summary, tuple(e for e in entries if e.area == area)))
    return entries, areas


def terminal_width() -> int:
    """Columns to use: the terminal's, `COLUMNS` when it is not one, 80 when neither says; held
    between `_MIN_WIDTH` and `_MAX_WIDTH`."""
    columns = shutil.get_terminal_size((_FALLBACK_WIDTH, 24)).columns
    return max(_MIN_WIDTH, min(columns, _MAX_WIDTH))


def wants_style(stream: object = None) -> bool:
    """Whether a heading may be bold: a terminal that is not `dumb`, and no `NO_COLOR` (any non-empty
    value, https://no-color.org). A pipe, a file and a CI log get plain text."""
    out = sys.stdout if stream is None else stream
    isatty = getattr(out, "isatty", None)
    if not callable(isatty) or not isatty():
        return False
    return not os.environ.get("NO_COLOR") and os.environ.get("TERM") != "dumb"


def _heading(text: str, style: bool) -> str:
    return f"\033[1m{text}\033[0m" if style else text


def _columns(pairs: list[tuple[str, str]], width: int) -> list[str]:
    """`name  text` rows with the text wrapped under itself, never cut. A name wider than half the
    line takes a line of its own and the text starts beneath it."""
    name_width = min(max(len(name) for name, _ in pairs), (width - _INDENT - _GAP) // 2)
    text_width = max(20, width - _INDENT - name_width - _GAP)
    pad = " " * (_INDENT + name_width + _GAP)
    lines: list[str] = []
    for name, text in pairs:
        wrapped = textwrap.wrap(text, text_width, break_long_words=False, break_on_hyphens=False) or [""]
        if len(name) > name_width:
            lines.append(" " * _INDENT + name)
            lines.extend(pad + piece for piece in wrapped)
            continue
        lines.append(" " * _INDENT + name.ljust(name_width) + " " * _GAP + wrapped[0])
        lines.extend(pad + piece for piece in wrapped[1:])
    # An option with no help text would leave its padding behind as trailing spaces.
    return [line.rstrip() for line in lines]


def _wrapped(text: str, width: int, indent: int = _INDENT) -> list[str]:
    return [
        " " * indent + piece
        for piece in textwrap.wrap(text, width - indent, break_long_words=False, break_on_hyphens=False)
    ]


def _daily(entries: list[Entry]) -> list[Entry]:
    by_name = {e.name: e for e in entries}
    return [by_name[name] for name in DAILY if name in by_name]


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def render_overview(root: Collection, width: int, *, everything: bool = False, style: bool = False) -> list[str]:
    """The first screen: daily commands, then the areas with a count (or every task with `everything`)."""
    entries, areas = collect(root)
    daily = _daily(entries)
    lines: list[str] = []
    if daily:
        lines += [_heading("Daily commands", style), ""]
        lines += _columns([(f"inv {e.name}", e.summary) for e in daily], width)
        lines.append("")
    named = {e.name for e in daily}
    top = [e for e in entries if not e.area and e.name not in named]
    if top:
        lines += [_heading("Also at the top level", style), ""]
        lines += _columns([(f"inv {e.name}", e.summary) for e in top], width)
        lines.append("")
    if areas and everything:
        for area in areas:
            lines += _area_block(area, width, style)
    elif areas:
        lines += [_heading("Areas", style), ""]
        lines += _columns(
            [(f"{a.name} ({len(a.entries)})", a.summary) for a in areas],
            width,
        )
        lines.append("")
    if not everything:
        lines += _footer(width)
    return lines


def _area_block(area: Area, width: int, style: bool) -> list[str]:
    lines = [_heading(f"{area.name} - {_plural(len(area.entries), 'task')}", style)]
    lines += _wrapped(area.summary, width)
    lines.append("")
    lines += _columns([(e.name.removeprefix(f"{area.name}."), e.summary) for e in area.entries], width)
    lines.append("")
    return lines


def render_area(area: Area, width: int, style: bool = False) -> list[str]:
    """One area: its description, then each of its tasks with the full name to type."""
    lines = [_heading(f"{area.name} - {_plural(len(area.entries), 'task')}", style)]
    lines += _wrapped(area.summary, width)
    lines.append("")
    lines += _columns([(f"inv {e.name}", e.summary) for e in area.entries], width)
    lines.append("")
    lines += _wrapped("inv help --topic <task> describes one of them, with its options", width, 0)
    return lines


def _footer(width: int) -> list[str]:
    return [
        *_columns(
            [
                ("inv help --all", "every task, grouped by area"),
                ("inv help -t <name>", "one area (quality) or one task (quality.check), with its options"),
                ("inv -l", "invoke's own flat list"),
            ],
            width,
        ),
    ]


def render_task(root: Collection, name: str, width: int, style: bool = False) -> list[str]:
    """One task: what it is for, its options, what it needs beyond a checkout. The part of the
    docstring that is the first paragraph; the rest is `inv --help <name>`'s."""
    found = root[name]
    doc = _doc_of(found) or ""
    paragraphs = doc_paragraphs(doc)
    lines = [_heading(f"inv {name}", style), ""]
    if paragraphs:
        lines += _wrapped(paragraphs[0], width)
    else:
        lines.append(" " * _INDENT + PLACEHOLDER)
    options = _options(root, name)
    lines += ["", _heading("Options", style)]
    lines += _columns(options, width) if options else [" " * _INDENT + "none"]
    needs = sorted(effective(found))
    if needs:
        lines += ["", _heading("Needs", style), " " * _INDENT + ", ".join(needs)]
    more = len(paragraphs) - 1
    if more > 0:
        lines += ["", f"The docstring goes on for {_plural(more, 'more paragraph')}: inv --help {name}"]
    return lines


def _options(root: Collection, name: str) -> list[tuple[str, str]]:
    contexts: list[ParserContext] = root.to_contexts()
    for context in contexts:
        if context.name == name:
            return [(spec, text or "") for spec, text in context.help_tuples()]
    return []


def _names(root: Collection) -> dict[str, str]:
    """Every name `inv` accepts for a task or an area, mapped to the one that is printed: the primary
    name, an alias, and each area a task sits in."""
    names: dict[str, str] = {}
    for primary, aliases in root.task_names.items():
        names[primary] = primary
        names.update(dict.fromkeys(aliases, primary))
        area = _area_of(primary)
        while area:
            names.setdefault(area, area)
            area = _area_of(area)
    return names


def _json(root: Collection, topic: str | None) -> str:
    entries, areas = collect(root)
    daily = {e.name for e in _daily(entries)}
    shown = [e for e in entries if topic is None or e.area == topic or e.name == topic]
    document: dict[str, object] = {
        "daily": [e.name for e in _daily(entries)],
        "areas": [{"name": a.name, "summary": a.summary, "tasks": len(a.entries)} for a in areas],
        "tasks": [{"name": e.name, "area": e.area, "summary": e.summary, "daily": e.name in daily} for e in shown],
    }
    if topic is not None and any(e.name == topic for e in entries):
        document["options"] = [{"flags": spec, "help": text} for spec, text in _options(root, topic)]
        document["description"] = _doc_of(root[topic]) or ""
    return json.dumps(document, indent=2)


def describe(
    root: Collection,
    topic: str | None = None,
    *,
    everything: bool = False,
    as_json: bool = False,
    width: int = _FALLBACK_WIDTH,
    style: bool = False,
) -> str:
    """The text `inv help` prints for `root`; raises `Exit` naming the closest names when `topic` is
    neither a task nor an area."""
    resolved: str | None = None
    if topic:
        names = _names(root)
        wanted = topic.strip().strip(".").replace("_", "-")
        resolved = names.get(wanted)
        if resolved is None:
            close = difflib.get_close_matches(wanted, sorted(names), n=3)
            hint = f" Closest: {', '.join(close)}." if close else ""
            raise Exit(f"[help] no task or area named {topic!r}.{hint} `inv help --all` lists every task.", code=1)
    if as_json:
        return _json(root, resolved)
    if resolved is None:
        return "\n".join(render_overview(root, width, everything=everything, style=style)).rstrip() + "\n"
    entries, areas = collect(root)
    if any(e.name == resolved for e in entries):
        return "\n".join(render_task(root, resolved, width, style)) + "\n"
    area = next(a for a in areas if a.name == resolved)
    return "\n".join(render_area(area, width, style)).rstrip() + "\n"


def _invoked_collection() -> Collection | None:
    """The root collection the running `inv` loaded: the `Executor` that is calling this task, found
    by walking the stack, since invoke gives a task a `Context` and nothing that leads back.

    A consumer's own namespace is reached this way with no line of wiring beyond listing the task.
    The alternative, a registration call as `docs.register_root` is, was rejected because a consumer
    that forgets it gets this package's tasks described as if they were its own, silently.
    `tests/unit/test_tasklist.py` runs a real `invoke.Program` over a hand-built namespace, so an
    invoke release that changes who calls a task fails there."""
    frame = inspect.currentframe()
    while frame is not None:
        owner = frame.f_locals.get("self")
        if isinstance(owner, Executor):
            return owner.collection
        frame = frame.f_back
    return None


# `default=True` is invoke's own mechanism for a root default task, and it is what a bare `inv` runs:
# `Executor.normalize` substitutes `collection.default` when no task was named, and `Program` skips
# its own "print global help" fallback when `collection.default` is set. It works on any root
# Collection, including a hand-built one, because `Collection.add_task` reads `task.is_default`.
@task(
    name="help",
    default=True,
    help={
        "all_": "List every task, grouped by area, instead of the areas alone",
        "json_": "Print the same as JSON, for a script",
        "topic": "One area (quality) or one task (quality.check): what it holds, or what it does and takes",
    },
)
def show(c: Context, all_: bool = False, json_: bool = False, topic: str | None = None):
    """List the commands worth knowing first, then every area, each in a sentence that is not cut off.

    The only list here that puts the daily commands at the top: invoke's own `inv -l` is one flat
    list of every task with each summary cut at a fixed width. A task's description is the first
    sentence of its docstring, so a task with none says so here. `inv help --topic <task>` is the
    short form of `inv --help <task>`, without the whole docstring.
    """
    root = _invoked_collection()
    if root is None:
        raise Exit("[help] this ran outside `inv`, so there is no task list to describe — run `inv help`", code=1)
    print(
        describe(
            root,
            topic,
            everything=all_,
            as_json=json_,
            width=terminal_width(),
            style=wants_style(),
        ),
        end="",
    )
