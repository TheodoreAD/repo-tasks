"""Tests for repo_tasks.quality: asserts the exact command string each task
builds via invoke's MockContext, plus dedicated coverage for _sh_files — the
one piece of real logic, and what makes the mandatory `check`/`fix` composite
safe to run unconditionally on a repo with no shell scripts.

The command-string tests run against the real `shutil.which`, so they also assert that this repo's
own environment has every gate binary — which is the preflight's whole premise. The preflight's own
behaviour is covered in test_configs.py, where it lives; the tests here pin the wiring."""

import shutil
from collections.abc import Callable, Sequence

import pytest
from invoke import Context, Exit, MockContext, Result, Task

import repo_tasks
from repo_tasks import deps, docs, quality, runner, testing

# Every gate step under test here takes only the Context, so one alias covers the parametrized
# cases below — `Task` is generic over its body's signature in invoke-stubs. A plain assignment,
# not a `type` statement: this package supports 3.11, where that syntax does not exist.
GateStep = Task[Callable[[Context], None]]

_WORKFLOW_LISTING = (
    'git ls-files --cached --others --exclude-standard -- ".github/workflows/*.yml" ".github/workflows/*.yaml"'
)

_DOCKERFILE_LISTING = 'git ls-files --cached --others --exclude-standard -- "Dockerfile" "*/Dockerfile" "*.Dockerfile"'


def test_lint_check(c):
    quality.lint_check.body(c)
    c.run.assert_called_once_with("ruff check .", echo=True)


def test_lint_apply(c):
    quality.lint_apply.body(c)
    c.run.assert_called_once_with("ruff check --fix .", echo=True)


def test_format_check(c):
    quality.format_check.body(c)
    assert c.run.call_args_list == [
        (("ruff format --check .",), {"echo": True}),
        (("dprint check --config-discovery=ignore-descendants",), {"echo": True}),
    ]


def test_format_apply(c):
    quality.format_apply.body(c)
    assert c.run.call_args_list == [
        (("ruff format .",), {"echo": True}),
        (("dprint fmt --config-discovery=ignore-descendants",), {"echo": True}),
    ]


def test_type_check(c, tmp_cwd):
    quality.type_check.body(c)
    c.run.assert_called_once_with("basedpyright", echo=True)


def test_type_check_forwards_an_explicit_python_version(c, tmp_cwd):
    # The matrix escape hatch: pyrightconfig.json's derived `pythonVersion` is what an editor and CI
    # normally agree on, and this overrides it for one run. Verified against basedpyright 1.39.10
    # that the flag beats the config file rather than only filling in for an absent value.
    quality.type_check.body(c, python_version="3.13")
    c.run.assert_called_once_with("basedpyright --pythonversion 3.13", echo=True)


def test_sh_files_empty():
    c = MockContext(run=Result(stdout="", exited=0))
    assert quality._sh_files(c) == []  # testing the one piece of real logic directly


def test_sh_files_nonempty():
    c = MockContext(run=Result(stdout="./a.sh ./b.sh\n", exited=0))
    assert quality._sh_files(c) == ["./a.sh", "./b.sh"]


def test_sh_files_command_failure_treated_as_empty():
    c = MockContext(run=Result(exited=1))
    assert quality._sh_files(c) == []


def test_shell_check_noop_when_no_sh_files():
    c = MockContext(run=Result(stdout="", exited=0))
    quality.shell_check.body(c)
    c.run.assert_called_once_with('git ls-files --cached --others --exclude-standard -- "*.sh"', hide=True, warn=True)


def test_shell_check_runs_shellcheck_when_files_found():
    c = MockContext(
        run={
            'git ls-files --cached --others --exclude-standard -- "*.sh"': Result(stdout="./a.sh\n", exited=0),
            "shellcheck ./a.sh": Result(exited=0),
        }
    )
    quality.shell_check.body(c)
    assert c.run.call_args_list[-1] == (
        ("shellcheck ./a.sh",),
        {"echo": True},
    )


def test_workflow_check_noop_when_no_workflow_files():
    c = MockContext(run=Result(stdout="", exited=0))
    quality.workflow_check.body(c)
    # The listing itself is an internal query, not a gate step: hidden, unechoed, and unreported.
    c.run.assert_called_once_with(_WORKFLOW_LISTING, hide=True, warn=True)


