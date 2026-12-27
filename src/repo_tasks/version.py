"""Wraps bump-my-version to bump every project sharing a version group in one commit+tag. Writes
a temporary per-group `.bumpversion.toml` at call time instead of a static one — confirmed
hands-on that bump-my-version's config-free CLI mode can't express a different search/replace
template per file, and a group's file set (which projects/charts belong to it) isn't fixed ahead
of time, only resolved from projects.py/repo-tasks.toml at call time.

One logical version, three spellings: the parts (`Version`) are the source of truth, and each
artifact kind serializes them its own way — PEP 440 in `pyproject.toml`/`uv.lock` (`1.1.0rc1`),
SemVer 2 in `Chart.yaml` and as the docker tag (`1.1.0-rc.1`). Nothing translates one string into
another; `docker.py`/`helm.py` ask for `semver()` and `dist.py` reads the PEP 440 form as-is. See
contributing/versioning.md."""

import fnmatch
import json
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from dunamai import Version as GitVersion
from invoke import Context, task

from .projects import (
    HelmChart,
    PythonProject,
    discover_helm_charts,
    discover_python_projects,
    javascript_versioned,
    not_version_tags,
)
from .refusal import Refusal
from .shell import quote_program

_PEP440 = re.compile(
    r"(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)"
    r"(?:rc(?P<rc>\d+))?"
    r"(?:\.dev(?P<dev>\d+))?"
    r"(?:\+g(?P<commit>[0-9a-f]+))?$"
)
# What bump-my-version is ever asked to parse: a committed version, which is `X.Y.Z`, `X.Y.ZrcN` or the
# development line's `X.Y.Z.devN`, never a dev *build* (`.devN+gHASH`, which `set_dev` writes itself).
_BUMP_PARSE = (
    r"(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)(?:(?P<pre_l>rc)(?P<pre_n>\d+))?(?:\.(?P<dev_l>dev)(?P<dev_n>\d+))?"
)
_PEP440_SERIALIZE = (
    '["{major}.{minor}.{patch}{pre_l}{pre_n}", "{major}.{minor}.{patch}.{dev_l}{dev_n}", "{major}.{minor}.{patch}"]'
)
_SEMVER_SERIALIZE = (
    '["{major}.{minor}.{patch}-{pre_l}.{pre_n}", "{major}.{minor}.{patch}-{dev_l}.{dev_n}", "{major}.{minor}.{patch}"]'
)

# `part` names accepted by `bump`/`next_version`, and the bump-my-version component each drives.
# major/minor/patch land on rc1 (the scheme's first pre-release value) unless the caller asks for
# a final version outright, which goes through --new-version instead — see bump_version.
_PARTS = {"major": "major", "minor": "minor", "patch": "patch", "rc": "pre_n", "final": "pre_l"}


