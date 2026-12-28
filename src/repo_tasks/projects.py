"""Project discovery. Python projects reuse `uv`'s own workspace mechanism as the source of truth
instead of inventing a parallel manifest; docker images and Helm charts aren't modeled by `uv` at
all, so they resolve from `repo-tasks.toml`'s `[[docker]]`/`[[helm]]` entries instead, with a
zero-config Dockerfile-at-root fallback for the common single-image case. Every later task module
(docker.py, dist.py, helm.py, version.py) calls into here instead of hardcoding "the repo
root"."""

import os
import re
import tomllib
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from typing import cast

from invoke import Context

from .refusal import Refusal
from .related import SCOPES, Coupling, Rules

_REPO_TASKS_TOML = Path("repo-tasks.toml")

# The repo root, as every task here already assumes: cwd. A module constant rather than a `Path()`
# call in a parameter default, which `reportCallInDefaultInitializer` rejects.
_CWD = Path()


def tracked_files(c: Context, *patterns: str) -> list[str]:
    """Files matching the git pathspecs — tracked, or untracked but not ignored, so a file written a
    moment ago is seen before it is ever `git add`ed and `.gitignore` is honoured without any tool
    needing its own exclude list.

    An empty list on any git failure (not a repo at all), which every caller treats as "nothing to
    do" — that is what lets each file-gated step no-op cleanly instead of erroring.

    Lives here rather than in quality.py, where it started, because docs.py needs the same listing
    and quality.py imports docs.py for the gate's pre-chain: the other direction would be an import
    cycle. Discovery is this module's job anyway."""
    specs = " ".join(f'"{p}"' for p in patterns)  # double quotes: cmd.exe keeps single ones
    result = c.run(f"git ls-files --cached --others --exclude-standard -- {specs}", hide=True, warn=True)
    return result.stdout.split() if result.ok else []


def require_clean_tree(c: Context, action: str) -> None:
    """Refuse to go on with `action` while the working tree has uncommitted or untracked changes.

    A version bump commits every file the version appears in, so an unrelated modified file would ride
    along in a commit whose message describes only the bump, and `bump-my-version` refuses a dirty tree
    itself, but only after the caller has already made its branch, leaving the user on a half-started
    one. Asked first, it costs nothing and leaves everything as it was."""
    if c.run("git status --porcelain", hide=True).stdout.strip():
        raise Refusal(f"working tree is not clean — commit or stash before {action}")


def current_branch(c: Context) -> str:
    """The branch the checkout is on.

    Here rather than in a branching-model module, because it is a fact about the checkout and not
    about any model: `gitflow.py` and `trunkflow.py` each had their own identical copy, which is
    what a question filed under whoever asked it first looks like. It sits beside `tracked_files`
    for the same reason — this module is already where the package asks git about the repo it is
    standing in, and `trunk_branch`/`develop_branch`, the names a repo *declares*, are the other
    half of the same subject."""
    return c.run("git rev-parse --abbrev-ref HEAD", hide=True).stdout.strip()


def held_elsewhere(c: Context, branch: str) -> str | None:
    """The path of another worktree that has `branch` checked out, or None. Git lets one worktree at a
    time have a branch, so `git checkout` of one that is held elsewhere fails."""
    if current_branch(c) == branch:
        return None
    path = ""
    for line in c.run("git worktree list --porcelain", hide=True).stdout.splitlines():
        if line.startswith("worktree "):
            path = line.removeprefix("worktree ")
        elif line == f"branch refs/heads/{branch}":
            return path
    return None


@dataclass(frozen=True)
class PythonProject:
    name: str
    path: Path
    version: str


@dataclass(frozen=True)
class DockerImage:
    name: str
    path: Path
    dockerfile: Path
    image: str
    group: str


@dataclass(frozen=True)
class HelmChart:
    name: str
    path: Path
    registry: str | None
    group: str


@dataclass(frozen=True)
class Consumer:
    """A repo that uses `repo_tasks` — declared in this repo's `repo-tasks.toml`, or a clone beside it.

    `missing` rather than an exception at discovery time, so one absent checkout does not stop the
    other four being measured; the reporter turns it into a named failure instead of a silent skip,
    which is the whole distinction the declared list exists to preserve."""

    name: str
    path: Path

    @property
    def missing(self) -> bool:
        return not self.path.is_dir()


def _load_toml(path: Path) -> dict[str, object]:
    with path.open("rb") as f:
        return cast(dict[str, object], tomllib.load(f))


# The branch names every git-flow-shaped task assumed as literals until 2026-09-06. `main`/`develop`
# stay the defaults — they are this family's convention and no consumer following it has to write
# anything — but they are now one answer read from one place instead of ~25 string literals across
# four modules, so a repo on a different trunk has something to set.
_DEFAULT_TRUNK = "main"
_DEFAULT_DEVELOP = "develop"