def test_workflow_check_runs_both_linters_when_files_found():
    c = MockContext(
        run={
            _WORKFLOW_LISTING: Result(stdout=".github/workflows/ci.yml\n", exited=0),
            "actionlint .github/workflows/ci.yml": Result(exited=0),
            "zizmor --offline .github/workflows/ci.yml": Result(exited=0),
        }
    )
    quality.workflow_check.body(c)
    assert c.run.call_args_list[-2:] == [
        (("actionlint .github/workflows/ci.yml",), {"echo": True}),
        (("zizmor --offline .github/workflows/ci.yml",), {"echo": True}),
    ]


def test_workflow_check_pins_zizmor_offline():
    # Not decoration: zizmor turns its online audits on whenever a GH_TOKEN/GITHUB_TOKEN is in the
    # environment, which is the normal state inside CI. Without the flag the gate's rule set would
    # differ between a laptop and a runner, and `check` is supposed to be deterministic and offline.
    c = MockContext(
        run={
            _WORKFLOW_LISTING: Result(stdout=".github/workflows/ci.yml\n", exited=0),
            "actionlint .github/workflows/ci.yml": Result(exited=0),
            "zizmor --offline .github/workflows/ci.yml": Result(exited=0),
        }
    )
    quality.workflow_check.body(c)
    zizmor_calls = [call for call in c.run.call_args_list if call[0][0].startswith("zizmor")]
    assert zizmor_calls
    assert all("--offline" in call[0][0] for call in zizmor_calls)


def test_check_gates_on_workflow_check():
    assert quality.workflow_check in _runs(quality._CHECKS)


def test_dockerfile_check_noop_when_no_dockerfiles():
    c = MockContext(run=Result(stdout="", exited=0))
    quality.dockerfile_check.body(c)
    c.run.assert_called_once_with(_DOCKERFILE_LISTING, hide=True, warn=True)


def test_dockerfile_check_runs_hadolint_when_files_found():
    c = MockContext(
        run={
            _DOCKERFILE_LISTING: Result(stdout="Dockerfile\nsvc/clean-os.Dockerfile\n", exited=0),
            "hadolint Dockerfile svc/clean-os.Dockerfile": Result(exited=0),
        }
    )
    quality.dockerfile_check.body(c)
    assert c.run.call_args_list[-1] == (
        ("hadolint Dockerfile svc/clean-os.Dockerfile",),
        {"echo": True},
    )


def test_dockerfiles_finds_both_spellings_at_any_depth():
    # The one piece of real logic here is the pathspec set, and git's `*` crosses directory
    # separators — which is what lets `*.Dockerfile` reach a fixture nested three levels down.
    c = MockContext(run=Result(stdout="Dockerfile\na/b/c.Dockerfile\na/Dockerfile\n", exited=0))
    assert quality._dockerfiles(c) == ["Dockerfile", "a/b/c.Dockerfile", "a/Dockerfile"]


def test_check_gates_on_dockerfile_check():
    # hadolint is the static half; `docker build --check` needs a daemon and stays out of the gate.
    assert quality.dockerfile_check in _runs(quality._CHECKS)


def test_verify_types_reports_each_package_under_src(c, tmp_cwd):
    package = tmp_cwd / "src" / "mypkg"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    quality.verify_types.body(c)
    # warn=True: --verifytypes exits non-zero at anything short of 100% completeness, and this is a
    # report rather than a gate, so its exit code is deliberately not propagated.
    c.run.assert_called_once_with("basedpyright --verifytypes mypkg", echo=True, warn=True)


def test_verify_types_noops_without_a_src_layout(c, tmp_cwd, capsys):
    quality.verify_types.body(c)
    assert "nothing to do" in capsys.readouterr().out
    c.run.assert_not_called()


def test_verify_types_is_not_a_gate_step():
    # A report, not a check: gating on a completeness score means permanent red or a committed
    # baseline, and contributing/type-checking.md rejected baselines for this repo.
    assert quality.verify_types not in _runs(quality._CHECKS)


def test_check_gates_on_link_check():
    # Retiring a plan deletes a file other documents link to; the procedure's "grep for inbound
    # references" step was honour-system until this ran in the gate.
    assert docs.link_check in _runs(quality._CHECKS)