@dataclass(frozen=True)
class Version:
    """The parts every artifact kind's version string is rendered from. `rc` is None for a final
    version; `dev`/`commit` are set only on a dev build (`set_dev`), never on a committed one."""

    major: int
    minor: int
    patch: int
    rc: int | None = None
    dev: int | None = None
    commit: str | None = None

    @classmethod
    def parse(cls, text: str) -> "Version":
        """Parse the PEP 440 form this package writes: `X.Y.Z`, `X.Y.ZrcN`, and the dev-build
        shapes `X.Y.Z[rcN].devN[+gHASH]`. Anything else — alpha/beta, post, epoch, an unrelated
        local segment — is rejected by name: no file in a repo on these tasks should hold one."""
        match = _PEP440.match(text)
        if match is None:
            raise Refusal(
                f"unsupported version {text!r} — expected X.Y.Z, X.Y.ZrcN, or a dev build X.Y.Z[rcN].devN[+gHASH]"
            )
        rc, dev = match["rc"], match["dev"]
        return cls(
            major=int(match["major"]),
            minor=int(match["minor"]),
            patch=int(match["patch"]),
            rc=int(rc) if rc is not None else None,
            dev=int(dev) if dev is not None else None,
            commit=match["commit"],
        )

    @property
    def base(self) -> str:
        return f"{self.major}.{self.minor}.{self.patch}"

    @property
    def is_final(self) -> bool:
        return self.rc is None and self.dev is None

    @property
    def is_development(self) -> bool:
        """A committed `X.Y.Z.devN`: the development line's own version, which says "the next release
        is at least X.Y.Z" and is never a released number. A dev *build* also carries a commit."""
        return self.dev is not None and self.rc is None and self.commit is None

    def key(self) -> tuple[int, int, int, int, int, int]:
        """Sorts the shapes this package writes the way PEP 440 and SemVer 2 both do: by base, and for
        one base `X.Y.Z.devN` < `X.Y.ZrcN.devM` < `X.Y.ZrcN` < `X.Y.Z`. The commit of a dev build is
        not part of the order, so two builds of one distance compare equal."""
        if self.rc is None and self.dev is not None:
            stage, number = 0, 0
        elif self.rc is not None:
            stage, number = 1, self.rc
        else:
            stage, number = 2, 0
        return (self.major, self.minor, self.patch, stage, number, self.dev if self.dev is not None else sys.maxsize)

    def pep440(self) -> str:
        """`pyproject.toml`/`uv.lock`: `1.1.0`, `1.1.0rc2`, `1.0.1.dev3+g1a2b3c`. The commit rides
        in a local version, which PyPI rejects and a private index accepts — exactly the split a
        dev build wants."""
        text = self.base
        if self.rc is not None:
            text += f"rc{self.rc}"
        if self.dev is not None:
            text += f".dev{self.dev}"
        if self.commit is not None:
            text += f"+g{self.commit}"
        return text

    def semver(self) -> str:
        """`Chart.yaml` and docker tags: `1.1.0`, `1.1.0-rc.2`, `1.0.1-dev.3.g1a2b3c`. The commit
        goes inside the pre-release identifiers, never as `+` build metadata: a docker tag forbids
        `+`, and one spelling for both keeps the chart's `appVersion` equal to the image tag."""
        identifiers: list[str] = []
        if self.rc is not None:
            identifiers += ["rc", str(self.rc)]
        if self.dev is not None:
            identifiers += ["dev", str(self.dev)]
        if self.commit is not None:
            identifiers.append(f"g{self.commit}")
        return self.base + (f"-{'.'.join(identifiers)}" if identifiers else "")


def semver(text: str) -> str:
    """The SemVer 2 spelling of a PEP 440 version string this package wrote."""
    return Version.parse(text).semver()


def later(first: str, second: str) -> str:
    """The later of two versions, `first` when they tie. This is how every version conflict is
    settled: a merge that would move a branch to an earlier version keeps the later one, so syncing
    can never take `develop` back to a number that has shipped."""
    return second if Version.parse(second).key() > Version.parse(first).key() else first


def next_development(released: str, part: str = "minor") -> str:
    """The development line's version after `released` shipped: `1.2.3` -> `1.3.0.dev0`, or
    `1.2.4.dev0` where `part` is `patch` (a repo's `[branches] next`, `projects.next_part`). A floor
    and not a promise: it says the next release is at least that, and which part the release really is
    still gets decided when it starts. Never equal to a released number, which is the point: a branch
    holding unreleased work must not carry the version of a release."""
    v = Version.parse(released)
    if not v.is_final:
        raise ValueError(f"{released!r} is not a final version — the development line follows a release")
    if part == "patch":
        return Version(v.major, v.minor, v.patch + 1, dev=0).pep440()
    return Version(v.major, v.minor + 1, 0, dev=0).pep440()


