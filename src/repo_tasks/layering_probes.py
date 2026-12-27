"""What `inv doctor` asks each layered tool: does it load its base?

Not whether `.repo-tasks/ruff-base.toml` exists, and not whether `ruff.toml` says `extend`. Both can be
true while the tool reads neither, and three such cases were measured on 2026-12-21 (the probes are
described in `contributing/config-layering.md`):

1. A child holding only `extends` analysed **zero files** and exited 0 (basedpyright, the case that
   decided pyrefly's base carries no `project-includes`). For pyrefly the same shape is a hard error,
   `No Python files matched pattern`, and `pyrefly dump-config` surfaces it without checking anything.
2. A Biome base whose `files.includes` was written for its own directory (`../src/**`) matched
   nothing — Biome resolves `includes` against the repo root — so `biome check` said `Checked 1 file`,
   exited 0, and a broken `src/f.js` went unseen. The shipped base carries no `includes`, a unit test
   keeps it so, and the probe asks Biome about one source file of the root by name, which comes back
   `Checked 0 files` when it is ignored.
3. A path written for the repo root inside a base that is read from `.repo-tasks/` — ruff's
   `per-file-ignores "tests/*"`, pyrefly's `[[sub-config]] matches = "tests/**"` — never matches and is
   not an error. Neither shipped base has a ruff one today; pyrefly's tests tier is checked here.

So each probe asks the tool for the settings it *resolved* and looks for ones only the base can have
supplied. A setting the repo's own file also sets is skipped, since the report could not tell the two
apart; if every one is skipped, the exit code alone said the base was found.

Read-only and offline. dprint is the one that could reach for the network, on a machine that has never
run it (its plugins are remote `.wasm`); see `_dprint`."""

import json
import os
import re
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from invoke import Context

from .layering import BIOME, DPRINT, PYREFLY, RUFF, Layer, active_layers, extends_base, parse_config, root_files

_MISSING = object()


@dataclass(frozen=True)
class Probe:
    """One answer, in the shape `inv doctor` prints: how it is, and what to run when it is not fine."""

    level: str  # "ok", "warn" or "fail"
    what: str
    fix: str | None = None


@dataclass(frozen=True)
class _Sentinel:
    """A setting the base sets, and how to see in the tool's own report that it applied."""

    path: tuple[str, ...]
    """Where the setting is in a config file, to know whether the repo's own file sets it too."""
    holds: Callable[[str], bool]
    meaning: str


@dataclass(frozen=True)
class _Ran:
    exited: int
    out: str
    err: str


def _run(c: Context, command: str, *, cwd: Path | None = None, env: dict[str, str] | None = None) -> _Ran:
    with c.cd(str(cwd)) if cwd is not None else nullcontext():
        result = c.run(command, hide=True, warn=True, in_stream=False, env=env or {})
    return _Ran(result.exited, result.stdout, result.stderr)


def _first_line(*texts: str) -> str:
    """The first line of output worth quoting: not blank, and not a log prefix such as pyrefly's `INFO`."""
    for text in texts:
        for line in text.splitlines():
            if line.strip() and not line.lstrip().startswith("INFO"):
                return line.strip()[:200]
    return "no message"


def _lookup(data: dict[str, object], path: tuple[str, ...]) -> object:
    node: object = data
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return _MISSING
        node = node[key]  # pyright: ignore[reportUnknownVariableType]
    return node


