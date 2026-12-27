"""Docs-site build tasks, wrapping zensical (`zensical.toml` or `mkdocs.yml`, see zensical.org). Assumes
the consumer's `docs` uv dependency group is installed (`uv sync --group docs`) — `zensical`
itself isn't a dependency of this package.

`link_check` needs no zensical and no dependency at all. `build` is in the gate too, but on the
weaker terms its own docstring sets out: it no-ops without either config file, so a consumer with no
docs site pays nothing and needs no group."""

import os
import re
import shutil
import unicodedata
from collections.abc import Callable, Mapping
from difflib import get_close_matches
from pathlib import Path
from typing import ClassVar, cast

from invoke import Collection, Context, Exit, Task, task

from .projects import docs_generators, docs_pages, tracked_files
from .requirements import effective

_SITE_DIR = Path("site")

# What "this repo has a docs site" means. zensical reads either, so the presence of one is the same
# question the build itself would ask, one step earlier and without needing zensical installed.
_SITE_CONFIGS = (Path("zensical.toml"), Path("mkdocs.yml"))

# Where the pages of a `[docs.pages]` table are put together: that repo's `docs_dir`. Emptied on
# every build, so it is a folder of its own under `build/`, which no repo keeps by hand.
_PAGES_DIR = Path("build/docs")

# `[text](target)`, with markdown's optional `"title"` after the target. Deliberately narrow: no
# reference-style definitions, no HTML anchors, no bare autolinks — every one of those is a way to
# write a link this does not check, which is a smaller failure than flagging text that is not one.
_LINK_RE = re.compile(r"\[[^\]]*\]\(\s*([^)\s]+)(?:\s+\"[^\"]*\")?\s*\)")

_FENCE_RE = re.compile(r"^\s*(?:```|~~~)")

# An inline code span: a run of backticks, content holding no run that long, the same run again.
# `def evolve[T: BaseModel](...)` is a valid inline link to `...` as far as `_LINK_RE` is concerned,
# and PEP 695 generics make that shape ordinary prose rather than an exotic one. Same reasoning as
# the fence skip: a code sample that happens to read as markdown is documentation, not a link.
_CODE_SPAN_RE = re.compile(r"(`+)(?:(?!\1).)*\1")

# Anything with a URI scheme (RFC 3986) is somebody else's uptime, not this repo's correctness: a web
# address, `mailto:`, and also a mark some tool reads, such as `pic:<hash>.png`. At least two
# characters, so that a Windows drive letter is still a path, and not a file name with a line number
# (`notes.md:12`), though a scheme may hold dots.
_SCHEME_RE = re.compile(r"^(?![^/:]*\.[A-Za-z0-9]+:\d)[A-Za-z][A-Za-z0-9+.-]+:")

_HEADING_RE = re.compile(r"^#{1,6}\s+(.+?)\s*$")

# python-markdown's attr_list: `## Heading {#custom-id}`.
_ATTR_LIST_ID_RE = re.compile(r"\s*\{#([^}\s]+)\}\s*$")

_HTML_ANCHOR_RE = re.compile(r"<a\s[^>]*?(?:id|name)\s*=\s*[\"']([^\"']+)[\"']")

# `[text](target)` reduced to its text, for a heading that links somewhere.
_LINK_TEXT_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")

_EMPHASIS_RE = re.compile(r"\*+")


def _relative_links(text: str) -> list[tuple[int, str]]:
    """Every relative link target in a markdown document, as (line number, target).

    Fenced blocks and inline code spans are both skipped: a code sample showing markdown syntax is
    documentation, not a link this repo has to keep working. [PITFALL: the span half was missing at
    first, and `def f[T](x)` in prose about PEP 695 generics is a valid `[text](target)` — the gate
    went red on correct input, and the only way to green was rewording prose around the bug.
    Measured across every markdown file in the repo family: stripping spans loses no real link.]

    **Indented code blocks are not skipped, deliberately — fence the sample instead.** Four leading
    spaces also indent a list item's continuation lines, which carry real links throughout these
    docs, so a naive indent rule would stop checking exactly the links most likely to break. Telling
    them apart is CommonMark's list-aware block pass, and a parser such as `markdown-it-py` would
    cost this task its zero dependencies, which is what keeps it in the gate. Settled as won't-fix
    2026-09-26, with zero real hits in the family."""
    found: list[tuple[int, str]] = []
    in_fence = False
    for number, line in enumerate(text.splitlines(), start=1):
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        # Blanked rather than removed, so a reported line still lines up with the source.
        prose = _CODE_SPAN_RE.sub(lambda span: " " * len(span.group(0)), line)
        for match in _LINK_RE.finditer(prose):
            target = match.group(1)
            # A bare `#heading` is kept: it is a link into this same document, and the anchor half
            # of the check is exactly what it needs. It used to be dropped here, back when the
            # fragment was never looked at.
            if not _SCHEME_RE.match(target):
                found.append((number, target))
    return found


