---
status: landed
updated: 2026-12-27
source_repo: personal/power-user-linux-setup
source_session: 6064be50-647e-4d6d-b16f-55427ad069dc.jsonl
source_moment: 2026-12-27T00:00:00Z
source_plan: plans/2026-12-26-gitflow-with-versions.md
---

# Old date tags must not count as versions

**This blocks the first release of `power-user-linux-setup`.** One setting is missing.

## Context

The user decided on 2026-12-27: "we want to use gitflow with semver, period. we adapt the rest."
That repo starts at 0.2.0. It has seven date tags, `v2026.09.28` to `v2026.12.14`, and a last one
may come on 2026-12-28. They stay: people may have pinned one with `--ref`, and its documentation
promises that they are never moved or deleted.

## Evidence

Run there on 2026-12-27 with 0.16.0: `released_versions` returns all seven, and `latest_release`
returns 2026.12.14. From the code, that breaks:

- `semver.verify` on `develop`: 0.2.0.dev0 "is not above the latest release v2026.12.14";
- `gitflow.release-start`: refuses for the same reason;
- `semver.verify` on `master` and on `release/0.2.0`: the reachable latest release is the date tag;
- `semver.set-next`, which would derive 2026.13.0.dev0.

`version.set-dev` is safe while the file holds a `.dev0`. On `master` it bumps the nearest tag,
which is a date until 0.2.0 is tagged.

## Recommended direction

A setting in `repo-tasks.toml` naming tags that are not versions, read by `tags.released_versions`,
through which every reader goes. For example:

```toml
[tags]
ignore = ["v20[0-9][0-9].*"]
```

Shell patterns, matched on the tag's whole name. Without the setting nothing changes. With it and no
other tag, `latest_release` is None, and `release-start` then ships the development base, 0.2.0,
which is what is wanted. Any name and place for the setting will do; tell that repo which.

It has to be in a released version: that repo pins one.

## Done since this was filed

- `bootstrap.sh` there names `repo-tasks@main`, so the default branch here may change once a
  `stable` with it is out. The old date tags still install without a ref and would then get
  `develop`.
- `protect.apply --develop-direct` came with 0.16.0 and is what that repo will use.

## Built, 2026-12-27

The setting is `[tags] not-versions`, named like `[test] not-ids`. It reaches three readers, not
one: `tags.released_versions`, the `git describe` behind `release.push-tag` and `release.create`,
and dunamai in `version.set-dev`. Why and the limits are in `contributing/versioning.md`, "Tags that
are not versions". `tests/integration/test_date_tags_integration.py` holds the seven-tag case.

For the repository that asked, in its `repo-tasks.toml`:

```toml
[tags]
not-versions = ["v20[0-9][0-9].*"]
```

Two things it will meet. `semver.set-next` needs `--version` until 0.2.0 is tagged. `release-herald`
picks the previous release by version and knows nothing of this setting, so 0.2.0 will have no
previous release there.

## Migrated to

- The setting, its usage and why it is a declared list: `contributing/versioning.md`, "Tags that are
  not versions", and `README.md`.
- The seven-tag case: `tests/integration/test_date_tags_integration.py`.
- The release: `v0.17.0`, tagged at `527f1c0` and published on 2026-12-27 after the user's yes, with
  its notes on the GitHub release.
- What the asking repository has to raise goes to it by message, from the session that drives both.
- Not migrated: the evidence from 0.16.0 and the release steps, which `contributing/release-flow.md`
  already holds.
