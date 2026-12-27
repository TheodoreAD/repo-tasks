"""What a repository has already released, read from its git tags and from the trailers its merged
commits carry. Read-only: nothing here writes a tag, a branch or a version.

Two questions the branching flows keep asking, and one module answering both so they cannot disagree:
which versions have shipped (so a version is never reused, and a branch holding unreleased work is
never at a released number), and how much the merged work has moved the surface since the last one
(so a release cannot be cut with a smaller part than the work recorded).
"""

from fnmatch import fnmatchcase

from invoke import Context

from .projects import DATE_MAJOR, not_version_tags
from .refusal import Refusal
from .version import Version

# What a merged commit says it changed, as pr-scribe writes it in an `Impact:` trailer, smallest first.
_IMPACT = ("none", "patch", "minor", "major")
_TAG_PREFIX = "v"


def released_versions(c: Context, ref: str | None = None) -> list[Version]:
    """Every final version a tag names, oldest first. With `ref`, only the tags reachable from it,
    which is what "has this branch already got that release" means; without it, every tag in the
    repository, which is what "has that number ever been used" means.

    A tag that is not `v` and a final version (a candidate `v1.4.0rc1`, a tag of something else) is
    skipped, never an error: a repository's tags are not all this package's to parse. So is a tag that
    `[tags] not-versions` names (`projects.not_version_tags`), unless it is plainly a release."""
    ignored = not_version_tags()
    merged = f" --merged {ref}" if ref else ""
    names = c.run(f'git tag --list "{_TAG_PREFIX}[0-9]*"{merged}', hide=True).stdout.split()
    found: list[Version] = []
    for name in names:
        try:
            parsed = Version.parse(name.removeprefix(_TAG_PREFIX))
        except ValueError:
            continue
        pattern = next((p for p in ignored if fnmatchcase(name, p)), None)
        if pattern is not None:
            if parsed.major < DATE_MAJOR:
                raise Refusal(
                    f"repo-tasks.toml: [tags] not-versions pattern {pattern!r} would hide {name}, a real version "
                    "this repository has tagged — narrow the pattern"
                )
            continue
        if parsed.is_final:
            found.append(parsed)
    return sorted(found, key=Version.key)


def latest_release(c: Context, ref: str | None = None) -> Version | None:
    """The highest final version a tag names (reachable from `ref` when given), or None before the
    first release."""
    found = released_versions(c, ref)
    return found[-1] if found else None


def impact_since(c: Context, ref: str, tag: str | None = None) -> str:
    """The largest `Impact:` trailer among the commits in `tag..ref` (everything reachable from `ref`
    when there is no tag yet): one of `none`, `patch`, `minor`, `major`.

    A repository whose commits carry no such trailer answers `none`, which means "nothing recorded"
    and puts no floor under a release. A value that is not one of the four is ignored for the same
    reason a foreign tag is: it is another tool's trailer."""
    span = f"{tag}..{ref}" if tag else ref
    values = c.run(f'git log {span} --format="%(trailers:key=Impact,valueonly)"', hide=True).stdout.split()
    levels = [_IMPACT.index(v.lower()) for v in values if v.lower() in _IMPACT]
    return _IMPACT[max(levels)] if levels else "none"


def floor_part(impact: str, released: Version | None) -> str | None:
    """The smallest part a release must bump for work that recorded `impact`, or None for no floor.

    Under `0.x` SemVer promises nothing, and this package's own rule applies (`contributing/
    versioning.md`): minor means the shipped surface moved. So a recorded major is a minor there,
    and from `1.0` it is a major, which is the one rule 1.0 adds."""
    if impact == "none":
        return None
    if impact == "major" and released is not None and released.major == 0:
        return "minor"
    return impact