def _branch_setting(key: str, default: str, root: Path) -> str:
    config = root / _REPO_TASKS_TOML
    if not config.is_file():
        return default
    branches = _load_toml(config).get("branches")
    if not isinstance(branches, dict):
        return default
    value = cast(dict[str, object], branches).get(key)
    return value if isinstance(value, str) and value else default


def trunk_branch(root: Path = _CWD) -> str:
    """The branch releases land on and hotfixes come off — `repo-tasks.toml`'s `[branches] trunk`,
    else `main`.

    Read rather than hardcoded because a repo on `master` could not use `gitflow` at all: its tasks
    had `main` written into `_start`, `_pr_finish`, `_finalize` and the merged-PR check with no flag
    to override, so `hotfix_start` branched off a branch that does not exist there. `ci.status`,
    `trunkflow.cut` and `release.push_tag` each took a `--branch` defaulting to `main`, which worked
    but had to be typed on every single call — recorded as a per-consumer ergonomic on
    `power-user-linux-setup`, which is on `master`. Both are the same missing setting."""
    return _branch_setting("trunk", _DEFAULT_TRUNK, root)


def develop_branch(root: Path = _CWD) -> str:
    """The integration branch features come off and releases merge back into — `repo-tasks.toml`'s
    `[branches] develop`, else `develop`. Only `gitflow` uses it; `trunkflow` has no such branch by
    definition."""
    return _branch_setting("develop", _DEFAULT_DEVELOP, root)


def next_part(root: Path = _CWD) -> str:
    """The part `develop` moves on by after a release — `repo-tasks.toml`'s `[branches] next`,
    `minor` unless it says `patch`.

    A setting and not derived from the version: a repo at 0.0.x may well mean to go to 0.1.0 next.
    Unlike the branch names, a value it does not know is refused: falling back would write a minor
    onto `develop` for a typo in the one setting that exists to prevent that."""
    value = _branch_setting("next", "minor", root)
    if value not in ("minor", "patch"):
        raise Refusal(f'{_REPO_TASKS_TOML}: [branches] next must be "minor" or "patch", not {value!r}')
    return value


_TAG_PATTERN_RE = re.compile(r"[A-Za-z0-9._+/*?!\[\]-]+")
# A major from here up is a year or a date (`v2026.09.28`, `v20260928`), never a release of this scheme.
DATE_MAJOR = 1000


def not_version_tags(root: Path = _CWD) -> list[str]:
    """Shell patterns for tags that are not versions — `repo-tasks.toml`'s `[tags] not-versions`,
    empty when the file or the key is absent. For a repository that tagged by date before it took
    semantic versions: the old tags stay, and no task counts them.

    A pattern is matched on the tag's whole name, case included. One that would hide a release is
    refused, since a hidden release is a number that gets used twice. The characters allowed are
    those that fnmatch and git's `--exclude` read alike and that need no quoting on either shell."""
    data = _load_toml(root / _REPO_TASKS_TOML) if (root / _REPO_TASKS_TOML).exists() else {}
    tags = cast(dict[str, object], data.get("tags", {}))
    entries = tags.get("not-versions", [])
    patterns = cast(list[object], entries) if isinstance(entries, list) else []
    if not isinstance(entries, list) or not all(isinstance(p, str) and _TAG_PATTERN_RE.fullmatch(p) for p in patterns):
        raise Refusal(
            f"{_REPO_TASKS_TOML}: [tags] not-versions must be a list of shell patterns made of letters, digits "
            f"and . _ + / - * ? [ ] ! ({entries!r})"
        )
    found = [str(p) for p in patterns]
    for pattern in found:
        _refuse_hiding_a_release(pattern)
    return found


def _refuse_hiding_a_release(pattern: str) -> None:
    versions = (f"v{major}.{minor}.{patch}" for major in range(20) for minor in range(50) for patch in range(10))
    hidden = next((name for name in versions if fnmatchcase(name, pattern)), None)
    if hidden is None:
        return
    every = fnmatchcase("v0.0.0", pattern) and fnmatchcase(f"v{DATE_MAJOR * 2}.1.1", pattern)
    what = "every version tag" if every else f"{hidden}, a real version"
    raise Refusal(
        f"{_REPO_TASKS_TOML}: [tags] not-versions pattern {pattern!r} would hide {what} — name only the old tags, "
        'as "v20[0-9][0-9].*" does for dates'
    )


def docs_generators(root: Path = _CWD) -> list[str]:
    """Commands this repo declares for regenerating its own documentation — `repo-tasks.toml`'s
    `[docs] generators`, empty when the file or the key is absent.

    **Commands rather than task names, and the difference is the point.** A repo-tasks task cannot
    see the consumer's invoke namespace — `pre=` chains are composed in this package, and nothing
    hands it the consumer's root collection — so calling a consumer's task means running `inv` as a
    subprocess either way. Taking the whole command covers the `~/.agents/AGENTS.md` rule's "ideally invoke
    if possible" rather than only its common case, and asks nothing about whether a named task
    exists. It executes what the repo's own config says to execute, which is the trust level
    `tasks.py` already has.

    A declared generator must be **deterministic and offline**, by the same rule every gate step
    follows: it runs inside `quality.fix`, and `inv quality.precommit` is the command that has to
    work on a plane."""
    data = _load_toml(root / _REPO_TASKS_TOML) if (root / _REPO_TASKS_TOML).exists() else {}
    docs = cast(dict[str, object], data.get("docs", {}))
    return [str(command) for command in cast(list[object], docs.get("generators", []))]