def _resolve_project(c: Context, group: str | None) -> PythonProject:
    """The python project whose `[project].version` is the group's version. Absence is an error
    here, not a no-op like `dist.py`/`docker.py`/`helm.py`: nothing else can supply a version, so a
    bump has nothing to write and a `current_version` query has nothing to answer — say so, rather
    than an IndexError out of `[0]`."""
    python_projects = discover_python_projects(c)
    if group is not None:
        python_projects = [p for p in python_projects if p.name == group]
        if not python_projects:
            raise Refusal(f"no project found for group {group!r}")
    if not python_projects:
        raise Refusal("no python project found (no pyproject.toml [project] table and no workspace members)")
    return python_projects[0]


def current_version(c: Context, group: str | None = None) -> str:
    """The current version of one group's project (PEP 440 form), resolved via projects.py."""
    return _resolve_project(c, group).version


def next_version(current: str, part: str, rc: bool = True) -> str:
    """The version `bump` would produce for `part`, computed without writing or committing
    anything. Hand-rolled rather than shelling out to `bump-my-version show --increment`, and safe
    only because tests/integration pins every transition here against that very command on the
    same generated config — a scheme divergence fails a test, not a release. gitflow.py uses this
    to name a release/hotfix branch *before* the bump commit exists.

    `major`/`minor`/`patch` land on `rc1` of the bumped base, exactly as bump-my-version's part
    arithmetic does once a pre-release component exists; `rc=False` asks for the final version
    outright (a hotfix), which `bump_version` then passes as `--new-version`. `rc` increments the
    candidate number, `final` drops it."""
    v = Version.parse(current)
    if v.dev is not None:
        raise Refusal(f"cannot bump from a dev build ({current!r}) — restore the committed version first")
    if part in ("major", "minor", "patch"):
        if part == "major":
            bumped = Version(v.major + 1, 0, 0)
        elif part == "minor":
            bumped = Version(v.major, v.minor + 1, 0)
        else:
            bumped = Version(v.major, v.minor, v.patch + 1)
        return Version(bumped.major, bumped.minor, bumped.patch, rc=1 if rc else None).pep440()
    if part == "rc":
        if v.rc is None:
            raise Refusal(f"{current!r} is a final version — start a new release/hotfix rather than bumping rc")
        return Version(v.major, v.minor, v.patch, rc=v.rc + 1).pep440()
    if part == "final":
        if v.rc is None:
            raise Refusal(f"{current!r} is already final")
        return Version(v.major, v.minor, v.patch).pep440()
    raise Refusal(f"unknown version part {part!r} (expected one of {', '.join(_PARTS)})")