def _heading_text(raw: str) -> str:
    """A heading's plain text, as a slugger would see it.

    [PITFALL: `_` is left alone on purpose. Treating it as emphasis turns
    `## Whole-file configs — config_files` into `configfiles`, an anchor no renderer emits — these
    docs use underscores as identifiers, not as markup. That was one of the two false positives the
    first run of this check produced, both of them the checker's bug rather than the repo's.]"""
    text = _LINK_TEXT_RE.sub(r"\1", raw)
    text = text.replace("`", "")
    return _EMPHASIS_RE.sub("", text).strip()


def _toc_slug(text: str) -> str:
    """python-markdown's `markdown.extensions.toc` slugify — what the published site serves."""
    value = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    value = re.sub(r"[^\w\s-]", "", value).strip().lower()
    return re.sub(r"[-\s]+", "-", value)


def _gh_slug(text: str) -> str:
    """github.com's slugger — what a reader of `plans/`, `contributing/` or a README follows.

    [PITFALL: GitHub does **not** collapse runs of spaces. `## Bash & the CLI allowlist (intro)`
    loses the ampersand and keeps both surrounding spaces, so the anchor carries a double hyphen:
    `bash--the-cli-allowlist-intro`. A `\\s+ -> -` shared with the toc slugger reports that correct
    link as broken, which was the second of the two first-run false positives.]"""
    value = re.sub(r"[^\w\s-]", "", text.strip().lower())
    return value.replace(" ", "-")


def _anchors(text: str) -> frozenset[str]:
    """Every fragment a link into this document could legitimately name.

    Deliberately a union across both renderers rather than one answer. The same markdown is read
    two ways in this family — a docs site renders it through python-markdown's toc extension, and
    `plans/`, `contributing/`, `AGENTS.md` and every README are read on github.com — and the two
    sluggers agree on the common case while differing on punctuation and space runs. Requiring
    either alone would report correct links in the other renderer as broken.

    Fenced blocks are skipped for the same reason `_relative_links` skips them: a `##` inside a code
    sample is not a heading. Duplicate headings are suffixed the way each renderer does it, which is
    also not the same — python-markdown appends `_1`, github.com appends `-1`."""
    found: set[str] = set()
    # One counter per slugger, never one shared. Both sluggers usually agree on a heading, so a
    # shared dict counts every heading twice and numbers the second `## Notes` as `notes_2`/
    # `notes-3` — anchors no renderer emits, on the very shape duplicate suffixing exists for.
    counts: tuple[dict[str, int], dict[str, int]] = ({}, {})
    in_fence = False
    for line in text.splitlines():
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        found.update(_HTML_ANCHOR_RE.findall(line))
        heading = _HEADING_RE.match(line)
        if heading is None:
            continue
        raw = heading.group(1)
        if (explicit := _ATTR_LIST_ID_RE.search(raw)) is not None:
            found.add(explicit.group(1))
            raw = _ATTR_LIST_ID_RE.sub("", raw)
        plain = _heading_text(raw)
        for slug, separator, seen_here in ((_toc_slug(plain), "_", counts[0]), (_gh_slug(plain), "-", counts[1])):
            if not slug:
                continue
            seen = seen_here.get(slug, 0)
            seen_here[slug] = seen + 1
            found.add(slug if seen == 0 else f"{slug}{separator}{seen}")
    return frozenset(found)