def docs_pages(root: Path = _CWD) -> dict[str, str]:
    """The folders this repo's site is put together from — `repo-tasks.toml`'s `[docs.pages]`, each
    folder with the place it gets on the site (`"."` for the top), empty when the table is absent.

    For a repo whose documentation lives where it is used, as a skill's `references/`, so that the
    site shows those files and there is no second copy to keep in step."""
    data = _load_toml(root / _REPO_TASKS_TOML) if (root / _REPO_TASKS_TOML).exists() else {}
    docs = cast(dict[str, object], data.get("docs", {}))
    return {source: str(place) for source, place in cast(dict[str, object], docs.get("pages", {})).items()}


def pyright_extra_include(root: Path = _CWD) -> list[str]:
    """Top-level trees this repo asks basedpyright to check beyond the shipped `include` —
    `repo-tasks.toml`'s `[pyright] extra-include`, empty when the file or the key is absent.

    **Added to the shipped list, never replacing it**, which is what `extra-` says: the shipped
    `["src*", "tests*", "tasks*"]` is what every consumer shares, and a repo declares only what it
    has beyond that — `scaffoldapy`'s `template/`, whose literal Python basedpyright never saw. Each
    entry lands in `include` verbatim, so the shipped entries' rule applies: end it in `*`
    (`template*`), since a literal path that stops existing is a hard basedpyright error rather than
    a no-op. Settled 2026-09-26 over deriving `include` from every tracked tree, which would leave a
    deliberately untyped tree no opt-out."""
    return _pyright_setting("extra-include", root)


def pyright_unchecked(root: Path = _CWD) -> list[str]:
    """Top-level trees this repo leaves unchecked on purpose — `repo-tasks.toml`'s
    `[pyright] unchecked`, globs matched against a tracked file's first path segment.

    The opt-out `configs.check-include` needs to be right on correct input. Its first run found one:
    this repo's `plans/` holds a plan's evidence script, which is a probe rather than product code,
    is deleted when the plan retires, and would add ten basedpyright errors if it were covered. A
    tree listed here is reported as unchecked by declaration instead of failing the check."""
    return _pyright_setting("unchecked", root)


def _pyright_setting(key: str, root: Path) -> list[str]:
    data = _load_toml(root / _REPO_TASKS_TOML) if (root / _REPO_TASKS_TOML).exists() else {}
    pyright = cast(dict[str, object], data.get("pyright", {}))
    return [str(entry) for entry in cast(list[object], pyright.get(key, []))]


def mode(root: Path = _CWD) -> str:
    """How this repo is meant to consume repo-tasks: `"repo"` or `"global"`. Derived from the project,
    never declared (the user, 2026-12-21).

    A repo with a `pyproject.toml` is in **repo mode**: repo-tasks is a pinned dev dependency, in a
    venv, always — which is what removes the wrong-`PATH` fault and lets a repo carry its own task
    code. A repo with none (a JavaScript-only or docs-only one) uses the **global** tool and the
    shipped configs, because nothing there has a reason to keep a uv-managed venv around. A repo
    with both Python and JavaScript is a Python repo. A setting would only be one more thing to get
    wrong; the file either exists or it does not, and `inv doctor` says what follows from it."""
    return "repo" if (root / "pyproject.toml").is_file() else "global"


def javascript_roots(root: Path = _CWD) -> list[str]:
    """Folders this repo keeps JavaScript in — `repo-tasks.toml`'s `[javascript] roots`, relative to
    the repo root, empty when the file or the key is absent.

    **Declared, never derived.** A scan for `package.json` would find the one inside a vendored
    upstream tree, a fixture or a docs theme, and hold a repo's gate hostage to code it does not own
    — the same reason `[pyright] unchecked` is a declaration and not a guess. Each root is a folder
    with its own `package.json`, lockfile and tool config, so what a root checks stays that folder's
    business and only the discovery is shared."""
    data = _load_toml(root / _REPO_TASKS_TOML) if (root / _REPO_TASKS_TOML).exists() else {}
    javascript = cast(dict[str, object], data.get("javascript", {}))
    return [str(entry) for entry in cast(list[object], javascript.get("roots", []))]