def _toml_basic(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{escaped}"'


def _toml_literal(value: str) -> str:
    return f"'{value}'"


@dataclass(frozen=True)
class _FileEntry:
    """One `[[tool.bumpversion.files]]` entry, kept as data so `set_dev` can apply the same
    search/replace pair directly — a dev version has no bump-my-version spelling (its `parse`
    would reject the `.devN+g...` tail), so the one file set is rendered two ways."""

    filename: Path
    search: str
    replace: str
    semver: bool  # this file spells the version as SemVer (Chart.yaml); PEP 440 otherwise

    def toml(self) -> str:
        # Absolute, because bump-my-version 1.8 reads a relative `filename` from the directory of the config file,
        # which here is a temporary one, and fails with "File not found: <tmp>/pyproject.toml" (found releasing a
        # consumer, 2026-12-22; the lock here held 1.5.1, which read it from the working directory).
        entry = f'\n[[tool.bumpversion.files]]\nfilename = "{self.filename.absolute().as_posix()}"\n'
        # The uv.lock search is multi-line: a basic (double-quoted) TOML string keeps the `\n`
        # a real newline, where a literal (single-quoted) one would hand bump-my-version a
        # backslash and an `n`. Everything else contains double quotes and is literal-quoted.
        for key, value in (("search", self.search), ("replace", self.replace)):
            entry += f"{key} = {_toml_basic(value) if chr(10) in value else _toml_literal(value)}\n"
        if self.semver:
            entry += f"serialize = {_SEMVER_SERIALIZE}\n"
        return entry

    def rendered(self, current: Version, new: Version) -> tuple[str, str]:
        spell = Version.semver if self.semver else Version.pep440
        return (
            self.search.replace("{current_version}", spell(current)),
            self.replace.replace("{new_version}", spell(new)),
        )


def _file_entries(project: PythonProject, charts: list[HelmChart], lock_path: Path | None = None) -> list[_FileEntry]:
    entries = [
        _FileEntry(project.path / "pyproject.toml", 'version = "{current_version}"', 'version = "{new_version}"', False)
    ]
    # Anchored on the preceding `name = ...` line: uv.lock spells this project's own version
    # exactly like every dependency's (`version = "X"` inside a [[package]] block), so a bare
    # search would also hit any dependency pinned at the same number. The name line is unique
    # per package, and uv always writes it immediately before `version`.
    if lock_path is not None:
        entries.append(
            _FileEntry(
                lock_path,
                f'name = "{project.name}"\nversion = "{{current_version}}"',
                f'name = "{project.name}"\nversion = "{{new_version}}"',
                False,
            )
        )
    # The search patterns assume `helm create`'s own scaffold quoting: `version:` unquoted,
    # `appVersion:` quoted. The quoted appVersion form also keeps the bare `version: X` search
    # from matching inside the appVersion line (`version: X` is a substring of an unquoted
    # `appVersion: X`). bump-my-version fails loudly when a search string is absent, so a chart
    # straying from that quoting breaks the bump instead of half-applying it.
    for chart in charts:
        chart_yaml = chart.path / "Chart.yaml"
        entries.append(_FileEntry(chart_yaml, "version: {current_version}", "version: {new_version}", True))
        entries.append(_FileEntry(chart_yaml, 'appVersion: "{current_version}"', 'appVersion: "{new_version}"', True))
    return entries


# What bump-my-version treats as shell syntax in a hook: it refuses such a hook unless the config
# says `allow_shell_hooks = true`, and runs everything else as an argv with no shell.
_SHELL_SYNTAX = re.compile(r"[|;&`$<>()\n\r]")


def _python_command(*args: str) -> str:
    """A command line that runs this interpreter, quoted so both parsers read it back: `sys.executable`
    and not a bare `python`, which on a machine where `inv` was started from the venv's own shim is
    still the base interpreter when a hook looks it up, and has no `repo_tasks` in it (measured)."""
    argv = [sys.executable, *args]
    # `list2cmdline` on every OS and no branch on the platform: its double quotes are what Windows'
    # `CreateProcess` parses and what `shlex.split` (how bump-my-version reads a hook elsewhere)
    # parses, and the type checker folds a platform test to one branch, which left the other branch's
    # import looking unused.
    return subprocess.list2cmdline(argv)


def _javascript_hooks(new: Version | None) -> list[str]:
    """The pre-commit hooks that carry the version into the declared JavaScript roots: one
    `python -m repo_tasks.npm_version` per root, which writes npm's own way and stages what it wrote
    (bump-my-version stages only the files its own config lists). See `npm_version.py` for why the
    hook is a module and not `npm version`, and for why it is not a text entry in the config: a text
    search in a lockfile also matches every dependency locked at the same number."""
    versioned = javascript_versioned()
    if not versioned or new is None:
        return []
    return [_python_command("-m", "repo_tasks.npm_version", root, new.semver()) for root in versioned]


def _bumpversion_config(
    project: PythonProject,
    charts: list[HelmChart],
    tag: bool,
    lock_path: Path | None = None,
    new: Version | None = None,
) -> str:
    tag_config = 'tag = true\ntag_name = "v{new_version}"' if tag else "tag = false"
    # uv.lock embeds the project's own version, and `uv sync --locked` rejects a lock whose copy
    # disagrees with pyproject.toml (astral-sh/uv#15643) — so a bump that left it alone would
    # commit a stale lock that fails the next `venv.sync` on a tree that looks clean. Rewriting
    # the field here keeps it in the same commit bump-my-version already owns; `uv lock --check`
    # as a pre-commit hook proves the rewrite left the lock consistent before anything is
    # committed, so a pattern that ever misfires fails the bump instead of shipping. Measured:
    # a text-rewritten version passes both `uv lock --check` and `uv sync --locked`.
    hooks = [*(["uv lock --check"] if lock_path is not None else []), *_javascript_hooks(new)]
    hook_config = f"pre_commit_hooks = {json.dumps(hooks)}\n" if hooks else ""
    # Only for a hook that has shell syntax in it, which a quoted interpreter path with a `(` in it
    # does (`Program Files (x86)`): the shell then parses what list2cmdline or shlex quoted.
    if any(_SHELL_SYNTAX.search(hook) for hook in hooks):
        hook_config += "allow_shell_hooks = true\n"
    # `pre_l`/`pre_n` give the scheme its rc cycle: every major/minor/patch bump resets them to
    # their first values (`rc`, `1`), `pre_n` counts candidates, and `pre_l` moving to its
    # optional value `final` drops both from the serialized string. Chart.yaml entries override
    # `serialize` to the SemVer spelling of the same parts.
    # `dev_l`/`dev_n` are the development line's `.devN`. Its optional value is its FIRST one, so every
    # major/minor/patch bump resets it to nothing and the arithmetic above is unchanged; a dev version
    # is only ever reached by stating it outright (`set_version`), since part arithmetic on one is
    # wrong (measured: `minor` from `1.4.0.dev0` gave `1.5.0rc1.dev0`).
    config = f"""\
[tool.bumpversion]
current_version = "{project.version}"
commit = true
{tag_config}
parse = '''{_BUMP_PARSE}'''
serialize = {_PEP440_SERIALIZE}
{hook_config}
[tool.bumpversion.parts.pre_l]
values = ["rc", "final"]
optional_value = "final"

[tool.bumpversion.parts.pre_n]
first_value = "1"

[tool.bumpversion.parts.dev_l]
values = ["final", "dev"]
optional_value = "final"

[tool.bumpversion.parts.dev_n]
first_value = "0"
"""
    for entry in _file_entries(project, charts, lock_path):
        config += entry.toml()
    return config


def _lock_path() -> Path | None:
    # The workspace root's lock, never `project.path / "uv.lock"`: a workspace member has no lock
    # of its own, its version lives in the root one alongside every other member's.
    return Path("uv.lock") if Path("uv.lock").exists() else None


def bump_version(c: Context, part: str, group: str | None = None, tag: bool = True, rc: bool = True) -> str:
    """The bump itself, as a plain function: `gitflow` and `trunkflow` both drive it as a step of a
    longer flow, and the `bump` task below is the same thing under a name invoke can publish.

    Public, and not `_bump` as it was until 2026-09-07. The underscore was documented in two
    modules as keeping the function out of the CLI namespace, and it never did: `Collection.
    from_module` collects `Task` objects and nothing else, verified against invoke 3.0.3, so a
    public plain function is not published either. What the underscore actually bought was a name
    that does not collide with the task's, which a real name buys too — while costing two sibling
    modules a `reportPrivateUsage` suppression apiece for importing something they legitimately
    depend on."""
    if part not in _PARTS:
        raise Refusal(f"unknown version part {part!r} (expected one of {', '.join(_PARTS)})")
    project = _resolve_project(c, group)
    charts = [chart for chart in discover_helm_charts(c) if chart.group == project.name]
    # The version the bump will produce, known before bump-my-version runs because `next_version` is
    # pinned against it by tests/integration. npm needs it as a literal: a hook cannot be handed the
    # new version portably (`$BVHOOK_NEW_VERSION` is not spelled the same in cmd.exe and a POSIX
    # shell), and bump-my-version's own spelling is PEP 440, not the SemVer a package.json holds.
    # Only when a JavaScript root is versioned: every other repo keeps asking bump-my-version alone,
    # so a part that `next_version` rejects (`rc` on a final version) is still its answer to give.
    new = Version.parse(next_version(project.version, part, rc=rc)) if javascript_versioned() else None
    outright = next_version(project.version, part, rc=False) if part in ("major", "minor", "patch") and not rc else None
    # bump-my-version's own arithmetic can only land on rc1 for a final one (pre_n resets to its first
    # value); the final version is stated outright instead, in one commit.
    _run_bump(c, _PARTS[part], project, charts, tag, new, outright)
    return discover_python_projects(c)[0].version


def _run_bump(
    c: Context,
    component: str,
    project: PythonProject,
    charts: list[HelmChart],
    tag: bool,
    new: Version | None,
    outright: str | None,
) -> None:
    """Write one generated config, run bump-my-version on it once, and delete the config. `outright`
    is the version to state with `--new-version` (the component is then only what the CLI insists on)."""
    config = _bumpversion_config(project, charts, tag, lock_path=_lock_path(), new=new)
    with tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False) as f:
        _ = f.write(config)
        config_path = Path(f.name)
    # As a module of this interpreter, never by name: a global `uv tool install` puts invoke's
    # commands on PATH and not those of repo-tasks' dependencies, so a consumer that declares no
    # bump-my-version of its own has none to find.
    cmd = f"{quote_program(sys.executable)} -m bumpversion bump {component} --config-file {config_path.as_posix()}"
    if outright is not None:
        cmd += f" --new-version {outright}"
    try:
        c.run(cmd, echo=True)
    finally:
        config_path.unlink()


