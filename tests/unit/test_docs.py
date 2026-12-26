"""Tests for repo_tasks.docs: asserts the exact command string each task builds via invoke's
MockContext, plus `clean`'s real filesystem behavior against tmp_path.

`link_check` is the one task here with real logic rather than a command string, so it gets direct
coverage of the parser (what counts as a link, what is skipped) and of the resolution rules."""

import shutil

import pytest
from invoke import Exit, MockContext, Result

from repo_tasks import docs


def _anchors_of(path):
    """The resolver `link_check` builds, without its per-run cache — tests want no shared state."""
    return docs._anchors(path.read_text(encoding="utf-8"))


def test_clean_noop_when_site_dir_missing(c, tmp_cwd, monkeypatch, capsys):
    monkeypatch.setattr(docs, "_SITE_DIR", tmp_cwd / "site")
    docs.clean.body(c)
    assert "nothing to clean" in capsys.readouterr().out


def test_clean_removes_site_dir(c, tmp_path, monkeypatch):
    site_dir = tmp_path / "site"
    site_dir.mkdir()
    (site_dir / "index.html").write_text("hi", encoding="utf-8")
    monkeypatch.setattr(docs, "_SITE_DIR", site_dir)
    docs.clean.body(c)
    assert not site_dir.exists()


def test_build_runs_zensical_strict(c, tmp_cwd, monkeypatch):
    (tmp_cwd / "mkdocs.yml").write_text("site_name: x\n", encoding="utf-8")
    monkeypatch.setattr(shutil, "which", lambda _: "/usr/bin/zensical")
    docs.build.body(c)
    # A gate step (precommit): echoed, so report mode reports it (see runner.py).
    c.run.assert_called_once_with("zensical build --strict", echo=True)


def test_build_noops_without_an_mkdocs_config(c, tmp_cwd, capsys):
    """The guard that lets this run in every consumer's gate. Most have no docs site at all, and
    none of them declares zensical on repo-tasks' behalf."""
    docs.build.body(c)
    c.run.assert_not_called()
    assert "no docs site" in capsys.readouterr().out


def test_build_stops_when_the_docs_group_is_not_installed(c, tmp_cwd, monkeypatch, capsys):
    """A repo that *has* an mkdocs.yml and no zensical is broken, not docs-less — the whole point
    of keying the no-op on the config file rather than on the tool."""
    (tmp_cwd / "mkdocs.yml").write_text("site_name: x\n", encoding="utf-8")
    monkeypatch.setattr(shutil, "which", lambda _: None)
    with pytest.raises(Exit):
        docs.build.body(c)
    c.run.assert_not_called()
    out = capsys.readouterr().out
    assert "uv sync --group docs" in out
    # Not configs.require_tool's remediation: zensical is in the consumer's own docs group, so
    # naming the dev group or the repo-tasks-quality manifest would send them to sync the wrong one.
    assert "repo-tasks-quality" not in out
    assert "dependency-groups.dev" not in out


def test_build_accepts_zensicals_own_config(c, tmp_cwd, monkeypatch):
    (tmp_cwd / "zensical.toml").write_text("[project]\n", encoding="utf-8")
    monkeypatch.setattr(shutil, "which", lambda _: "/usr/bin/zensical")
    docs.build.body(c)
    c.run.assert_called_once_with("zensical build --strict", echo=True)
    assert not (tmp_cwd / "build").exists()


def _site_of_two_folders(root):
    (root / "zensical.toml").write_text("[project]\n", encoding="utf-8")
    (root / "repo-tasks.toml").write_text(
        '[docs.pages]\n"website" = "."\n"skills/tool/references" = "guide"\n', encoding="utf-8"
    )
    (root / "website" / "assets").mkdir(parents=True)
    (root / "website" / "assets" / "a.png").write_bytes(b"\x89PNG\r\n")
    (root / "skills" / "tool" / "references").mkdir(parents=True)


