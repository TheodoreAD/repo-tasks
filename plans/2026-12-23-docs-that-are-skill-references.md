---
status: idea
updated: 2026-12-23
source_repo: personal/herdr-tsukimori
source_session: d347580a-439a-4516-a33f-b567891699c1.jsonl
source_moment: 2026-12-23T17:14:00Z
source_plan: # the filing repo's plan that owns this decision, or blank if it reports a fact
---

# Docs that are skill references, for the other repositories

## Context

The owner, 2026-12-23: "one of the ideas i've used in some places this year is to use skill
references as the actual docs of the repo, with readme md as an entry point for users and
contributing md as an entry point for devs. then the docs are actually all linked to some skills
that are meant for each audience", and "reference docs could also be generated, but this repo is not
going to be useful for that since we don't have any api surface. i just want to record this idea,
because we could use it on all of our repos."

## Evidence

- herdr-tsukimori works this way since #109: two skills, 18 reference pages, no other copy.
  `[docs.pages]` in `repo-tasks.toml` puts them on the site, and `inv docs.build` rewrites the links
  between them. The tool needs nothing more for a second repository.
- Of 24 repositories of big projects with skills, none builds its docs from them. Two generate
  skills from the docs.
- In Vercel's test of January 2026 the agent never opened the skill in 56% of runs. So `AGENTS.md`
  and `README.md` name the pages too.
- One skill for each kind of reader was too many there: a tester is a contributor, and each skill
  costs context in every session.

## Open questions

- Which repository is second? Recommended: this one. It has the API surface that the first one lacks
  (every `inv` task with its help), so it can try the generated half too.
- Does a page made from code belong in a skill? Recommended: yes, as a reference that the gate
  writes, as `docs.generate` does for tables now.

## Recommended direction

1. Move this repository's `README.md` and `contributing/` into two skills, with one generated page
   of all tasks.
2. Only then write it down as a convention, for scaffoldapy's template.