def _bad_link(source: Path, target: str, anchors_of: Callable[[Path], frozenset[str]] | None = None) -> str | None:
    """Why a link is wrong, or None when it is fine.

    Two halves. The path half asks whether the file exists and stays inside the repository. The
    fragment half — only when `anchors_of` is supplied — asks whether the heading it names still
    exists, which is the half a rename actually breaks. `file.md#heading` used to verify the file
    and never the heading, and a renamed heading passed the gate twice while breaking a published
    site both times.

    Both a cross-file `file.md#heading` and a whole-document `#heading` are checked; 59 of the 79
    fragment links measured across this family were same-file, so dropping those would miss most of
    the surface."""
    path_part, _, fragment = target.partition("#")
    if not path_part and not fragment:
        return None
    if path_part:
        # A leading slash means repo root, the way a docs site would serve it; everything else
        # resolves against the directory of the file doing the linking.
        root = Path.cwd().resolve()
        resolved = root / path_part.lstrip("/") if path_part.startswith("/") else (source.parent / path_part).resolve()
        if not resolved.is_relative_to(root):
            # A `../../other-repo/file.md` resolves on a machine that happens to have both repos
            # checked out as siblings and nowhere else — it is dead on GitHub and unresolvable in
            # CI, so it is wrong even while it "works" locally. Reported as its own kind of wrong
            # rather than as missing, because the fix is different: link the URL, not the path.
            return f"{path_part} (escapes the repository — link the URL instead)"
        if not resolved.exists():
            return path_part
    else:
        resolved = source.resolve()
    if not fragment or anchors_of is None or resolved.suffix != ".md":
        return None
    anchors = anchors_of(resolved)
    if fragment in anchors:
        return None
    # The nearest surviving anchor, because a renamed heading is usually a near miss and the whole
    # failure mode is that nobody re-greps inbound references. Naming it turns the report into the
    # fix. Without a close match the message still names the file, so a slugger bug stays
    # diagnosable from the failure rather than from reading the source.
    near = get_close_matches(fragment, sorted(anchors), n=1)
    hint = f" — closest is #{near[0]}" if near else ""
    return f"{target} (no such anchor in {resolved.name}{hint})"


@task
def link_check(c: Context):
    """Check that every relative link in the repo's markdown resolves to a file in this repo.

    Relative links only — external URLs are somebody else's uptime, and checking them would make
    this a network call, which is what keeps it out of the gate. No-ops cleanly on a repo with no
    markdown at all.

    Two ways a link fails: it names a file that does not exist, or it climbs out of the repository
    (`../../other-repo/file.md`). The second only resolves for someone with both repos checked out
    as siblings — it is dead on GitHub and unresolvable in CI — so it counts as broken even though
    a local run can open it. [PITFALL: it did not, at first, and that is exactly the
    green-locally-red-in-CI divergence the gate exists to prevent. One such link kept CI red for a
    day while `inv quality.check` passed on the machine that wrote it.]

    The failure it exists for is the plan-retirement procedure's: retiring a plan deletes a file
    that other documents link to, and the procedure's "grep for inbound references" step was
    honour-system until now. Both of this convention's own plans shipped a dangling link on their
    first commit.

    Anchors are checked too, against the union of what python-markdown and github.com would emit —
    the same procedure's "grep for section-shaped citations" step, and the class a rename breaks.
    A renamed heading passed this gate twice while breaking a published site both times."""
    broken: list[str] = []
    # Per run, not per link: a heavily cross-referenced document is read once however many links
    # point into it, and the tree cannot change underneath a single gate step.
    anchor_cache: dict[Path, frozenset[str]] = {}

    def anchors_of(path: Path) -> frozenset[str]:
        if path not in anchor_cache:
            anchor_cache[path] = _anchors(path.read_text(encoding="utf-8"))
        return anchor_cache[path]

    for name in tracked_files(c, "*.md"):
        source = Path(name)
        text = source.read_text(encoding="utf-8")
        broken.extend(
            f"{name}:{number}: {problem}"
            for number, target in _relative_links(text)
            if (problem := _bad_link(source, target, anchors_of)) is not None
        )
    if not broken:
        return
    for entry in broken:
        print(f"[docs.link-check] {entry}")
    raise Exit(f"[docs.link-check] {len(broken)} broken relative link(s)", code=1)