def set_version(c: Context, new_version: str, group: str | None = None, tag: bool = False) -> str:
    """State a committed version outright, in one commit: what moves a branch onto, or off, a
    development version. `version.bump` is part arithmetic and `X.Y.Z.devN` has none that works
    (a `minor` from `1.4.0.dev0` gave `1.5.0rc1.dev0`), so every transition that touches one is
    stated, which `bump-my-version` accepts for any shape its scheme parses. Refuses a dev build
    (`+gHASH`, which `set_dev` writes uncommitted) and a version equal to the current one. Returns
    the PEP 440 string now committed."""
    wanted = Version.parse(new_version)
    if wanted.commit is not None or (wanted.dev is not None and wanted.rc is not None):
        raise Refusal(f"{new_version!r} is not a committed version — expected X.Y.Z, X.Y.ZrcN or X.Y.Z.devN")
    project = _resolve_project(c, group)
    if Version.parse(project.version).pep440() == wanted.pep440():
        raise Refusal(f"the version is already {project.version!r} — nothing to write")
    charts = [chart for chart in discover_helm_charts(c) if chart.group == project.name]
    _run_bump(c, "patch", project, charts, tag, wanted if javascript_versioned() else None, wanted.pep440())
    return discover_python_projects(c)[0].version


@task(
    help={
        "part": "major/minor/patch (land on rc1), rc (next candidate), or final (drop the rc)",
        "group": "Version group to bump (default: the repo's own root project)",
        "tag": "Tag the bump commit vX.Y.Z[rcN] (default: yes)",
        "rc": "For major/minor/patch: bump to rc1 (default) or straight to the final version (--no-rc)",
    }
)
def bump(c: Context, part: str, group: str | None = None, tag: bool = True, rc: bool = True) -> str:
    """Bump one version group: writes the new version into every file that group's projects live
    in and commits. Tags `vX.Y.Z[rcN]` unless `tag=False` — gitflow.py's release_start/hotfix_start
    pass tag=False since the final tag belongs on main at finish time, not on develop at bump
    time. Returns the new version string."""
    return bump_version(c, part, group=group, tag=tag, rc=rc)