def test_build_puts_the_declared_folders_together_and_makes_their_links_fit(c, tmp_cwd, monkeypatch):
    _site_of_two_folders(tmp_cwd)
    (tmp_cwd / "website" / "index.md").write_text(
        "[go](../skills/tool/references/go.md#one) and [again](../skills/tool/references/go.md) ![a](assets/a.png)\n",
        encoding="utf-8",
    )
    (tmp_cwd / "skills" / "tool" / "references" / "go.md").write_text(
        "[home](../../../website/index.md) [here](#one) [out](https://example.com) [licence](../../../LICENSE)\n"
        "`[code](../../../website/index.md)`\n```\n[code](../../../website/index.md)\n```\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(shutil, "which", lambda _: "/usr/bin/zensical")
    docs.build.body(c)
    built = tmp_cwd / "build" / "docs"
    assert (built / "index.md").read_text(
        encoding="utf-8"
    ) == "[go](guide/go.md#one) and [again](guide/go.md) ![a](assets/a.png)\n"
    # Code is left alone, and so is a link to what the site does not have: the strict build names it.
    assert (built / "guide" / "go.md").read_text(encoding="utf-8") == (
        "[home](../index.md) [here](#one) [out](https://example.com) [licence](../../../LICENSE)\n"
        "`[code](../../../website/index.md)`\n```\n[code](../../../website/index.md)\n```\n"
    )
    assert (built / "assets" / "a.png").read_bytes() == b"\x89PNG\r\n"


def test_a_page_that_is_gone_is_gone_from_the_next_build(c, tmp_cwd, monkeypatch):
    _site_of_two_folders(tmp_cwd)
    page = tmp_cwd / "website" / "old.md"
    page.write_text("old\n", encoding="utf-8")
    monkeypatch.setattr(shutil, "which", lambda _: "/usr/bin/zensical")
    docs.build.body(c)
    page.unlink()
    docs.build.body(c)
    assert not (tmp_cwd / "build" / "docs" / "old.md").exists()


def test_build_refuses_two_files_for_one_page(c, tmp_cwd, monkeypatch):
    _site_of_two_folders(tmp_cwd)
    (tmp_cwd / "website" / "guide").mkdir()
    (tmp_cwd / "website" / "guide" / "go.md").write_text("a\n", encoding="utf-8")
    (tmp_cwd / "skills" / "tool" / "references" / "go.md").write_text("b\n", encoding="utf-8")
    monkeypatch.setattr(shutil, "which", lambda _: "/usr/bin/zensical")
    with pytest.raises(Exit, match=r"both guide/go\.md"):
        docs.build.body(c)
    c.run.assert_not_called()


def test_build_names_a_declared_folder_that_does_not_exist(c, tmp_cwd, monkeypatch):
    _site_of_two_folders(tmp_cwd)
    shutil.rmtree(tmp_cwd / "website")
    monkeypatch.setattr(shutil, "which", lambda _: "/usr/bin/zensical")
    with pytest.raises(Exit, match="website"):
        docs.build.body(c)


def test_serve_runs_zensical_serve(c, monkeypatch):
    # Patched rather than relying on the machine: zensical is the consumer's own docs-group
    # dependency, present on a workstation that has run `uv sync --group docs` and absent in CI.
    monkeypatch.setattr(shutil, "which", lambda _: "/usr/bin/zensical")
    docs.serve.body(c)
    c.run.assert_called_once_with("zensical serve", echo=True)


def test_serve_stops_when_the_docs_group_is_not_installed(c, monkeypatch, capsys):
    """`serve` names zensical in its own docstring, so a missing one is worth the same message
    `build` gives rather than the shell's bare exit 127."""
    monkeypatch.setattr(shutil, "which", lambda _: None)
    with pytest.raises(Exit):
        docs.serve.body(c)
    c.run.assert_not_called()
    assert "uv sync --group docs" in capsys.readouterr().out


def test_relative_links_finds_inline_targets():
    text = "see [the guide](contributing/guide.md) and [a plan](../plans/x.md)\n"
    assert docs._relative_links(text) == [(1, "contributing/guide.md"), (1, "../plans/x.md")]


def test_relative_links_skips_external_but_keeps_a_same_file_anchor():
    # A bare `#heading` is kept now that the fragment is checked — it is a link into this same
    # document, and same-file was most of the fragment surface measured across the family.
    text = "[site](https://example.com) [mail](mailto:a@b.c) [here](#a-heading)\n"
    assert docs._relative_links(text) == [(1, "#a-heading")]


@pytest.mark.parametrize(
    "target", ["pic:e56f482e926999fa.png", "data:image/png;base64,AAAA", "obsidian://open?vault=x", "file:///etc/hosts"]
)
def test_relative_links_takes_any_uri_scheme_as_external(target):
    assert docs._relative_links(f"![a picture]({target})\n") == []


@pytest.mark.parametrize("target", ["C:/x.md", "missing.md", "docs/a:b.md", "notes.md:12", "plans.py:40"])
def test_relative_links_keeps_a_path_that_only_looks_like_a_scheme(target):
    # A drive letter is one character, a colon after a slash starts no scheme, and a file extension
    # followed by digits is a path with a line number.
    assert docs._relative_links(f"[x]({target})\n") == [(1, target)]


def test_relative_links_skips_fenced_blocks():
    # A code sample showing markdown syntax is documentation, not a link this repo has to keep
    # working — CONTRIBUTING.md and the plan-docs convention are both full of them.
    text = "real [one](a.md)\n```markdown\n[example](does/not/exist.md)\n```\nafter [two](b.md)\n"
    assert docs._relative_links(text) == [(1, "a.md"), (5, "b.md")]


def test_relative_links_skips_inline_code_spans():
    # `def f[T](x)` is a valid `[text](target)` pointing at `x`. PEP 695 generics make that shape
    # ordinary prose, so the gate used to go red on correct input.
    text = "real [one](a.md) and `def f[T](x)` in prose\n"
    assert docs._relative_links(text) == [(1, "a.md")]


def test_relative_links_skips_a_multi_backtick_span():
    # A span opened with two backticks holds single ones, and only `` closes it.
    assert docs._relative_links("``a `b` [T](gone.md)`` and [real](a.md)\n") == [(1, "a.md")]


def test_relative_links_keeps_a_link_whose_text_holds_code():
    assert docs._relative_links("[the `evolve` guide](a.md)\n") == [(1, "a.md")]


def test_relative_links_ignores_a_link_title():
    assert docs._relative_links('[x](a.md "the title")\n') == [(1, "a.md")]


def test_bad_link_none_when_target_exists(tmp_cwd):
    (tmp_cwd / "target.md").write_text("hi", encoding="utf-8")
    source = tmp_cwd / "source.md"
    assert docs._bad_link(source, "target.md") is None


def test_bad_link_reports_a_missing_target(tmp_cwd):
    source = tmp_cwd / "source.md"
    assert docs._bad_link(source, "gone.md") == "gone.md"


def test_bad_link_checks_only_the_file_without_an_anchor_resolver(tmp_cwd):
    # The path half stands alone: given no resolver, the fragment is not looked at. link_check
    # always supplies one — this is the seam, not the shipped behaviour.
    (tmp_cwd / "target.md").write_text("hi", encoding="utf-8")
    source = tmp_cwd / "source.md"
    assert docs._bad_link(source, "target.md#any-heading-at-all") is None
    assert docs._bad_link(source, "gone.md#heading") == "gone.md"


def test_bad_link_reports_a_missing_file_before_looking_at_its_anchors(tmp_cwd):
    # Order matters for the message: "gone.md" is the useful report, not "no such anchor in a file
    # that does not exist".
    source = tmp_cwd / "source.md"
    assert docs._bad_link(source, "gone.md#heading", lambda _: frozenset()) == "gone.md"


def test_anchors_slugs_a_heading_both_ways():
    anchors = docs._anchors("## The New Heading\n")
    assert "the-new-heading" in anchors


def test_anchors_keeps_underscores_in_an_identifier():
    # False positive #1 from the first real run: treating `_` as emphasis turns this into
    # `configfiles`, an anchor no renderer emits.
    assert "whole-file-configs-config_files" in docs._anchors("## Whole-file configs — config_files\n")


def test_anchors_keeps_githubs_double_hyphen_from_a_dropped_ampersand():
    # False positive #2: GitHub drops the `&` and keeps both surrounding spaces, so the anchor
    # carries a double hyphen. Collapsing space runs reports this correct link as broken.
    anchors = docs._anchors("## Bash & the CLI allowlist (cluster intro)\n")
    assert "bash--the-cli-allowlist-cluster-intro" in anchors
    # python-markdown's toc *does* collapse them, and both readings have to pass.
    assert "bash-the-cli-allowlist-cluster-intro" in anchors


def test_anchors_suffixes_duplicates_the_way_each_renderer_does():
    anchors = docs._anchors("## Notes\n\ntext\n\n## Notes\n")
    assert "notes" in anchors
    assert "notes_1" in anchors  # python-markdown
    assert "notes-1" in anchors  # github.com


def test_anchors_takes_an_explicit_attr_list_id():
    assert "custom-id" in docs._anchors("## Heading {#custom-id}\n")


def test_anchors_takes_an_html_anchor():
    assert "by-hand" in docs._anchors('<a id="by-hand"></a>\n\ntext\n')


def test_anchors_flattens_code_and_links_in_a_heading():
    assert "the-evolve-guide" in docs._anchors("## The `evolve` guide\n")
    assert "see-the-plan" in docs._anchors("## See [the plan](a.md)\n")


def test_anchors_skips_a_heading_inside_a_fenced_block():
    # A `##` in a code sample is not a heading, the same reason _relative_links skips fences.
    assert docs._anchors("```markdown\n## Not A Heading\n```\n") == frozenset()


def test_bad_link_catches_a_renamed_heading_across_files(tmp_cwd):
    """The plan's fixture, and the failure this exists for: a.md cites b.md's old anchor."""
    (tmp_cwd / "b.md").write_text("## The new heading\n", encoding="utf-8")
    (tmp_cwd / "a.md").write_text("[x](b.md#the-old-heading)\n", encoding="utf-8")
    problem = docs._bad_link(tmp_cwd / "a.md", "b.md#the-old-heading", _anchors_of)
    assert problem is not None
    assert "no such anchor in b.md" in problem


def test_bad_link_names_the_closest_surviving_anchor(tmp_cwd):
    # A renamed heading is usually a near miss, and naming it turns the report into the fix.
    (tmp_cwd / "b.md").write_text("## The new heading\n", encoding="utf-8")
    problem = docs._bad_link(tmp_cwd / "a.md", "b.md#the-new-headings", _anchors_of)
    assert problem is not None
    assert "closest is #the-new-heading" in problem


def test_bad_link_accepts_a_same_file_anchor(tmp_cwd):
    # 59 of the 79 fragment links measured across the family were same-file, so this is most of
    # the surface rather than an edge case.
    source = tmp_cwd / "page-a.md"
    source.write_text("## Page A\n\nsee [above](#page-a)\n", encoding="utf-8")
    assert docs._bad_link(source, "#page-a", _anchors_of) is None


def test_bad_link_catches_a_broken_same_file_anchor(tmp_cwd):
    source = tmp_cwd / "page-a.md"
    source.write_text("## Page A\n\nsee [above](#page-b)\n", encoding="utf-8")
    assert docs._bad_link(source, "#page-b", _anchors_of) is not None


def test_bad_link_ignores_a_fragment_on_a_non_markdown_target(tmp_cwd):
    # Nothing here knows how to enumerate anchors in a .py or an image, and a fragment on one is
    # not this task's business.
    (tmp_cwd / "script.py").write_text("x = 1\n", encoding="utf-8")
    assert docs._bad_link(tmp_cwd / "a.md", "script.py#L1", _anchors_of) is None


def test_link_check_stops_on_a_dangling_anchor(tmp_cwd, capsys):
    """End to end through the task, not just the helper — this is the gate step that has to fail."""
    (tmp_cwd / "b.md").write_text("## The new heading\n", encoding="utf-8")
    (tmp_cwd / "a.md").write_text("[x](b.md#the-old-heading)\n", encoding="utf-8")
    c = MockContext(run=Result(stdout="a.md\nb.md\n", exited=0))
    with pytest.raises(Exit):
        docs.link_check.body(c)
    assert "no such anchor in b.md" in capsys.readouterr().out


def test_bad_link_rejects_a_target_outside_the_repository(tmp_cwd):
    # The one that kept CI red for a day: `../../sibling-repo/file.md` opens fine on a machine with
    # both repos checked out side by side, and is dead everywhere else — so it has to fail on that
    # machine too, or the gate is green exactly where it needs to be red.
    sibling = tmp_cwd.parent / "sibling"
    sibling.mkdir(exist_ok=True)
    (sibling / "notes.md").write_text("hi", encoding="utf-8")
    source = tmp_cwd / "docs" / "source.md"
    problem = docs._bad_link(source, "../../sibling/notes.md")
    assert problem is not None
    assert "escapes the repository" in problem


def test_link_check_passes_when_every_link_resolves(tmp_cwd, capsys):
    (tmp_cwd / "target.md").write_text("hi", encoding="utf-8")
    (tmp_cwd / "index.md").write_text("[ok](target.md)\n", encoding="utf-8")
    c = MockContext(run=Result(stdout="index.md\n", exited=0))
    docs.link_check.body(c)
    assert capsys.readouterr().out == ""


def test_link_check_stops_on_a_broken_link(tmp_cwd, capsys):
    (tmp_cwd / "index.md").write_text("intro\n\n[gone](nope.md)\n", encoding="utf-8")
    c = MockContext(run=Result(stdout="index.md\n", exited=0))
    with pytest.raises(Exit) as exc_info:
        docs.link_check.body(c)
    assert exc_info.value.code == 1
    assert "index.md:3: nope.md" in capsys.readouterr().out


def test_link_check_noops_without_markdown(tmp_cwd):
    # Same safe-to-run-unconditionally contract as shell_check and workflow_check.
    c = MockContext(run=Result(stdout="", exited=0))
    docs.link_check.body(c)


def _block(body: str, name: str = "demo") -> str:
    """A file carrying one generated block, the way a real doc page does."""
    begin, end = docs._BLOCK_BEGIN.format(name=name), docs._BLOCK_END.format(name=name)
    return f"prose above\n\n{begin}\n\n{body}\n\n{end}\n\nprose below\n"


def _one_block(tmp_cwd, body: str, render):
    """Point the block table at a throwaway file, so no test writes the real README."""
    path = tmp_cwd / "page.md"
    path.write_text(_block(body), encoding="utf-8")
    return path, (("demo", path, render),)


def test_generate_writes_the_rendered_body_between_the_markers(c, tmp_cwd, monkeypatch, capsys):
    path, blocks = _one_block(tmp_cwd, "stale", lambda: "| a | b |")
    monkeypatch.setattr(docs, "_BLOCKS", blocks)
    docs.generate.body(c)
    text = path.read_text(encoding="utf-8")
    assert "| a | b |" in text
    assert "stale" not in text
    # Prose on both sides of the block is untouched -- only what the markers enclose is owned.
    assert text.startswith("prose above")
    assert text.rstrip().endswith("prose below")
    assert "regenerated demo" in capsys.readouterr().out


def test_generate_skips_a_file_without_markers(c, tmp_cwd, monkeypatch, capsys):
    """The markers are the opt-in, which is what makes this safe in the shared `fix` chain: a
    consumer repo with nothing to generate must no-op rather than be exempted."""
    path = tmp_cwd / "page.md"
    path.write_text("just prose\n", encoding="utf-8")
    monkeypatch.setattr(docs, "_BLOCKS", (("demo", path, lambda: "| a | b |"),))
    docs.generate.body(c)
    assert path.read_text(encoding="utf-8") == "just prose\n"
    assert capsys.readouterr().out == ""


def test_this_repo_still_carries_the_markers_every_block_targets(repo_root):
    """The counterpart to the skip above, and the reason that skip needs one.

    `_splice` returning None is how a consumer with nothing to generate no-ops, and in *this* repo
    the same silence means the rendering stopped tracking the declarations: `generate` writes
    nothing, `generate-check` finds nothing stale, and the gate stays green while the table sits
    frozen at whatever it last said. Every other test here points `_BLOCKS` at a throwaway file so
    none of them writes the real README — which is right, and leaves the real targets checked by
    nothing at all."""
    for name, path, _ in docs._BLOCKS:
        target = repo_root / path
        assert target.exists(), f"{path} is a generated-block target and is not there"
        text = target.read_text(encoding="utf-8")
        assert docs._BLOCK_BEGIN.format(name=name) in text, f"{path} has lost the {name} begin marker"
        assert docs._BLOCK_END.format(name=name) in text, f"{path} has lost the {name} end marker"


def test_generate_leaves_a_formatted_block_alone(c, tmp_cwd, monkeypatch, capsys):
    """The oscillation this ordering exists to prevent, from the generator's side. What is on disk
    has been through dprint; what the renderer produces has not. A byte comparison would rewrite the
    block on every run, the formatter would re-align it, and the file would show as modified after
    every `inv quality.fix` forever."""
    formatted = "| task    | needs   |\n| ------- | ------- |\n| `inv a` | network |"
    rendered = "| task | needs |\n| --- | --- |\n| `inv a` | network |"
    path, blocks = _one_block(tmp_cwd, formatted, lambda: rendered)
    monkeypatch.setattr(docs, "_BLOCKS", blocks)
    before = path.read_text(encoding="utf-8")
    docs.generate.body(c)
    assert path.read_text(encoding="utf-8") == before
    assert capsys.readouterr().out == ""


def test_generate_check_passes_on_a_formatted_block(c, tmp_cwd, monkeypatch):
    formatted = "| task    | needs   |\n| ------- | ------- |\n| `inv a` | network |"
    rendered = "| task | needs |\n| --- | --- |\n| `inv a` | network |"
    _, blocks = _one_block(tmp_cwd, formatted, lambda: rendered)
    monkeypatch.setattr(docs, "_BLOCKS", blocks)
    docs.generate_check.body(c)


def test_generate_check_stops_on_a_stale_block(c, tmp_cwd, monkeypatch):
    _, blocks = _one_block(tmp_cwd, "| `inv a` | network |", lambda: "| `inv a` | docker |")
    monkeypatch.setattr(docs, "_BLOCKS", blocks)
    with pytest.raises(Exit) as exc_info:
        docs.generate_check.body(c)
    assert exc_info.value.code == 1
    assert "run `inv docs.generate`" in str(exc_info.value)


def test_the_requirements_table_reports_a_composite_from_its_chain():
    """The table's whole reason for existing: `configure` declares nothing and needs the network
    through two steps inside it, and `quality.precommit` needs nothing at all."""
    table = docs._requirements_table()
    assert "| `inv configure` | network |" in table
    assert "quality.precommit" not in table
    assert "| `inv test.integration` | docker |" in table


def test_the_requirements_table_says_so_when_no_root_was_registered(monkeypatch):
    monkeypatch.setattr(docs._Root, "collection", None)
    with pytest.raises(Exit) as exc_info:
        docs._requirements_table()
    assert "no root collection registered" in str(exc_info.value)


def test_generate_runs_the_repos_own_declared_generators(tmp_cwd, monkeypatch, capsys):
    """The consumer half of the contract: a repo's own generator lives in its own namespace, which
    a task composed in this package cannot see, so it is declared as a command and run as one."""
    monkeypatch.setattr(docs, "_BLOCKS", ())
    monkeypatch.setattr(docs, "docs_generators", lambda: ["inv devcontainer.render-docs"])
    c = MockContext(run={"inv devcontainer.render-docs": Result(exited=0)})
    docs.generate.body(c)
    c.run.assert_any_call("inv devcontainer.render-docs", echo=True)


def test_generate_runs_nothing_when_no_generator_is_declared(c, tmp_cwd, monkeypatch, capsys):
    # The ordinary case in every consumer, and in this repo: no config, no commands, no output.
    monkeypatch.setattr(docs, "_BLOCKS", ())
    monkeypatch.setattr(docs, "docs_generators", lambda: [])
    docs.generate.body(c)
    assert capsys.readouterr().out == ""
