---
status: idea
updated: 2026-11-29
source_repo: personal/agent-skills
source_session: 4c7ce63f-99c4-4230-9f5b-a78644ce587a.jsonl
source_moment: 2026-11-29 # the AskUserQuestion answer "Warn at install (Recommended)", after the shadowing re-probe
source_plan: plans/2026-11-27-repo-skill-installs-across-the-family.md
---

# `agents.install-skills` warns about each skill a user-wide copy will shadow

## Context

`agents.install-skills` (`src/repo_tasks/agents.py`, `install_skills`) installs a repo's
`skills/<name>/` into `.agents/skills/`, with a link per skill in `.claude/skills/`. Its docstring
says to re-run it after editing a skill, which implies a session in that repo then reads the edited
version. For any name also installed **user-wide**, it does not: Claude Code lists each name once,
and the copy it lists and loads is the user-wide one, `~/.claude/skills/<name>`.

agent-skills measured this on 2026-11-29 (local evidence). A marker was put in the project copy's
description, and a fresh `claude -p` session listed the name once, unmarked. That held for
`plan-conveyor` on Windows, and for `repo-pitch` and `plan-conveyor` on Linux (WSL Ubuntu 24.04). A
project-only probe skill was listed, so project skills do load. A session's own skill loads show the
same: `userSettings:plan-conveyor` beside `projectSettings:session-harvest`. agent-skills had
recorded the opposite in its AGENTS.md on 2026-11-28, from a probe on a skill with no user-wide
copy. It corrected that in `9a13af2`.

So in a skills repo, an edited skill that is also installed user-wide is tested against the
published copy, silently. That is 8 of 17 skills on the Windows machine, and all 17 on a PULSE-built
Linux machine, which installs every agent-skills skill user-wide.

## Evidence

- agent-skills `plans/2026-11-27-repo-skill-installs-across-the-family.md`, the "Corrected
  2026-11-29" paragraph, and agent-skills commit `9a13af2`.
- The user chose this option 2026-11-29, from: keep only the AGENTS.md workaround; warn at install
  (recommended); or link user-wide installs into the checkout from power-user-linux-setup.

## Open questions

None for the user. Which harness directories count as user-wide is the implementer's call. Claude
Code's is `~/.claude/skills/`, and that is the one measured.

## Recommended direction

After a successful `skills add`, check each authored name for an entry in `~/.claude/skills/` (a
directory, link or junction). For each one found, print one line:

```
[agents.install-skills] shadowed: <name> — Claude Code loads the user-wide copy (~/.claude/skills/<name>), not this one; read skills/<name>/ directly after editing it
```

Exit 0, since this is information, not failure. Add a test with a fake `HOME` holding one user-wide
skill and assert the line names it and no other skill. Then tell agent-skills, so the plan's open
question can be closed and its AGENTS.md bullet can point at the warning.