def _dev_version(commit_length: int = 7, committed: Version | None = None) -> Version:
    """The version of the working tree's HEAD as a dev build, dunamai's scheme: the next patch of
    the nearest final tag (or the next candidate of a nearest rc tag), then the commit distance
    and short hash. Exactly at a tag it is the tag's own version — a dev build of a release commit
    is that release.

    **When the file holds a development version (`X.Y.0.dev0`) the build is of that base**, not of
    dunamai's next patch: `develop` promises `X.Y.0`, so an artifact built from it is
    `X.Y.0.devN+gHASH`, agrees with the file, and sorts above the committed `.dev0` and below every
    candidate of `X.Y.0`. Without this a build from `develop` said `0.1.1.dev5` while the file said
    `0.2.0.dev0`, and the two were different numbers for one tree."""
    # A tag `[tags] not-versions` names is passed over: dunamai puts the prefix right after the pattern's `^`.
    ignored = "|".join(fnmatch.translate(pattern) for pattern in not_version_tags())
    git = GitVersion.from_git(commit_length=commit_length, pattern_prefix=f"(?!{ignored})" if ignored else None)
    if git.distance == 0:
        return Version.parse(git.base if git.stage is None else f"{git.base}rc{git.revision}")
    if committed is not None and committed.is_development:
        return Version(committed.major, committed.minor, committed.patch, dev=git.distance, commit=git.commit)
    bumped = git.bump()
    rc = bumped.revision if bumped.stage == "rc" else None
    return Version.parse(f"{bumped.base}{f'rc{rc}' if rc is not None else ''}.dev{git.distance}+g{git.commit}")