def _judge(layer: Layer, root_file: Path, ran: _Ran, sentinels: list[_Sentinel], report: str | None = None) -> Probe:
    """Turn a tool's resolved-settings report into one finding."""
    where = f"{root_file.as_posix()} -> {layer.base_path}"
    if ran.exited != 0:
        return Probe(
            "fail",
            f"{layer.tool} cannot load its config ({where}): {_first_line(ran.err, ran.out)}",
            "inv configs.pull, then inv doctor; the path in the extends line is relative to the file that holds it",
        )
    mine = parse_config(layer, root_file.read_text(encoding="utf-8")) or {}
    text = ran.out if report is None else report
    checked = [s for s in sentinels if _lookup(mine, s.path) is _MISSING]
    unmet = [s.meaning for s in checked if not s.holds(text)]
    if unmet:
        return Probe(
            "fail",
            f"{layer.tool} reads {root_file.as_posix()} but not what {layer.base_path} sets: {'; '.join(unmet)}",
            f"check the extends line in {root_file.as_posix()}; `inv configs.pull` writes {layer.base_path}",
        )
    if not checked:
        return Probe(
            "ok",
            f"{layer.tool} loads {layer.base_path} (each setting checked is set by {root_file.as_posix()} too)",
        )
    return Probe("ok", f"{layer.tool} loads {layer.base_path} (resolved: {'; '.join(s.meaning for s in checked)})")


def _ruff(c: Context, root_file: Path) -> Probe:
    """`ruff check --show-settings <file>` prints what ruff resolved for that file.

    Measured 2026-12-21 on ruff 0.16.3: with the base loaded the report says `linter.line_length = 120`
    and lists the base's `banned-api` entries; with the extend line missing or pointing nowhere ruff
    stops with exit 2 ("Failed to load extended configuration"), so the exit code is the other half.
    The target is the config file itself because it exists whenever this runs — a missing path is
    exit 2, and `--stdin-filename` is refused with `--show-settings`."""
    sentinels = [
        _Sentinel(
            ("line-length",),
            lambda t: re.search(r"^linter\.line_length = 120$", t, re.MULTILINE) is not None,
            "line-length = 120",
        ),
        _Sentinel(
            ("lint", "isort", "section-order"),
            lambda t: (
                re.search(r"^linter\.isort\.section_order = \[\s+known \{ type = future \}", t, re.MULTILINE)
                is not None
            ),
            "the isort section order",
        ),
        _Sentinel(
            ("lint", "flake8-tidy-imports", "banned-api"),
            lambda t: re.search(r"^\s+sys\.path = ", t, re.MULTILINE) is not None,
            "the banned-api table",
        ),
    ]
    probe = _judge(RUFF, root_file, _run(c, f"ruff check --show-settings {root_file.as_posix()}"), sentinels)
    dropped = _dropped_bans(root_file) if probe.level == "ok" else []
    if not dropped:
        return probe
    return Probe(
        "warn",
        f"{root_file.as_posix()} replaces the banned-api table of {RUFF.base_path} and leaves out:"
        f" {', '.join(dropped)}",
        f"restate those entries in {root_file.as_posix()}, or leave them out on purpose",
    )


def _dropped_bans(root_file: Path) -> list[str]:
    """The base's `banned-api` entries a repo's own table does not restate. `extend` replaces that table
    whole, so one added ban silently lifts every shipped one."""
    table = ("lint", "flake8-tidy-imports", "banned-api")
    mine = _lookup(parse_config(RUFF, root_file.read_text(encoding="utf-8")) or {}, table)
    if not isinstance(mine, dict):
        return []
    base = _lookup(parse_config(RUFF, Path(RUFF.base_path).read_text(encoding="utf-8")) or {}, table)
    if not isinstance(base, dict):
        return []
    return sorted(set(cast(dict[str, object], base)) - set(cast(dict[str, object], mine)))