def test_precommit_builds_the_docs():
    # zensical build --strict catches what a renderer objects to and nothing else here sees.
    assert docs.build in _runs(quality._PRECOMMIT)


def test_check_does_not_build_the_docs():
    # check is the read-only half by construction — safe concurrently, on a read-only checkout, and
    # twice with the same answer. docs.build writes a site into the working tree, so it cannot be
    # here whatever .gitignore thinks of the output.
    assert docs.build not in _runs(quality._CHECKS)


def test_check_gates_on_untested_modules():
    # The question a coverage percentage cannot answer: which module has no tests at all.
    assert testing.untested_modules in _runs(quality._CHECKS)


def test_check_gates_on_lock_drift():
    # Without this, a pyproject.toml edit with no re-lock passes precommit and fails in CI, where
    # bootstrap.sh's `uv sync --locked` catches it. Deterministic and offline, unlike deps.audit.
    assert deps.check in _runs(quality._CHECKS)


def test_check_does_not_gate_on_audit():
    # The gate stays runnable offline: deps.audit queries OSV, so its result moves without the code.
    assert deps.audit not in _runs(quality._CHECKS)


def test_check_gates_on_shell_format_check():
    # The check-only half of shell formatting, so drift is caught by CI rather than only ever
    # surfaced by `fix` rewriting the file.
    assert quality.shell_format_check in _runs(quality._CHECKS)


def test_shell_format_check_runs_shfmt_diff_when_files_found():
    c = MockContext(
        run={
            'git ls-files --cached --others --exclude-standard -- "*.sh"': Result(stdout="./a.sh\n", exited=0),
            "shfmt -d ./a.sh": Result(exited=0),
        }
    )
    quality.shell_format_check.body(c)
    assert c.run.call_args_list[-1] == (
        ("shfmt -d ./a.sh",),
        {"echo": True},
    )


def test_shell_format_check_noop_when_no_sh_files():
    c = MockContext(run=Result(stdout="", exited=0))
    quality.shell_format_check.body(c)
    c.run.assert_called_once_with('git ls-files --cached --others --exclude-standard -- "*.sh"', hide=True, warn=True)


def test_shell_format_apply_noop_when_no_sh_files():
    c = MockContext(run=Result(stdout="", exited=0))
    quality.shell_format_apply.body(c)
    c.run.assert_called_once_with('git ls-files --cached --others --exclude-standard -- "*.sh"', hide=True, warn=True)


def test_shell_format_apply_runs_shfmt_when_files_found():
    c = MockContext(
        run={
            'git ls-files --cached --others --exclude-standard -- "*.sh"': Result(stdout="./a.sh\n", exited=0),
            "shfmt -w ./a.sh": Result(exited=0),
        }
    )
    quality.shell_format_apply.body(c)
    assert c.run.call_args_list[-1] == (
        ("shfmt -w ./a.sh",),
        {"echo": True},
    )


@pytest.mark.parametrize(
    "step",
    [quality.lint_check, quality.lint_apply, quality.format_check, quality.format_apply, quality.type_check],
)
def test_unconditional_steps_preflight_their_binary(c, monkeypatch, step: GateStep):
    # Exit, not the shell's exit 127 from a command that was never runnable — with the missing
    # entry and the command that adds it in the message (see test_configs.py for the text).
    monkeypatch.setattr(shutil, "which", lambda tool: None)
    with pytest.raises(Exit):
        step.body(c)
    c.run.assert_not_called()


_SH_LISTING = 'git ls-files --cached --others --exclude-standard -- "*.sh"'


@pytest.mark.parametrize(
    ("step", "listing", "found"),
    [
        (quality.shell_check, _SH_LISTING, "./a.sh\n"),
        (quality.shell_format_check, _SH_LISTING, "./a.sh\n"),
        (quality.shell_format_apply, _SH_LISTING, "./a.sh\n"),
        (quality.workflow_check, _WORKFLOW_LISTING, ".github/workflows/ci.yml\n"),
        (quality.dockerfile_check, _DOCKERFILE_LISTING, "Dockerfile\n"),
    ],
)
def test_file_gated_steps_preflight_only_once_they_have_files(monkeypatch, step: GateStep, listing: str, found: str):
    monkeypatch.setattr(shutil, "which", lambda tool: None)

    # No files: still a clean no-op. The preflight must not cost these steps the
    # safe-to-run-in-any-consumer contract their docstrings promise.
    step.body(MockContext(run=Result(stdout="", exited=0)))

    with pytest.raises(Exit):
        step.body(MockContext(run={listing: Result(stdout=found, exited=0)}))