# --- Generated blocks ------------------------------------------------------------------------
#
# A block is rendered from this package's own code into a marked region of a documentation file.
# The markers are the opt-in: a file without them is skipped in silence, which is what makes the
# generator safe in the shared `fix` chain — a consumer with nothing to generate pays a no-op
# rather than being exempted. See contributing/task-module-conventions.md, "A composite declares
# nothing", for the rule the first block exists to make readable.

_DASH_RUN_RE = re.compile(r"-{3,}")

_BLOCK_BEGIN = "<!-- BEGIN GENERATED: {name} — run `inv docs.generate` -->"
_BLOCK_END = "<!-- END GENERATED: {name} -->"


class _Root:
    """Where the assembled root collection is left for the renderer to find.

    A module that is *part* of the collection cannot import it: `__init__` imports this module in
    order to build `ns`, so `from . import ns` at module scope is a cycle and inside a function is a
    lint error (PLC0415). Registration inverts it — `__init__` hands the finished object over on the
    line after it exists, which is also the only line that knows every module went in."""

    collection: ClassVar[Collection | None] = None


def register_root(collection: Collection) -> None:
    """Called once by `__init__`, with the root collection every generated block reads from."""
    _Root.collection = collection


def _lookup(root: Collection, name: str) -> Task[Callable[..., object]]:
    """`Collection.__getitem__` is untyped, so one cast here keeps `Any` out of the rest — the same
    one-cast-at-the-boundary shape `ci.py` uses for `gh`'s JSON."""
    return cast(Task[Callable[..., object]], root[name])


def _requirements_table() -> str:
    """Every task needing something beyond a checkout, and what it needs."""
    root = _Root.collection
    if root is None:
        raise Exit("[docs.generate] no root collection registered — is this package half-imported?", code=1)
    rows = [(name, sorted(effective(_lookup(root, name)))) for name in sorted(root.task_names)]
    lines = ["| task | needs |", "| --- | --- |"]
    lines.extend(f"| `inv {name}` | {', '.join(needs)} |" for name, needs in rows if needs)
    return "\n".join(lines)


# name -> (file it lives in, how to render it). One entry today; the mechanism is the point.
_BLOCKS: tuple[tuple[str, Path, Callable[[], str]], ...] = (
    ("task-requirements", Path("README.md"), _requirements_table),
)


def _splice(text: str, name: str, body: str) -> str | None:
    """`text` with the named block's contents replaced, or None if it carries no such block."""
    begin, end = _BLOCK_BEGIN.format(name=name), _BLOCK_END.format(name=name)
    if begin not in text or end not in text:
        return None
    head, _, rest = text.partition(begin)
    _, _, tail = rest.partition(end)
    return f"{head}{begin}\n\n{body}\n\n{end}{tail}"


def _normalized(text: str) -> list[str]:
    """Lines with formatter-owned layout collapsed, for comparing a rendering against a formatted
    file: internal whitespace, and any run of three or more dashes.

    dprint aligns markdown table pipes **and pads the delimiter row to the column width**, so a
    freshly rendered table never matches the file byte-for-byte and a byte comparison would fail
    forever. Pre-padding the rendering to dprint's own alignment is the other way round, and it is a
    workaround somebody has to maintain in the renderer — the whole reason the generator runs
    *before* the formatters is so it can emit plain markdown and let dprint own the layout. The
    dashes are the half that whitespace normalization alone does not reach, and the half that was
    found by running it.

    **This is per line, so it does not cover prose the formatter re-wraps.** A block whose body is a
    paragraph rather than a table changes its line breaks under `dprint`'s `lineWidth`, and a
    line-by-line comparison reads that as a difference — so such a block would need either a
    pre-wrapped rendering or a paragraph-aware comparison here. Every block today is a table; the
    first prose block is the change that has to answer this."""
    return [_DASH_RUN_RE.sub("---", " ".join(line.split())) for line in text.splitlines() if line.strip()]


