"""The pull-request plumbing the two branching models share: open one, require that one merged, name
what its text defaults to, remove the branch that carried it.

It lived in `gitflow.py` as private helpers until `trunkflow.py` needed the same four steps for a
protected trunk. A model importing another model's underscore names is the coupling the `-flow`
modules are separate to avoid, so the helpers moved to a module neither owns. Nothing here knows a
branch model: each takes the branch, base and tag it is told about.
"""

import re
import tempfile
from pathlib import Path

from invoke import Context

from .refusal import Refusal
from .shell import quote, text_option
from .skillscripts import command, run


def open_pr(c: Context, branch: str, base: str, title: str, body: str, draft: bool = False) -> str:
    """Open the PR, quoting the two arguments that carry prose. A `draft` cannot be merged by accident.

    `shell.quote` rather than the `"{title}"` this used to interpolate into: every other argument
    this module builds is a branch name or a version it computed itself, but a title and a body are
    text, and a double-quoted shell string runs what backticks and `$(...)` enclose. A feature named
    after a ticket is enough to reach it — `--name 'fix $(hostname)'` substituted before git ever
    saw it. Nothing here is a privilege boundary (the caller could type the command themselves), so
    this is about a command that does what it says rather than about defence."""
    quoted = quote(branch)
    c.run(f"git push -u origin {quoted}", echo=True)
    flag = " --draft" if draft else ""
    with text_option("--body", "--body-file", body) as body_option:
        result = c.run(
            f"gh pr create --base {base} --head {quoted} --title {quote(title)} {body_option}{flag}", echo=True
        )
    return result.stdout.strip()


def update_pr(c: Context, url: str, title: str | None, body_file: str | None) -> None:
    """Give an open pull request the title and the description the caller has, and leave what they did
    not give as it is."""
    options: list[str] = []
    if title or body_file:
        title, _ = pr_text(title, body_file, "", "")
    if title:
        options.append(f"--title {quote(title)}")
    if body_file:
        options.append(f"--body-file {quote(Path(body_file).as_posix())}")
    if options:
        c.run(f"gh pr edit {quote(url)} {' '.join(options)}", echo=True)


def mark_ready(c: Context, url: str) -> None:
    """Take a pull request out of draft; gh says so and exits 0 when it already was."""
    c.run(f"gh pr ready {quote(url)}", echo=True)


def existing_pr(c: Context, branch: str) -> str:
    """The URL of the open pull request whose head is `branch`, or "" when there is none. A finalize
    that failed after publishing its tag is re-run to finish its sync pull request, and opening a
    second one for the same head would either fail or leave two."""
    result = c.run(f"gh pr list --head {quote(branch)} --state open --json url --jq .[0].url", hide=True, warn=True)
    url = result.stdout.strip() if result.ok else ""
    return "" if url == "null" else url


def number_in(url: str) -> int | None:
    """The number of the pull request a URL names, which is how pr-scribe and release-herald ask for
    one; None for text that holds no such URL."""
    found = re.search(r"/pull/(\d+)", url)
    return int(found[1]) if found else None


def number_of(c: Context, branch: str) -> int | None:
    """The number of the pull request whose head is `branch`, open or merged, or None. Never a reason to
    stop: it is only asked for to print a command that names it."""
    result = c.run(f"gh pr view {quote(branch)} --json number --jq .number", hide=True, warn=True)
    text = result.stdout.strip()
    return int(text) if result.ok and text.isdigit() else None


def describe_back_merge(c: Context, scribe: Path, base: str, head: str, title: str) -> str | None:
    """The description pr-scribe writes for a merge of what shipped back into `base`, or None when it
    could not write one or its own `check` refused it.

    None rather than an error, because of when this runs: the release's tag is already public, so the
    pull request has to open whatever happens to its text. The caller prints the command that writes
    it later."""
    with tempfile.TemporaryDirectory(prefix="repo-tasks-pr-") as directory:
        path = Path(directory) / "description.md"
        written = run(c, scribe, *_back_merge_args(base, head, title, path))
        if not written.ok or not run(c, scribe, "check", path.as_posix()).ok:
            return None
        try:
            return path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None


# What a description pr-scribe wrote opens with, and where it keeps the title it was written for.
_SCRIBED = "<!-- prs:v"
_SCRIBED_TITLE = re.compile(r"<!-- prs:title (.*?) -->")


def read_body(body_file: str) -> str:
    """The description the caller wrote, refused by name when the file is not there."""
    path = Path(body_file)
    if not path.is_file():
        raise Refusal(f"--body-file {body_file} is not a file — write the description first, then re-run this")
    return path.read_text(encoding="utf-8")


def is_scribed(body_file: str) -> bool:
    """Whether pr-scribe wrote this description, so its computed parts can go stale and be sealed again."""
    return read_body(body_file).startswith(_SCRIBED)


def seal(c: Context, scribe: Path, body_file: str) -> bool:
    """Bring the computed parts of a pr-scribe description up to the commits its branch holds now, in the
    file itself, and say whether its own `check` accepts the result."""
    path = Path(body_file).as_posix()
    return run(c, scribe, "seal", path).ok and run(c, scribe, "check", path).ok


def _back_merge_args(base: str, head: str, title: str, out: Path) -> tuple[str, ...]:
    return (
        *("describe", "--kind", "back-merge", "--base", base, "--head", head),
        *("--title", title, "--out", out.as_posix()),
    )