@pytest.mark.parametrize(
    ("step", "expected"),
    [
        (quality.shell_check, "[quality.shell-check] no *.sh file"),
        (quality.shell_format_check, "[quality.shell-format-check] no *.sh file"),
        (quality.workflow_check, "[quality.workflow-check] no GitHub Actions workflow"),
        (quality.dockerfile_check, "[quality.dockerfile-check] no Dockerfile"),
    ],
)
def test_a_file_gated_step_says_when_it_had_nothing_to_check(
    step: Task[Callable[[Context], None]],
    expected: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(quality, "tracked_files", lambda c, *patterns: [])

    step.body(MockContext())

    assert expected in capsys.readouterr().out


# The gates by the names a person runs a step by. Spelled out rather than derived from the tables,
# so a refactor that quietly changed what the full gate runs fails here.
_STATIC = [
    "quality.lint-check",
    "quality.format-check",
    "quality.type-check",
    "quality.shell-check",
    "quality.shell-format-check",
    "quality.workflow-check",
    "quality.dockerfile-check",
    "quality.js-check",
    "javascript.lock-check",
    "quality.imports-check",
    "docs.link-check",
    "docs.generate-check",
    "deps.check",
    "test.untested-modules",
]
_TESTS = ["javascript.test", "test.unit"]
_FIXERS = [
    "docs.generate",
    "quality.lint-apply",
    "quality.format-apply",
    "quality.shell-format-apply",
    "quality.js-apply",
]


def _names(steps: Sequence[quality._Step]) -> list[str]:
    return [step.name for step in steps]


def _runs(steps: Sequence[quality._Step]) -> list[object]:
    return [step.run for step in steps]


def test_the_gates_run_these_steps_in_this_order():
    assert _names(quality._FIXES) == _FIXERS
    assert _names(quality._CHECKS) == [*_STATIC, *_TESTS]
    assert _names(quality._PRECOMMIT) == [*_FIXERS, *_STATIC, "docs.build", *_TESTS]
    assert testing.related not in _runs(quality._PRECOMMIT)


@pytest.mark.parametrize("step", quality._PRECOMMIT, ids=lambda step: step.name)
def test_a_step_is_named_as_inv_runs_it(step):
    # The name in the list at the end of a red gate is the command to run next.
    assert repo_tasks.ns[step.name] == step.run  # invoke hands out its own copy


@pytest.fixture
def gate(monkeypatch):
    """Run a gate of made-up steps: what ran, and a factory for the steps."""
    runner.reset()
    monkeypatch.setattr(quality, "verdict", lambda name: print(f"{name} | PASS"))
    ran: list[str] = []

    def step(
        name: str, error: BaseException | None = None, *, fixer: str | None = None, tests: bool = False
    ) -> quality._Step:
        def run(c: Context) -> None:
            ran.append(name)
            if error is not None:
                raise error

        return quality._Step(name, run, fixer=fixer, tests=tests)

    yield ran, step
    runner.reset()


def _run_red(steps: Sequence[quality._Step]) -> int:
    with pytest.raises(Exit) as caught:
        quality.run_gate(MockContext(), "quality.check", steps)
    return caught.value.code


def test_a_red_gate_runs_every_cheap_step_and_names_what_it_did_not_run(gate, capsys):
    ran, step = gate
    code = _run_red(
        [
            step("quality.lint-check", Exit(code=2)),
            step("quality.type-check", Exit(code=5)),
            step("deps.check"),
            step("test.unit", tests=True),
        ]
    )

    assert ran == ["quality.lint-check", "quality.type-check", "deps.check"]
    assert code == 2
    lines = capsys.readouterr().out.splitlines()
    assert lines[:3] == [
        "FAIL | quality.lint-check | exit=2",
        "FAIL | quality.type-check | exit=5",
        "not run | test.unit | waits for the steps above",
    ]
    assert lines[-1].startswith("quality.check | FAIL | 2 red, 1 not run, 1 ok | ")


def test_a_red_test_step_does_not_stop_the_other(gate):
    ran, step = gate
    _run_red([step("javascript.test", Exit(code=1), tests=True), step("test.unit", Exit(code=1), tests=True)])
    assert ran == ["javascript.test", "test.unit"]


def test_a_check_whose_fixer_was_red_is_not_run(gate, capsys):
    ran, step = gate
    _run_red(
        [
            step("quality.lint-apply", Exit(code=1)),
            step("quality.format-apply"),
            step("quality.lint-check", fixer="quality.lint-apply"),
            step("quality.format-check", fixer="quality.format-apply"),
        ]
    )
    assert ran == ["quality.lint-apply", "quality.format-apply", "quality.format-check"]
    assert "not run | quality.lint-check | quality.lint-apply was red" in capsys.readouterr().out


def test_an_unexpected_exception_and_a_message_are_shown_and_the_gate_goes_on(gate, capsys):
    ran, step = gate
    code = _run_red([step("a", ValueError("broke")), step("b", Exit("add the tool", code=1)), step("c")])
    assert ran == ["a", "b", "c"]
    assert code == 1
    err = capsys.readouterr().err
    assert "ValueError: broke" in err
    assert "add the tool" in err


def test_a_green_gate_adds_nothing_to_the_report_verdict(gate, capsys):
    ran, step = gate
    quality.run_gate(MockContext(), "quality.check", [step("a"), step("test.unit", tests=True)])
    assert ran == ["a", "test.unit"]
    assert capsys.readouterr().out == "quality.check | PASS\n"


@pytest.mark.parametrize("error", [None, Exit(code=2)], ids=["green", "red"])
def test_an_interrupted_step_ends_the_gate(gate, monkeypatch, error):
    ran, step = gate
    monkeypatch.setattr(quality, "interrupted", lambda exited=0: True)
    assert _run_red([step("a", error), step("b")]) == 130
    assert ran == ["a"]


def test_related_takes_the_related_run_in_place_of_the_unit_step(monkeypatch):
    seen: list[tuple[str, Sequence[quality._Step]]] = []
    monkeypatch.setattr(quality, "run_gate", lambda c, name, steps: seen.append((name, steps)))
    quality.related.body(MockContext(), scope="branch")

    [(name, steps)] = seen
    assert name == "quality.related"
    assert _names(steps) == [*_STATIC, "javascript.test", "test.related"]
    assert steps[-1].options == {"scope": "branch"}


def test_related_is_published_once_as_quality_related():
    assert "related" in quality.ns.tasks
    assert "unit" not in quality.ns.tasks


@pytest.mark.parametrize(
    ("name", "text", "declared"),
    [
        ("pyproject.toml", '[tool.importlinter]\nroot_package = "pkg"\n', True),
        ("pyproject.toml", '[[tool.importlinter.contracts]]\ntype = "layers"\n', True),
        ("pyproject.toml", '[project]\nname = "x"\n', False),
        ("setup.cfg", "[importlinter]\nroot_package = pkg\n", True),
        (".importlinter", "[importlinter]\nroot_package = pkg\n", True),
    ],
    ids=["table", "contracts-only", "none", "setup-cfg", "own-file"],
)
def test_imports_check_runs_only_where_contracts_are_declared(tmp_cwd, monkeypatch, capsys, name, text, declared):
    (tmp_cwd / name).write_text(text, encoding="utf-8")
    monkeypatch.setattr(quality.shutil, "which", lambda tool: tool)
    c = MockContext(run=Result())
    quality.imports_check.body(c)
    if declared:
        c.run.assert_called_once_with("lint-imports --no-cache", echo=True)
    else:
        c.run.assert_not_called()
        assert "nothing to check" in capsys.readouterr().out


def test_imports_check_says_what_to_add_when_the_linter_is_missing(tmp_cwd, monkeypatch):
    (tmp_cwd / ".importlinter").write_text("[importlinter]\n", encoding="utf-8")
    monkeypatch.setattr(quality.shutil, "which", lambda tool: None)
    with pytest.raises(Exit, match="add import-linter"):
        quality.imports_check.body(MockContext())