@task
def generate(c: Context):
    """Render this package's generated documentation blocks into the files that carry their markers.

    Runs first in `quality.fix`, ahead of the linters and formatters, so what it writes is formatted
    by the same pass that formats everything else rather than having to match the formatter's output
    by hand. A file with no markers — every consumer repo, today — is skipped silently.

    **Then the repo's own generators**, if it declares any in `repo-tasks.toml`'s `[docs]
    generators`. That is how a consumer's generator gets the same ordering: this package renders
    what it owns, the consumer's commands render what they own, and the formatters run after both.

    There is deliberately no check-half counterpart for a declared generator. A consumer's generator
    *writes* — that is what it is for — so running it from the read-only half is a category error,
    and the enforcement it would provide already exists one layer down: a drift test asserting the
    rendered block matches the file runs in the unit tier, which `quality.check` includes. It is also
    the better check, because it fails with a message naming the task to run."""
    for name, path, render in _BLOCKS:
        if not path.exists():
            continue
        current = path.read_text(encoding="utf-8")
        spliced = _splice(current, name, render())
        # Compared the same way `generate-check` compares, and for the sharper reason: a byte
        # comparison rewrites the block on every run, because what is on disk has been through
        # dprint and what was just rendered has not. The formatter then re-aligns it, and the file
        # shows as modified after every `inv quality.fix` forever — the oscillation this ordering
        # exists to remove, reintroduced by the generator instead of by the renderer's padding.
        if spliced is not None and _normalized(spliced) != _normalized(current):
            _ = path.write_text(spliced, encoding="utf-8", newline="\n")
            print(f"[docs.generate] regenerated {name} in {path}")
    for command in docs_generators():
        c.run(command, echo=True)


@task(name="generate-check")
def generate_check(c: Context):
    """Fail if a generated block is out of date. Read-only, offline, no temp files.

    This is the half that makes the generator enforceable: without it a contributor who skips the
    gate ships drift, which is what the deleted CI auto-commit job used to paper over. It compares
    with table alignment normalized away, so the formatter and the renderer cannot disagree forever
    over whitespace neither of them is really claiming."""
    stale = [
        f"{name} in {path}"
        for name, path, render in _BLOCKS
        if path.exists()
        and (spliced := _splice(path.read_text(encoding="utf-8"), name, render())) is not None
        and _normalized(spliced) != _normalized(path.read_text(encoding="utf-8"))
    ]
    if stale:
        raise Exit(f"[docs.generate-check] out of date: {'; '.join(stale)} — run `inv docs.generate`", code=1)


def _relink(text: str, source: Path, page: Path, places: Mapping[Path, Path]) -> str:
    """`text` of `source` with its relative links as they are from `page`, where the site has it.

    Only a link into one of the site's own folders changes. Any other is left as it stands, for the
    strict build to report: a page of the site cannot link to a file the site does not have. Code is
    skipped exactly as `_relative_links` skips it."""
    lines: list[str] = []
    in_fence = False
    for line in text.splitlines(keepends=True):
        if _FENCE_RE.match(line):
            in_fence = not in_fence
        if in_fence:
            lines.append(line)
            continue
        prose = _CODE_SPAN_RE.sub(lambda span: " " * len(span.group(0)), line)
        # From the last link to the first, so that a changed one does not move those still to do.
        for match in reversed(list(_LINK_RE.finditer(prose))):
            path, hash_mark, fragment = match.group(1).partition("#")
            if not path or path.startswith("/") or _SCHEME_RE.match(path):
                continue
            target = Path(os.path.normpath(source.parent / path))
            into = [folder for folder in places if target.is_relative_to(folder)]
            if not into:
                continue
            folder = max(into, key=lambda one: len(one.parts))
            there = places[folder] / target.relative_to(folder)
            new = Path(os.path.relpath(there, page.parent)).as_posix() + hash_mark + fragment
            line = line[: match.start(1)] + new + line[match.end(1) :]  # noqa: PLW2901 - rewritten in place
        lines.append(line)
    return "".join(lines)


def _put_together(pages: Mapping[str, str]) -> None:
    """Copy the folders of `[docs.pages]` into `build/docs`, each in its place on the site."""
    if _PAGES_DIR.exists():
        shutil.rmtree(_PAGES_DIR)
    places = {Path(source): Path(place) for source, place in pages.items()}
    if missing := [str(source) for source in places if not source.is_dir()]:
        raise Exit(f"[docs.build] no such folder in repo-tasks.toml's [docs.pages]: {', '.join(missing)}", code=1)
    taken: dict[Path, Path] = {}
    for folder, place in places.items():
        for source in sorted(path for path in folder.rglob("*") if path.is_file()):
            page = place / source.relative_to(folder)
            if page in taken:
                raise Exit(f"[docs.build] {taken[page]} and {source} are both {page.as_posix()} on the site", code=1)
            taken[page] = source
            target = _PAGES_DIR / page
            target.parent.mkdir(parents=True, exist_ok=True)
            if source.suffix == ".md":
                text = _relink(source.read_text(encoding="utf-8"), source, page, places)
                _ = target.write_text(text, encoding="utf-8", newline="\n")
            else:
                _ = shutil.copyfile(source, target)
    print(f"[docs.build] {len(taken)} files from {len(places)} folders in {_PAGES_DIR.as_posix()}")