@task(help={"group": "Version group to rewrite (default: the repo's own root project)"})
def set_dev(c: Context, group: str | None = None) -> str:
    """Write a dev-build version into the working tree, without committing it.

    It goes into `pyproject.toml`, `uv.lock` and every chart in the group: `1.0.1.dev3+g1a2b3c`
    from a tree three commits past `v1.0.0`, `1.0.1-dev.3.g1a2b3c` in the charts. For
    `dist.build --dev`/`docker.build --dev`/`helm.package --dev`, which call it first. Refuses on a
    dirty tree, so it can never write over uncommitted work and the undo is always the `git restore`
    it prints; a CI checkout is clean by construction. Returns the new PEP 440 string."""
    # Through `c.run`, like every other command in this package, rather than the `subprocess.run`
    # this used to call while holding a Context: a command that reaches around the runner is
    # invisible to report mode, and its unit test had to monkeypatch `subprocess.run` for the whole
    # process to control an answer the MockContext was already there to give. `trunkflow` asks the
    # same question the same way.
    if c.run("git status --porcelain", hide=True).stdout.strip():
        raise Refusal(
            "working tree is dirty — set_dev only rewrites a clean checkout, so its undo is a plain git restore"
        )
    project = _resolve_project(c, group)
    charts = [chart for chart in discover_helm_charts(c) if chart.group == project.name]
    current = Version.parse(project.version)
    new = _dev_version(committed=current)
    entries = _file_entries(project, charts, lock_path=_lock_path())
    for entry in entries:
        search, replace = entry.rendered(current, new)
        text = entry.filename.read_text(encoding="utf-8")
        if search not in text:
            raise Refusal(f"did not find {search!r} in {entry.filename.as_posix()} — nothing rewritten")
        _ = entry.filename.write_text(text.replace(search, replace, 1), encoding="utf-8", newline="\n")
        print(f"[version.set_dev] {entry.filename.as_posix()}: {search.splitlines()[-1]} -> {replace.splitlines()[-1]}")
    written = [e.filename.as_posix() for e in entries]
    for root in javascript_versioned():
        # Imported here and not at the top: `python -m repo_tasks.npm_version` is what the bump hook
        # runs, and a module the package itself imports is "found in sys.modules" when run that way.
        from .npm_version import set_version  # noqa: PLC0415 — see the comment above

        print(f"[version.set_dev] npm version {new.semver()} in {root}")
        set_version(root, new.semver())
        written += [f"{root}/package.json", f"{root}/package-lock.json"]
    print(f"[version.set_dev] undo with: git restore {' '.join(written)}")
    return new.pep440()
