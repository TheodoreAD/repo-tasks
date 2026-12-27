"""What `tags.py` reads from git: the final versions tags name, the largest `Impact:` trailer in a range,
and the floor a recorded impact puts under a release."""

import pytest
from invoke import MockContext, Result

from repo_tasks import tags
from repo_tasks.refusal import Refusal
from repo_tasks.version import Version

V = Version.parse


def test_released_versions_are_the_final_tags_oldest_first_and_foreign_tags_are_skipped():
    c = MockContext(
        run={
            'git tag --list "v[0-9]*"': Result(stdout="v1.10.0\nv1.2.0\nv1.3.0rc1\nv1.3.0\nv2.0\nv9nightly\n", exited=0)
        }
    )
    assert [v.pep440() for v in tags.released_versions(c)] == ["1.2.0", "1.3.0", "1.10.0"]


def test_released_versions_can_be_limited_to_what_a_ref_contains():
    c = MockContext(run={'git tag --list "v[0-9]*" --merged HEAD': Result(stdout="v1.0.0\n", exited=0)})
    assert tags.latest_release(c, ref="HEAD") == V("1.0.0")


def test_latest_release_is_none_before_the_first_release():
    c = MockContext(run={'git tag --list "v[0-9]*"': Result(stdout="", exited=0)})
    assert tags.latest_release(c) is None


def _ignore(tmp_path, monkeypatch, patterns: str) -> None:
    (tmp_path / "repo-tasks.toml").write_text(f"[tags]\nnot-versions = {patterns}\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)


def test_a_tag_named_as_no_version_is_not_a_release(tmp_path, monkeypatch):
    _ignore(tmp_path, monkeypatch, '["v20[0-9][0-9].*", "stable"]')
    c = MockContext(run={'git tag --list "v[0-9]*"': Result(stdout="v0.2.0\nv2026.12.14\n", exited=0)})
    assert [v.pep440() for v in tags.released_versions(c)] == ["0.2.0"]


@pytest.mark.parametrize(
    ("patterns", "said"),
    [
        ('["*"]', "would hide every version tag"),
        ('["v*"]', "would hide every version tag"),
        ('["v0.*"]', r"would hide v0\.0\.0, a real version"),
        ('["v1.4.2"]', r"would hide v1\.4\.2, a real version"),
        ('["v2*"]', r"would hide v2\.0\.0, a real version"),
        ('"v2026.*"', "must be a list of shell patterns"),
        ('["v2026 *"]', "must be a list of shell patterns"),
        ('["$(x)"]', "must be a list of shell patterns"),
    ],
)
def test_a_pattern_that_would_hide_a_release_is_refused(tmp_path, monkeypatch, patterns, said):
    _ignore(tmp_path, monkeypatch, patterns)
    with pytest.raises(Refusal, match=said):
        tags.released_versions(MockContext(run=True))


def test_a_tagged_release_beyond_the_patterns_static_check_is_still_refused(tmp_path, monkeypatch):
    _ignore(tmp_path, monkeypatch, '["v0.2.150"]')
    c = MockContext(run={'git tag --list "v[0-9]*"': Result(stdout="v0.2.150\n", exited=0)})
    with pytest.raises(Refusal, match=r"would hide v0\.2\.150, a real version this repository has tagged"):
        tags.released_versions(c)


@pytest.mark.parametrize(
    ("trailers", "expected"),
    [
        ("", "none"),
        ("patch\n\nminor\n", "minor"),
        ("none\nmajor\npatch\n", "major"),
        ("Minor\n", "minor"),
        ("breaking\nsomething else\n", "none"),
    ],
)
def test_impact_since_is_the_largest_trailer_in_the_range(trailers, expected):
    c = MockContext(
        run={'git log v1.3.0..HEAD --format="%(trailers:key=Impact,valueonly)"': Result(stdout=trailers, exited=0)}
    )
    assert tags.impact_since(c, "HEAD", tag="v1.3.0") == expected


def test_impact_since_with_no_tag_reads_all_of_history():
    c = MockContext(
        run={'git log HEAD --format="%(trailers:key=Impact,valueonly)"': Result(stdout="minor\n", exited=0)}
    )
    assert tags.impact_since(c, "HEAD") == "minor"


@pytest.mark.parametrize(
    ("impact", "released", "expected"),
    [
        ("none", "1.3.0", None),
        ("patch", "1.3.0", "patch"),
        ("minor", "1.3.0", "minor"),
        ("major", "1.3.0", "major"),
        ("major", "0.14.0", "minor"),  # 0.x: a recorded break is a minor, the package's own rule
        ("major", None, "major"),
        ("minor", "0.14.0", "minor"),
    ],
)
def test_the_floor_a_recorded_impact_puts_under_a_release(impact, released, expected):
    assert tags.floor_part(impact, V(released) if released else None) == expected