def back_merge_repair(scribe: Path, base: str, head: str, title: str, number: int | None) -> tuple[str, str]:
    """The two commands that give a pull request the description `describe_back_merge` could not: write
    it to a file, and once its findings are fixed there, put it on the pull request."""
    out = Path(tempfile.gettempdir()) / f"{head.replace('/', '-')}.md"
    return (
        command(scribe, *_back_merge_args(base, head, title, out)),
        command(scribe, "update", str(number) if number else "<number>", out.as_posix()),
    )


def require_merged(c: Context, branch: str, base: str) -> None:
    """Refuse to finalize until the PR from `branch` into `base` has actually merged. Without this
    the finalize sequence fails open: `git merge --ff-only origin/main` succeeds trivially when
    local and remote main are already equal, so the tag lands on the *old* tip and gets pushed —
    a wrong-commit tag, which is the one release state that can't be cleanly undone once anything
    (a consumer, a tag-triggered publish workflow) has seen it. The PR's state is the only signal
    that survives every merge strategy: a squash or rebase merge leaves no ancestry between the
    branch and main for `git merge-base` to find."""
    result = c.run(f"gh pr view {branch} --json state --jq .state", hide=True, warn=True)
    state = result.stdout.strip() if result.ok else "no PR found"
    if state != "MERGED":
        raise Refusal(
            f"the PR from {branch} into {base} is not merged yet (gh reports: {state}) — merge it on GitHub first, "
            "then re-run this; if it was never opened, run the matching *-finish task"
        )


def require_tag_absent(c: Context, tag: str) -> None:
    """A release/hotfix about to be named after a version whose tag already exists means the base
    branch never received that version — almost always a `sync/<tag>` PR closed without merging,
    so develop still carries the pre-release version and the arithmetic lands on a number main
    already shipped. Catching it here, before any branch is cut, beats the alternative: nothing
    else notices until `git tag` fails inside *_finalize, after the PR has already been reviewed
    and merged."""
    existing = c.run(f"git tag --list {tag}", hide=True).stdout.strip()
    if existing:
        raise Refusal(
            f"tag {tag} already exists, so the version this branch would carry has already shipped — the base branch "
            f"is behind main. Merge (or recreate) the sync/{tag} PR into it first, then re-run this"
        )


# What a reviewer reads before the description stops being read. Measured on 38 descriptions written by the
# replay of one repository: the structure of a description alone (the sections that say nothing is breaking,
# nothing to do and nothing to skip, plus a table) is about 250 words, a lean one with a short summary and a
# list of its commits is about 360, and the long ones, 1,000 to 2,650, were one summary holding every commit's
# reasoning. 500 leaves the first two alone and warns on the third, whose reasoning belongs in the commits,
# which `git log` keeps.
REVIEWABLE_WORDS = 500

_HIDDEN = re.compile(r"<!--.*?-->", re.DOTALL)
_WORD = re.compile(r"[A-Za-z0-9][\w'.-]*")


def visible_words(text: str) -> int:
    """The words of a description a person sees: hidden comments (a format's tags and data) are not counted,
    and neither is a table's punctuation, which `split()` would count as a word each."""
    return len(_WORD.findall(_HIDDEN.sub("", text)))


def pr_text(title: str | None, body_file: str | None, default_title: str, default_body: str) -> tuple[str, str]:
    """The title and body a pull request opens with: the caller's, or the placeholder this module
    always wrote. The body is read from a file rather than taken as an argument because a description
    is long, and a shell is the wrong place to carry it. A description pr-scribe wrote holds the title it
    was written for, which is the default then.

    A body over `REVIEWABLE_WORDS` is opened all the same and the length is said once: a description is
    the author's to write, and a refusal would only teach a wrapper to skip the check. Not for one pr-scribe
    wrote: its own check counts the words, without the lists it computes, which a release cannot shorten."""
    body = read_body(body_file) if body_file else default_body
    scribed = body.startswith(_SCRIBED)
    held = _SCRIBED_TITLE.search(body) if scribed else None
    default_title = held[1].strip() if held else default_title
    words = visible_words(body)
    if words > REVIEWABLE_WORDS and not scribed:
        print(
            f"[pullrequest] the description is {words} words and a reviewer reads about {REVIEWABLE_WORDS}: keep "
            "what changed and why here, and leave the reasoning to the commits"
        )
    return title or default_title, body


def delete_finished_branch(c: Context, branch: str) -> None:
    """Remove a branch whose PR has merged, locally and on origin — what local mode's
    `git branch -d` always did and PR mode never did.

    `-D`, not `-d`: after a squash or rebase merge git sees no ancestry between the branch and the
    trunk and would refuse `-d` on a branch that did merge. `require_merged` has already
    established that from the PR state, which is the one signal that survives every strategy. The
    remote half is checked first, because GitHub may already have deleted the head branch itself,
    and a delete of a missing ref fails. The merged PR keeps its commits either way."""
    c.run(f"git branch -D {branch}", echo=True)
    if c.run(f"git ls-remote --heads origin {branch}", hide=True).stdout.strip():
        c.run(f"git push origin --delete {branch}", echo=True)


def merge_commit(c: Context, branch: str) -> str:
    """The commit a merged pull request left on its base: the squash commit, the merge commit, or
    the rebased tip. A trunk may have moved on since, so a release is tagged at this commit and not
    at whatever the trunk's tip is by the time someone gets to it."""
    result = c.run(f"gh pr view {quote(branch)} --json mergeCommit --jq .mergeCommit.oid", hide=True, warn=True)
    oid = result.stdout.strip() if result.ok else ""
    if not oid or oid == "null":
        raise Refusal(f"gh reports no merge commit for the pull request from {branch} — is it merged?")
    return oid
