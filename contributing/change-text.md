# The text of a change: commit, pull request, release notes

A change is described three times, to three readers, and each description is a different document.
The failure this page exists to prevent is one text doing all three jobs: a pull request that holds
every commit's reasoning, a squash message that carries a review checklist, a release note that
lists what was verified. Each is then too long for the reader it was meant for, and every later
reader inherits detail that was only ever the previous reader's.

## The three artefacts

| **Artefact**      | **Reader**                                  | **Reads it when**                   | **Holds**                                                                                            | **Budget**                                                                |
| ----------------- | ------------------------------------------- | ----------------------------------- | ---------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------- |
| **Commit**        | whoever runs `git log` or `git blame` later | years on, to learn why a line is so | what changed, by name; what it is for, what it beat, what it cost; trailers                          | a body of a few short paragraphs                                          |
| **Pull request**  | the reviewer, once, before it merges        | now                                 | what changed and why in a paragraph; the break and the action a consumer takes; where to look; proof | about 500 visible words, of which the format's own sections are about 250 |
| **Release notes** | a person who uses the thing, and an agent   | when deciding to upgrade            | what they must do; what is new; every change, grouped and ranked                                     | sized by the version delta (patch: a line)                                |

## What moves forward, and what stops

Each step keeps only what its reader needs. Anything the next reader does not need stays behind, in
the place that was written for it.

| **From → to**              | **Carried on**                                                                                                | **Left behind**                                                                                   |
| -------------------------- | ------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------- |
| **Commits → pull request** | the one-paragraph summary, and the break or action any commit declared                                        | each commit's reasoning (what it beat, what it cost), which `git log` already keeps               |
| **Pull request → squash**  | title, summary, one `BREAKING CHANGE:` line and one `Action required:` line per item, trailers, `Impact:`     | the review guide, the verification list, the file table: they describe the review, not the change |
| **Squash → release notes** | the title rewritten for a user, the break and action lines, `Impact:`, `Shipped:` or `Dev:` to rank and place | trailers such as `Co-Authored-By`, verification, anything about how it was built or checked       |

A release note never quotes a pull request. A pull request never restates its commits. A commit does
not describe the review it went through.

## What the measurements said

A repository's history was replayed as pull requests, 38 of them, one per bundle of commits, and the
descriptions were read as a reviewer would.

- **Size.** 135 to 406 lines each, 175 to 2,650 words a reader sees. The format's own sections, with
  nothing to declare, are about 250 words, so a lean description with a short summary and a list of
  its commits is about 360. The short ones were one commit each; every long one was a bundle whose
  summary pasted the reasoning of each commit under it.
- **Where the words were.** In the largest, 2,220 of 2,650 words were the summary. The sections that
  carry a decision (breaking, actions, review, verification) were 12 to 75 words each.
- **Empty sections.** A description with nothing breaking, no action, nothing to skip and nothing
  run still printed all four, about 70 words of "None" before the reviewer reached anything.

So a description has two failure modes, and only one of them is fixed by writing less: a bundle is a
list of one-line changes under a short overview, not a longer summary, and an empty section is one
line.

## What repo-tasks does about it

- `--title` and `--body-file` carry the text a skill or a person wrote; the default is a one-line
  placeholder, which is never the right description.
- `pullrequest.pr_text` says once, and opens the pull request anyway, when the words a person sees
  exceed `REVIEWABLE_WORDS` (500). Hidden comments, which hold a format's tags and data, do not
  count. It warns rather than refuses: a refusal is what teaches a wrapper to skip the check.
- A squash merge's message is built by the skill that wrote the description, not by these tasks, and
  the release notes by `release-herald`. The two are the places the rows of the table above are
  enforced, and the improvements they need are filed as plans against the repository that owns them.

## What the release notes should hold

Two layers, so the same page answers a user and an agent.

1. **For the person deciding to upgrade:** an overview and an upgrade verdict; what requires action
   (breaking, configuration, deprecations, security), each with its migration; the one to three
   features worth knowing, with usage.
2. **A changelog of every pull request**, grouped by change type (breaking, features, fixes,
   performance, documentation, dependencies, internal) and, inside each group, ordered by
   importance: a break first, then by `Impact:` (major, minor, patch, none), then shipped before
   development-only. One line each: a link, the author, the impact and whether it reached a
   consumer. Internal changes are listed so the history is complete and never described, since their
   detail is for contributors.
3. **A hidden data block** with the same rows as JSON, in the form `pr-scribe` already uses for a
   description, so an agent reads the release without parsing prose.

The ranking needs no new information: `pr-scribe` writes `Impact:`, `Shipped:` and `Dev:` trailers
on every squash commit, and `git log --format='%(trailers:key=Impact,valueonly)'` reads them with no
network.