@task
def clean(c: Context):
    """Remove the built docs site (site/)."""
    if not _SITE_DIR.exists():
        print("[docs.clean] site/ not present — nothing to clean")
        return
    shutil.rmtree(_SITE_DIR)
    print("[docs.clean] site/ removed")


def _require_zensical() -> None:
    """Preflight zensical, naming the group that supplies it.

    Deliberately not `configs.require_tool`, which is right for every other gate binary and wrong
    for this one: its message names the `repo-tasks-quality` manifest and `dependency-groups.dev`,
    and zensical is in neither. It is the consumer's own `docs` group, so a consumer following that
    remediation would sync the wrong group and see no change."""
    if shutil.which("zensical") is not None:
        return
    print(
        "[docs.build] zensical not found on PATH — this repo has a site config, so the docs site "
        "is meant to build, but zensical is not installed in this project's environment. It comes "
        "from the consumer's own `docs` dependency group, not from repo-tasks."
    )
    print("[docs.build] next: uv sync --group docs")
    raise Exit(code=1)


@task(pre=[clean])
def build(c: Context):
    """Build the docs site with zensical in strict mode (fails on any warning).

    In `quality.precommit` and deliberately not in `check`, which must stay read-only —
    `quality.precommit`'s own docstring carries that decision in full, and a second copy here is
    exactly how this paragraph came to argue for `check` months after the build moved out of it.

    Why the step exists at all: a renderer objects to things nothing else in the gate parses, and a
    docs failure that no local check sees shipped a red Pages deploy twice in one consumer while
    `CI` stayed green on both commits. It is defence in depth rather than the sole detector,
    though — `link_check` now resolves a link's fragment against the target's real headings, across
    every tracked `.md` rather than only `docs_dir`, needing no zensical and writing nothing. That
    is a weaker justification than the one this docstring used to give, and it is the true one.

    **A repo may keep its pages in several folders**: `repo-tasks.toml`'s `[docs.pages]` names each with
    its place on the site, and they are put together in `build/docs` first, which is then the config's
    `docs_dir`. Links between those folders are rewritten, so one file works on github.com and on the
    site.

    No-ops cleanly on a repo with neither `zensical.toml` nor `mkdocs.yml`, which is what makes it safe to run
    unconditionally in every consumer's gate — most of them have no docs site, and none of them
    declares zensical on repo-tasks' behalf. [PITFALL: the no-op is keyed on the config file rather
    than on whether zensical is installed. Keying on the tool would make "the docs group is not
    synced" indistinguishable from "this repo has no docs", which is the silent-pass shape this
    whole step exists to remove.]"""
    if not any(config.exists() for config in _SITE_CONFIGS):
        names = " or ".join(str(config) for config in _SITE_CONFIGS)
        print(f"[docs.build] no {names} — this repo has no docs site, nothing to build")
        return
    _require_zensical()
    if pages := docs_pages():
        _put_together(pages)
    c.run("zensical build --strict", echo=True)


@task
def serve(c: Context):
    """Serve the docs site locally with live reload (zensical serve).

    Preflighted exactly like `build`, and for the same reason: without it a consumer whose `docs`
    group is not synced gets the shell's bare exit 127 from a task that named zensical in its own
    docstring. No config check, though — unlike `build`, this is never run unconditionally by
    a gate, so someone typing it in a repo with no docs site wants zensical's own error about the
    missing config rather than a no-op.

    With a `[docs.pages]` table it serves the copy in `build/docs`, made once at the start, so an edit
    to a page shows after the next start and not at once."""
    _require_zensical()
    if pages := docs_pages():
        _put_together(pages)
    c.run("zensical serve", echo=True)