def _javascript_list(key: str, root: Path) -> list[str]:
    """One list-of-strings key of `repo-tasks.toml`'s `[javascript]` table, empty when absent.

    A malformed value raises naming the file and the key, as `heavy_tests` does: a string where a
    list was meant would otherwise be iterated letter by letter into entries that match nothing,
    and a test step whose directories match nothing passes."""
    data = _load_toml(root / _REPO_TASKS_TOML) if (root / _REPO_TASKS_TOML).exists() else {}
    javascript = cast(dict[str, object], data.get("javascript", {}))
    entries = javascript.get(key, [])
    names = cast(list[object], entries) if isinstance(entries, list) else []
    if not isinstance(entries, list) or not all(isinstance(entry, str) and entry for entry in names):
        raise Refusal(f"{_REPO_TASKS_TOML}: [javascript] {key} must be a list of non-empty paths ({entries!r})")
    return [str(entry) for entry in names]


def javascript_test_dirs(root: Path = _CWD) -> list[str]:
    """Directories holding the fast tier of JavaScript tests — `[javascript] test-dirs`, relative to
    the repo root, empty when undeclared. **Declared and named on the command line, never found**:
    a bare `node --test` also runs `test/` folders and `test-*.js` helpers as tests, so the tier is
    exactly the directories listed. Tests are the `*.test.js` files beneath each."""
    return _javascript_list("test-dirs", root)


def javascript_integration_dirs(root: Path = _CWD) -> list[str]:
    """Directories holding the slow tier — `[javascript] integration-dirs`: tests that start a
    process, open a port or run a real program. Not in the gate; `javascript.test --tier integration`."""
    return _javascript_list("integration-dirs", root)


def javascript_test_imports(root: Path = _CWD) -> list[str]:
    """Modules Node preloads before every test file (`--import`) — `[javascript] test-import`. The
    place for a fake home directory, so no test can write into the real one."""
    return _javascript_list("test-import", root)


def javascript_versioned(root: Path = _CWD) -> list[str]:
    """JavaScript roots whose `package.json` and `package-lock.json` carry the repo's version —
    `[javascript] versioned`, a subset of `roots`. `version.bump` moves them with `pyproject.toml`
    and `uv.lock`, so one logical version has one commit and one tag."""
    return _javascript_list("versioned", root)


_ON_TIMEOUT = ("run", "fail", "wait")


def ledger_on_timeout(root: Path = _CWD) -> str:
    """What a run that never got a slot in the capacity ledger does: `repo-tasks.toml`'s `[ledger]
    on-timeout`: `"wait"` (the default: no timeout), `"run"` (go ahead and say so) or `"fail"`."""
    config = root / _REPO_TASKS_TOML
    data = _load_toml(config) if config.is_file() else dict[str, object]()
    table = data.get("ledger", dict[str, object]())
    value = cast(dict[str, object], table).get("on-timeout", "wait") if isinstance(table, dict) else table
    if value not in _ON_TIMEOUT:
        raise Refusal(f'{_REPO_TASKS_TOML}: [ledger] on-timeout must be "run", "fail" or "wait" ({value!r})')
    return str(value)


_HEAVY_KEYS = frozenset({"path", "seconds", "reason"})


def heavy_tests(root: Path = _CWD) -> list[str]:
    """Unit-test files this repo declares expensive — `repo-tasks.toml`'s `[test] heavy`, paths or
    globs relative to the repo root, empty when the file or the key is absent. An entry is a string,
    or a table with `path` and optionally `seconds` and `reason`; the pytest plugin runs the files
    with seconds first, longest first (`repo_tasks_pytest.heavy`).

    **Declared, and none by default**, which is the safe direction: a repo with no list skips
    nothing, so `test.related` selects exactly what it would without the feature. A listed test is
    left out of a related selection that only reaches it by import (heavy tests import widely, so
    that alone would run them for every change) and runs when it is the change's own area, in
    `test.related --verify`, with `--all-heavy`, and in the full gate, which never reads this key.
    Find the candidates with `pytest --durations`, not by guessing.

    A malformed value raises naming the file and the key, as `_field` does for the entries above: it
    is hand-authored, and a string where a list was meant would otherwise be iterated letter by
    letter into entries that match nothing. An entry that is well-formed and matches no file is not
    this reader's to judge — `related.resolve_heavy` says so, and `inv doctor` prints it."""
    data = _load_toml(root / _REPO_TASKS_TOML) if (root / _REPO_TASKS_TOML).exists() else {}
    test = cast(dict[str, object], data.get("test", {}))
    entries = test.get("heavy", [])
    paths = [_heavy_path(entry) for entry in cast(list[object], entries)] if isinstance(entries, list) else [None]
    if None in paths:
        raise Refusal(
            f"{_REPO_TASKS_TOML}: [test] heavy must be a list of non-empty path globs, or tables of `path`, "
            f"`seconds` and `reason` ({entries!r})"
        )
    return [path for path in paths if path is not None]