# `dprint output-resolved-config` resolves the plugins, which are remote and fetched into a cache on the
# first run on a machine. A proxy nothing listens on keeps this check offline whatever the cache holds:
# measured 2026-12-21 on dprint 0.56.1, a warm cache answers without touching the network and a cold one
# fails in under a second with "Error resolving plugin", where it would otherwise download them.
_NO_NETWORK = {"HTTPS_PROXY": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9"}


def _dprint(c: Context, root_file: Path) -> Probe:
    """`dprint output-resolved-config` prints the merged plugin settings as JSON.

    Measured 2026-12-21: with the base loaded the report carries the base's `markdown.textWrap =
    "always"` and a section for every plugin the base lists; a missing base is exit 11 ("Error
    canonicalizing path"). `excludes` and `plugins` are not in the report, which is why the settings
    that stand for them here are the plugin sections."""
    ran = _run(c, "dprint output-resolved-config --config-discovery=ignore-descendants", env=_NO_NETWORK)
    if ran.exited != 0 and re.search(r"Error (resolving plugin|downloading)", ran.err + ran.out):
        return Probe(
            "warn",
            f"dprint's plugins are not cached yet, so {DPRINT.base_path} was not verified (this check stays offline)",
            "inv quality.format-check once with a network, then inv doctor",
        )

    def setting(*path: str) -> object:
        try:
            return _lookup(json.loads(ran.out), path)
        except ValueError:
            return _MISSING

    sentinels = [
        _Sentinel(
            ("markdown", "textWrap"),
            lambda _t: setting("markdown", "textWrap") == "always",
            'markdown.textWrap = "always"',
        ),
        _Sentinel(
            ("markdown", "lineWidth"), lambda _t: setting("markdown", "lineWidth") == 100, "markdown.lineWidth = 100"
        ),
        _Sentinel(("plugins",), lambda _t: setting("toml") is not _MISSING, "the plugins it lists"),
    ]
    return _judge(DPRINT, root_file, ran, sentinels)


def _pyrefly(c: Context, root_file: Path) -> Probe:
    """`pyrefly dump-config --full` prints the resolved settings, `[[sub-config]]` included.

    Measured 2026-12-21 on pyrefly 1.5.3. The tests tier is the one a base can carry silently wrong: its
    `matches` resolves against the base's own directory, so `tests/**` written there became
    `.repo-tasks/tests/**` and never applied, while `../tests/**` prints as `<repo>\\tests\\**\\*`. So the
    report is read for where it points. A child whose `project-includes` match nothing is not silent
    here: `dump-config` exits 1 with "No Python files matched pattern", where basedpyright reported
    `0 errors` and exit 0 for the same shape."""

    def tests_tier_applies(report: str) -> bool:
        matches = re.findall(r"""^\s*matches = ['"]([^'"\n]+)['"]""", report, re.MULTILINE)
        return any(re.search(r"[\\/]tests[\\/]", m) and ".repo-tasks" not in m for m in matches)

    sentinels = [
        _Sentinel(
            ("preset",),
            lambda t: re.search(r'^\s*preset = "strict"$', t, re.MULTILINE) is not None,
            'preset = "strict"',
        ),
        _Sentinel(
            ("sub-config",),
            tests_tier_applies,
            "the tests tier ([[sub-config]] matching <repo>/tests, not .repo-tasks/tests)",
        ),
    ]
    return _judge(PYREFLY, root_file, _run(c, "pyrefly --color never dump-config --full --max-files 1"), sentinels)


_SOURCE_SUFFIXES = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx")


def _first_source(root: Path) -> str | None:
    """A JavaScript or TypeScript file under `root`, as a path relative to it, skipping `node_modules` and
    dot directories — or None where there is none to ask Biome about."""
    for folder, subfolders, names in os.walk(root):
        subfolders[:] = sorted(name for name in subfolders if name != "node_modules" and not name.startswith("."))
        for name in sorted(names):
            if name.endswith(_SOURCE_SUFFIXES):
                return (Path(folder) / name).relative_to(root).as_posix()
    return None


def _biome(c: Context, root_file: Path) -> list[Probe]:
    """`biome rage --formatter` prints the resolved formatter settings, and a failed load as a line
    (`Status: Failed to load`) with exit 0, so the status line is parsed and not the exit code.

    Measured 2026-12-21 on Biome 2.6.11: with the base loaded, `Line width: 120`, `Indent style: Space`
    and `Quote style: Double Quotes`; with the extends path wrong, `Failed to load`. The second probe is
    one source file asked of `biome check` by name: where `includes` matched nothing, Biome still checked
    its own `biome.json` (`Checked 1 file`, with a broken `src/f.js` unseen), so a count for the root
    cannot tell, and a named file that is ignored comes back as `Checked 0 files`. The diagnostics
    themselves are the gate's, so `--max-diagnostics=0` and the exit code is ignored."""
    root = root_file.parent
    tools = "npx --no-install biome"
    rage = _run(c, f"{tools} rage --formatter", cwd=root)
    status = re.search(r"^\s*Status:\s+(.*)$", rage.out, re.MULTILINE)
    if rage.exited != 0 or status is None or "Loaded" not in status.group(1):
        error = re.search(r"^\s*Error:\s+(.*)$", rage.out, re.MULTILINE)
        detail = error.group(1) if error else (status.group(1) if status else _first_line(rage.err, rage.out))
        return [
            Probe(
                "fail",
                f"biome cannot load its config ({root_file.as_posix()} -> {BIOME.base_path}): {detail}",
                "inv configs.pull, then inv doctor; the path in the extends line is relative to the file that holds it",
            )
        ]
    sentinels = [
        _Sentinel(
            ("formatter", "lineWidth"),
            lambda t: re.search(r"^\s*Line width:\s+120\s*$", t, re.MULTILINE) is not None,
            "Line width 120",
        ),
        _Sentinel(
            ("formatter", "indentStyle"),
            lambda t: re.search(r"^\s*Indent style:\s+Space\s*$", t, re.MULTILINE) is not None,
            "Indent style Space",
        ),
        _Sentinel(
            ("javascript", "formatter", "quoteStyle"),
            lambda t: re.search(r"^\s*Quote style:\s+Double Quotes\s*$", t, re.MULTILINE) is not None,
            "Quote style Double Quotes",
        ),
    ]
    probes = [_judge(BIOME, root_file, rage, sentinels)]
    sample = _first_source(root)
    if sample is None:
        return probes
    counted = _run(c, f"{tools} check --max-diagnostics=0 --colors=off {sample}", cwd=root)
    files = re.search(r"Checked (\d+) files?", counted.out + counted.err)
    if files is not None and int(files.group(1)) == 0:
        probes.append(
            Probe(
                "fail",
                f"biome ignores {(root / sample).as_posix()}, a source file in its own root, so the gate passes on it",
                f"look for a `files.includes` in {root_file.as_posix()} that matches nothing under {root.as_posix()}",
            )
        )
    return probes


_PROBES: dict[str, Callable[[Context, Path], Probe]] = {
    RUFF.tool: _ruff,
    DPRINT.tool: _dprint,
    PYREFLY.tool: _pyrefly,
}


def layering_probes(c: Context, which: Callable[[str], str | None]) -> list[Probe]:
    """One finding per layered tool whose repo-owned file extends its base: the tool's own report of
    what it loaded. A file that does not extend is `inactive_layering`'s, an absent one is a stub a pull
    writes, and a tool not on PATH is said once and not run. `which` is `shutil.which`, passed in so
    the caller's tests can stand in a PATH."""
    probes: list[Probe] = []
    for layer in active_layers():
        for root_file in root_files(layer):
            if not root_file.is_file() or not extends_base(layer, root_file):
                continue
            if not Path(layer.base_path).is_file():
                probes.append(
                    Probe(
                        "fail",
                        f"{layer.base_path} is missing, so {root_file.as_posix()} extends nothing",
                        "inv configs.pull",
                    )
                )
                continue
            if layer is BIOME:
                if (root_file.parent / "node_modules" / ".bin").is_dir() and which("npx") is not None:
                    probes.extend(_biome(c, root_file))
                continue
            if which(layer.tool) is None:
                probes.append(
                    Probe(
                        "warn", f"{layer.tool} is not on PATH, so {layer.base_path} was not verified", "inv venv.sync"
                    )
                )
                continue
            probes.append(_PROBES[layer.tool](c, root_file))
    return probes