def _heavy_path(entry: object) -> str | None:
    """One heavy entry's path glob, or None where the entry is malformed."""
    table = cast(dict[str, object], entry) if isinstance(entry, dict) else {"path": entry}
    path, seconds, reason = table.get("path"), table.get("seconds", 0), table.get("reason", "")
    timed = isinstance(seconds, int | float) and not isinstance(seconds, bool) and seconds >= 0
    if isinstance(path, str) and path and timed and isinstance(reason, str) and not set(table) - _HEAVY_KEYS:
        return path
    return None


def _test_table(root: Path) -> dict[str, object]:
    data = _load_toml(root / _REPO_TASKS_TOML) if (root / _REPO_TASKS_TOML).exists() else {}
    return cast(dict[str, object], data.get("test", {}))


def _strings(value: object, key: str) -> tuple[str, ...]:
    entries = cast(list[object], value) if isinstance(value, list) else []
    if not isinstance(value, list) or not all(isinstance(entry, str) and entry for entry in entries):
        raise Refusal(f"{_REPO_TASKS_TOML}: {key} must be a list of non-empty strings ({value!r})")
    return tuple(str(entry) for entry in entries)


def _count(value: object, key: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise Refusal(f"{_REPO_TASKS_TOML}: {key} must be a whole number, 0 or more ({value!r})")
    return value


def _coupling(value: object) -> Coupling:
    entry = cast(dict[str, object], value) if isinstance(value, dict) else {}
    changed, why = entry.get("changed"), entry.get("why")
    listed = isinstance(changed, list) and bool(cast(list[object], changed))
    if not (((isinstance(changed, str) and changed) or listed) and isinstance(why, str) and why):
        raise Refusal(f"{_REPO_TASKS_TOML}: each [[test.couplings]] needs `changed`, `tests` and `why` ({value!r})")
    paths = changed if isinstance(changed, str) else _strings(cast(object, changed), "[[test.couplings]] changed")
    return Coupling(paths, _strings(entry.get("tests"), "[[test.couplings]] tests"), why)


_TEST_KEYS = frozenset(
    {
        "heavy",
        "scope",
        "tiers",
        "couplings",
        "smoke",
        "full-run-only",
        "hub",
        "depth",
        "wide-cause",
        "slowest",
        "mentioned",
        "not-ids",
        # Read by the pytest plugin (`repo_tasks_pytest.full_speed`); checked here, not used.
        "full-speed",
    }
)


def selection_rules(root: Path = _CWD) -> Rules:
    """What this repo declares about selecting its tests — `repo-tasks.toml`'s `[test]` table, apart
    from `heavy` (`heavy_tests`). Every key is empty when absent, and an empty one changes nothing.

    A value of the wrong shape raises naming the file and the key. A key nothing reads is kept in
    `Rules.unknown` for the task to print: a misspelt one would otherwise read as a declaration."""
    test = _test_table(root)
    scope = test.get("scope")
    if scope is not None and scope not in SCOPES:
        raise Refusal(f"{_REPO_TASKS_TOML}: [test] scope must be one of {', '.join(SCOPES)} ({scope!r})")
    if not isinstance(speed := test.get("full-speed", False), bool):
        raise Refusal(f"{_REPO_TASKS_TOML}: [test] full-speed must be true or false ({speed!r})")
    couplings = test.get("couplings", [])
    if not isinstance(couplings, list):
        raise Refusal(f"{_REPO_TASKS_TOML}: [[test.couplings]] must be an array of tables ({couplings!r})")
    depth = test.get("depth", {})
    if not isinstance(depth, dict):
        raise Refusal(f"{_REPO_TASKS_TOML}: [test.depth] must be a table of folder = hops ({depth!r})")
    return Rules(
        scope=cast("str | None", scope),
        tiers=_strings(test.get("tiers", []), "[test] tiers"),
        couplings=tuple(_coupling(entry) for entry in cast(list[object], couplings)),
        smoke=_strings(test.get("smoke", []), "[test] smoke"),
        full_run_only=_strings(test.get("full-run-only", []), "[test] full-run-only"),
        hub=_count(test.get("hub", 0), "[test] hub"),
        depth={tier: _count(hops, "[test.depth]") for tier, hops in cast(dict[str, object], depth).items()},
        wide_cause=_count(test.get("wide-cause", 0), "[test] wide-cause"),
        mentioned=_strings(test.get("mentioned", []), "[test] mentioned"),
        not_ids=_strings(test.get("not-ids", []), "[test] not-ids"),
        unknown=tuple(sorted(set(test) - _TEST_KEYS)),
    )


def security_caller_declined(root: Path = _CWD) -> str | None:
    """Why this repo calls no shared security workflow on purpose — `repo-tasks.toml`'s
    `[security] caller = false` and its `reason` — or None where it has not declined one.

    An empty string means declined with no reason given, which `consumers.diff` still reports:
    the reason is the whole value of the declaration. Without it the next sweep sees an opt-out and
    no way to tell a settled question from a forgotten one, which is the state the key exists to
    end — until 2026-09-29 a consumer that had decided against the caller (agent-skills, whose lock
    ships nothing to anyone) was reported as missing one on every run, and only its own plan said
    why. Same shape as `[pyright] unchecked`: a deliberate gap is reported as deliberate rather than
    as drift."""
    data = _load_toml(root / _REPO_TASKS_TOML) if (root / _REPO_TASKS_TOML).exists() else {}
    security = cast(dict[str, object], data.get("security", {}))
    if security.get("caller", True) is not False:
        return None
    reason = security.get("reason")
    return reason.strip() if isinstance(reason, str) else ""


def locked_dev_packages(root: Path = _CWD) -> set[str]:
    """The names of the packages `uv.lock` installs for working on this project: what each project
    in it depends on, with the dependency groups a plain `uv sync` installs, followed through. Empty
    without a lock.

    Not "every package in the lock": the lock also resolves the extras and the groups nobody asked
    for, and a plugin that only one of those pulls in is absent from the venv the gate runs in.
    Markers are ignored, so a platform-only dependency counts everywhere."""
    lock = root / "uv.lock"
    if not lock.exists():
        return set()
    packages: dict[str, list[dict[str, object]]] = {}
    for entry in cast(list[dict[str, object]], _load_toml(lock).get("package", [])):
        packages.setdefault(str(entry["name"]), []).append(entry)

    groups = _default_groups(root)
    pending = [wanted for entries in packages.values() for entry in entries for wanted in _own_needs(entry, groups)]
    seen: set[tuple[str, str | None]] = set()
    while pending:
        item = pending.pop()
        if item in seen:
            continue
        seen.add(item)
        name, extra = item
        for entry in packages.get(name, []):
            if extra is None:
                pending.extend(_wanted(entry.get("dependencies")))
            else:
                pending.extend(_wanted(cast(dict[str, object], entry.get("optional-dependencies", {})).get(extra)))
    return {name for name, _extra in seen}


def _wanted(dependencies: object) -> list[tuple[str, str | None]]:
    """A lock's dependency list as (package, extra of it) pairs, None for the package's own list."""
    wanted: list[tuple[str, str | None]] = []
    for dependency in cast(list[dict[str, object]], dependencies or []):
        name = str(dependency["name"])
        wanted.append((name, None))
        wanted.extend((name, extra) for extra in cast(list[str], dependency.get("extra", [])))
    return wanted


def _default_groups(root: Path) -> set[str] | None:
    """The dependency groups `uv sync` installs unasked, from `[tool.uv] default-groups`: `dev` when
    it says nothing, and None for `"all"`."""
    pyproject = root / "pyproject.toml"
    data = _load_toml(pyproject) if pyproject.exists() else {}
    uv = cast(dict[str, object], cast(dict[str, object], data.get("tool", {})).get("uv", {}))
    named = uv.get("default-groups", ["dev"])
    return None if named == "all" else set(cast(list[str], named))


def _own_needs(entry: dict[str, object], groups: set[str] | None) -> list[tuple[str, str | None]]:
    """What a lock entry needs for development if it is a project of this repo, else nothing."""
    source = cast(dict[str, str], entry.get("source", {}))
    if "editable" not in source and "virtual" not in source:
        return []
    needs = _wanted(entry.get("dependencies"))
    for name, group in cast(dict[str, object], entry.get("dev-dependencies", {})).items():
        if groups is None or name in groups:
            needs.extend(_wanted(group))
    return needs


def python_floor(root: Path = _CWD) -> str | None:
    """The `major.minor` a project declares as its lowest supported Python, or None when it declares
    no `requires-python` at all.

    One reader, because three things now target the same declaration and must not disagree about
    what it says: the `pythonVersion` `configs.pull` derives into a consumer's pyrightconfig.json,
    the interpreter `venv.recreate` builds against, and ruff's own inference (which reads
    `requires-python` directly and needs nothing from here). A project's declared floor is a project
    fact, so it lives with the rest of discovery rather than in whichever module needed it first."""
    pyproject = root / "pyproject.toml"
    if not pyproject.exists():
        return None
    project = cast(dict[str, object], _load_toml(pyproject).get("project", {}))
    spec = project.get("requires-python")
    if not isinstance(spec, str):
        return None
    # `>=3.11`, `>=3.11.0`, `~=3.11`, `>=3.11,<4` — the floor is the first lower bound whichever
    # operator states it. An upper bound alone (`<4`) declares no floor and is correctly no match.
    match = re.search(r"(?:>=|~=|==)\s*(\d+\.\d+)", spec)
    return match.group(1) if match else None


def _project_at(path: Path, data: dict[str, object]) -> PythonProject | None:
    """One `[project]` table as a PythonProject, or None for a table-less pyproject.toml — a
    workspace root that only groups members (uv's "virtual" root) legitimately has none.

    A table that is present but missing `name` or `version` raises, naming the file and the key. It
    raised before too — with a bare `KeyError: 'version'` out of a dict subscript, which says
    nothing about which of a workspace's pyproject.toml files it came from. The realistic cause is
    `dynamic = ["version"]` (hatch-vcs, setuptools-scm): this package's whole version model is a
    static field that `version.bump` rewrites in place, so a project deriving its version from git
    is not something discovery can answer for, and saying so beats a KeyError."""
    project = cast(dict[str, str] | None, data.get("project"))
    if project is None:
        return None
    missing = [key for key in ("name", "version") if key not in project]
    if missing:
        raise Refusal(
            f"{(path / 'pyproject.toml').as_posix()}: [project] declares no {' or '.join(missing)}"
            + (
                ' — a version derived at build time (dynamic = ["version"]) is not supported: '
                "repo-tasks reads and rewrites a static field"
                if "version" in missing
                else ""
            )
        )
    return PythonProject(name=project["name"], path=path, version=project["version"])


def _workspace_member_dirs(data: dict[str, object]) -> list[Path]:
    """Every directory matched by `[tool.uv.workspace].members` and not by its `exclude` — uv's
    own two globs, both relative to the workspace root. Sorted so the resolved project order is
    stable across filesystems, which matters because callers index `[0]`."""
    tool = cast(dict[str, object], data.get("tool", {}))
    uv = cast(dict[str, object], tool.get("uv", {}))
    workspace = cast(dict[str, list[str]] | None, uv.get("workspace"))
    if workspace is None:
        return []

    root = Path()
    included = {d for pattern in workspace.get("members", []) for d in root.glob(pattern) if d.is_dir()}
    excluded = {d for pattern in workspace.get("exclude", []) for d in root.glob(pattern)}
    return sorted(included - excluded)


def discover_python_projects(c: Context) -> list[PythonProject]:
    """Resolve every python project in the consumer repo, the root's own first. `c` is unused —
    kept in the signature for symmetry with the other two discover functions.

    No `[tool.uv.workspace]` in the root pyproject.toml means the repo root's own `[project]`
    table is the one implicit project (Phase 1, still the common case and still zero-config).
    With one, each `members` glob's own pyproject.toml resolves into its own PythonProject too
    — `uv`'s workspace table is the source of truth, never a parallel manifest of our own.

    Root-first ordering is load-bearing: `dist.py` and `version.py` treat `[0]` as "the repo's
    own project" when no `--project`/`--group` narrows it down, so adding a workspace member must
    never change what a no-flag invocation acts on.

    No `pyproject.toml` at all is an empty list, not an error — a Dockerfile-only or
    quality-gates-only repo is a normal state, and each caller decides what absence means for it
    (`dist.*` no-op, `version.*` raise, `discover_docker_images` falls back to the directory name).
    """
    root_pyproject = Path("pyproject.toml")
    if not root_pyproject.exists():
        return []
    root_data = _load_toml(root_pyproject)
    root = _project_at(Path(), root_data)
    projects = [root] if root is not None else []

    for member_dir in _workspace_member_dirs(root_data):
        member_pyproject = member_dir / "pyproject.toml"
        if not member_pyproject.exists():
            continue
        member = _project_at(member_dir, _load_toml(member_pyproject))
        if member is not None:
            projects.append(member)
    return projects


def _load_repo_tasks_toml() -> dict[str, object]:
    if not _REPO_TASKS_TOML.exists():
        return {}
    return _load_toml(_REPO_TASKS_TOML)


def _field(entry: dict[str, str], key: str, table: str) -> str:
    """One required key of a `repo-tasks.toml` entry, or a message naming the file, the table and
    the key. `repo-tasks.toml` is hand-authored, so a missing key is an ordinary typo — and a bare
    `KeyError: 'dockerfile'` names neither the file it came from nor which of several entries."""
    value = entry.get(key)
    if value is None:
        raise Refusal(f"{_REPO_TASKS_TOML}: a [[{table}]] entry declares no {key} ({entry!r})")
    return value


def discover_docker_images(c: Context) -> list[DockerImage]:
    """Resolve every docker image this repo builds.

    Explicit config (`repo-tasks.toml`'s `[[docker]]` entries) always wins when present. With no
    config at all — the common single-image case — a `Dockerfile` at the repo root is treated as
    one implicit image, the same zero-config ergonomics as `discover_python_projects`'s Phase 1
    fallback: named after the repo's python project (so it shares that project's version group for
    free), or the repo directory's own name if there isn't one. `image` defaults to that same name
    — a local-only placeholder good enough for `docker build`/local testing; a real
    registry-qualified name needs an explicit `[[docker]]` entry.
    """
    data = _load_repo_tasks_toml()
    entries = cast(list[dict[str, str]], data.get("docker", []))
    if entries:
        return [
            DockerImage(
                name=_field(entry, "name", "docker"),
                path=Path(_field(entry, "path", "docker")),
                dockerfile=Path(_field(entry, "dockerfile", "docker")),
                image=_field(entry, "image", "docker"),
                group=entry.get("group", _field(entry, "name", "docker")),
            )
            for entry in entries
        ]

    dockerfile = Path("Dockerfile")
    if not dockerfile.exists():
        return []
    python_projects = discover_python_projects(c)
    name = python_projects[0].name if python_projects else Path.cwd().name
    return [DockerImage(name=name, path=Path(), dockerfile=dockerfile, image=name, group=name)]


def discover_helm_charts(c: Context) -> list[HelmChart]:
    """Resolve every helm chart this repo ships — `repo-tasks.toml`'s `[[helm]]` entries only,
    an empty list otherwise. No zero-config fallback, unlike `discover_docker_images`: a chart
    has no single canonical root location the way a `Dockerfile` does, and a pushable chart needs
    a registry only explicit config can supply. `registry` is optional in the entry (lint/package
    don't need one); `helm.push` is the task that insists on it.

    `c` is unused, for the same reason `discover_python_projects` says it is: all three discover
    functions take one so a caller never has to remember which of them reads a file and which asks
    git. Only `discover_docker_images` passes it anywhere today, and only to the one above."""
    data = _load_repo_tasks_toml()
    entries = cast(list[dict[str, str]], data.get("helm", []))
    return [
        HelmChart(
            name=_field(entry, "name", "helm"),
            path=Path(_field(entry, "path", "helm")),
            registry=entry.get("registry"),
            group=entry.get("group", _field(entry, "name", "helm")),
        )
        for entry in entries
    ]


def _main_checkout() -> Path:
    """The main checkout of the repository this runs in. A linked worktree's `.git` is a file naming
    `<main>/.git/worktrees/<name>`, and its parent directory holds other worktrees, not the siblings."""
    here = Path.cwd()
    pointer = here / ".git"
    if pointer.is_file():
        gitdir = Path(os.path.normpath(here / pointer.read_text(encoding="utf-8").removeprefix("gitdir:").strip()))
        if gitdir.parent.name == "worktrees":
            return gitdir.parents[2]
    return here


def projects_root() -> Path:
    """Where this repo's sibling checkouts live — `$REPO_TASKS_PROJECTS_ROOT`, else the parent of
    the main checkout of the repo this is running in.

    Machine-local by nature, which is exactly why it is *not* in `repo-tasks.toml`, and it needs no
    configuration where the repositories are cloned side by side."""
    override = os.environ.get("REPO_TASKS_PROJECTS_ROOT")
    return Path(override).expanduser() if override else _main_checkout().parent


# Where a clone says it uses this package. The last three are for one that installs it as a global
# tool and so declares nothing: its bootstrap script or its tasks still name it.
_CONSUMER_SIGNS = ("pyproject.toml", "uv.lock", "bootstrap-repo-tasks.sh", "tasks.py", "tasks/__init__.py")
_NAMES_THE_PACKAGE = re.compile(r"repo[-_]tasks")


def _uses_this_package(clone: Path) -> bool:
    # A `.git` directory, so that a worktree kept beside the clones is not measured a second time.
    if not (clone / ".git").is_dir():
        return False
    texts = {
        sign: path.read_text(encoding="utf-8", errors="replace")
        for sign in _CONSUMER_SIGNS
        if (path := clone / sign).is_file()
    }
    if re.search(r'(?m)^name\s*=\s*"repo-tasks"', texts.get("pyproject.toml", "")):
        return False  # another clone of this package itself
    return any(_NAMES_THE_PACKAGE.search(text) for text in texts.values())


def discover_consumers() -> list[Consumer]:
    """Every consumer of this package: `repo-tasks.toml`'s `[[consumer]]` entries, then each other
    clone under `projects_root()` that names the package. Empty in any repo that declares no entry,
    which is every repo but this one.

    `path` is optional per entry and defaults to `projects_root() / name`; give it only for a
    checkout that does not sit beside the others, where it is taken as absolute if it is and
    relative to the root otherwise.

    Both, because each misses what the other catches: a declared repo with no checkout is reported
    as missing, and a clone nobody declared is measured from its first day, which also keeps a
    private repository's name out of this public one."""
    entries = cast(list[dict[str, str]], _load_repo_tasks_toml().get("consumer", []))
    root = projects_root()
    consumers: list[Consumer] = []
    for entry in entries:
        name = _field(entry, "name", "consumer")
        declared = entry.get("path")
        path = root / name if declared is None else Path(declared).expanduser()
        consumers.append(Consumer(name=name, path=path if path.is_absolute() else root / path))
    if not consumers or not root.is_dir():
        return consumers
    declared_names = {consumer.name for consumer in consumers}
    declared_paths = {consumer.path for consumer in consumers} | {_main_checkout()}
    return consumers + [
        Consumer(name=clone.name, path=clone)
        for clone in sorted(root.iterdir())
        if clone.name not in declared_names and clone not in declared_paths and _uses_this_package(clone)
    ]
