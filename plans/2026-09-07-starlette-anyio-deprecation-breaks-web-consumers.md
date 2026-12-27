---
status: landed
updated: 2026-12-27
source_repo: github.com-personal/scaffoldapy
source_session: 7a3f34e6-b0c7-4532-8c89-ec43239414e7.jsonl
source_moment: 2026-09-07T20:45:00Z
---

# Every web-service consumer's gate is red today, on a warning nobody in the family emitted

## Context

The shipped `pytest.ini`'s `filterwarnings = error` turns an import-time `DeprecationWarning` inside
`starlette.testclient` into a collection error, so a repo whose tests touch `fastapi.testclient`
cannot run `pytest` at all — `collected 0 items / 1 error`, `inv quality.check` exit 2, with no test
of its own having run.

```
starlette/testclient.py:53: in <module>
    _PortalFactoryType = Callable[[], AbstractContextManager[anyio.abc.BlockingPortal]]
anyio/_lazyimport.py:35: emit_deprecation_warning(module_name, name, new_name)
E   DeprecationWarning: The anyio.abc.BlockingPortal alias is deprecated,
    use anyio.from_thread.BlockingPortal instead.
```

Both halves are at their latest release, checked against PyPI 2026-09-07: **starlette 1.6.0** and
**anyio 4.15.1**. There is no version pair a consumer can resolve to today that avoids it, and
nothing a consumer writes in its own test file changes it — the warning fires while starlette's
module body is being executed, before any consumer code runs.

**It is already fixed upstream and unreleased.** starlette `main` (`f03f65c`, cloned into
`$RESEARCH_HOME` 2026-09-07) imports `anyio.from_thread` and annotates
`anyio.from_thread.BlockingPortal` at that same line 53. So the whole exposure is the window between
anyio 4.15.0 deprecating the alias and starlette's next release taking the rename.

This file already says where the answer goes, which is why the plan is filed here rather than in the
repo that found it:

> An ignore, when one is eventually needed, belongs right here: this file ships to every consumer
> via `configs.pull`, and the dependencies behind these warnings are the same everywhere, so a
> warning worth silencing is almost certainly worth silencing family-wide.

## Evidence

Found in `scaffoldapy`, session `7a3f34e6-b0c7-4532-8c89-ec43239414e7.jsonl` under scaffoldapy's
transcript folder in `~/.claude/projects/`, 2026-09-07, while running `inv test.all` to verify an
unrelated GitHub Actions bump. The distinctive phrase to search that transcript for is "the
anyio.abc.BlockingPortal alias is deprecated".

**The repro needs no generation run**, in any repo whose tests import `fastapi.testclient` under the
shipped `pytest.ini`:

```shell
pytest            # collected 0 items / 1 error, ERROR collecting tests/unit/test_app.py
```

In `scaffoldapy` it is one parametrized case of the end-to-end tier —
`test_generated_repo_passes_quality_check_out_of_the_box[web_service-no-fetch]`, 9 of 10
combinations green — which renders a repo for real and asserts its own `inv quality.check` exits 0.
That test is the family's only check that a generated repo works out of the box, so this is what it
was built to catch.

The failure is attributable to nothing in that repo: it renders from a template whose last
web-service change (`ac4f170`, 2026-08-27) fixed the **previous** warning at the same import site by
adding `httpx2` to the generated dev group, on starlette's own recommendation. That fix still holds;
this is a second, independent deprecation reaching the same line.

## Open questions

[DECISION: an `ignore` entry, not waiting for starlette's release. The two entries this file already
carried are permanent conditions — pytest's own `testpaths` fallback, and invoke leaking pipe
handles — and this is the first one meant to be deleted. It went in anyway because the alternative
prices a red gate for every web-service consumer against a release date that is not ours to pick.
Re-checked on PyPI 2026-09-08: still starlette 1.6.0, so the window is open and not closing on its
own.]

[DECISION: matched on the message, not on the class. `ignore::DeprecationWarning` would silence the
category this file's `error` policy exists to surface; the message match keeps every other
deprecation loud and stops matching anything by itself the moment starlette ships the rename, which
is what makes it safe to forget. Both halves were measured rather than reasoned about — see
Verification.]

~~Is a temporary entry supposed to leave a trigger behind?~~ **No, settled by the user 2026-09-26.**
Checked first against what had actually happened: starlette **1.7.0** shipped the rename on
2026-09-23 (its tag's `testclient.py:53` annotates `anyio.from_thread.BlockingPortal`, read from the
`$RESEARCH_HOME` clone), and nothing noticed for three days. That looks like the case for a trigger,
and it is the opposite. The message-matched entry went inert on its own the day that release landed,
so the three days cost nothing. The direction that does cost something is removing it too early,
while a consumer's lock still resolves 1.6.0, and a trigger watching upstream releases would have
fired at exactly that moment. The other two candidates were weighed and rejected: a machine-readable
expiry marker read by an off-gate task (it measures the release rather than the locks, and cannot
express invoke's "unfixed upstream" condition), and a canary test that imports starlette with the
ignore removed (starlette, fastapi and httpx2 in a test environment for one line).

The rule is written where the next temporary ignore will be added: the head of `filterwarnings` in
`pytest.ini`, promoted to the shipped copy. Match on the exact message, name the condition, drop at
a later consumer sweep.

[DEFERRED: drop `ignore:The anyio.abc.BlockingPortal alias is deprecated` from the shipped
`pytest.ini` at the first consumer sweep after every web-service consumer's `uv.lock` resolves
starlette 1.7.0 or newer. Until then it is harmless on current installs and still needed on old
locks.]

## Recommended direction

Add the message-matched `ignore` with a comment naming the upstream fix (`f03f65c` on starlette
`main`) and the condition for removing it, then let `configs.pull` carry it. It is the same
judgement the `unclosed file` entry already made — a third-party defect the family cannot fix and
should not be blocked by — with the difference that this one has an upstream fix already written.

~~Note the ordering for whoever takes it: `scaffoldapy`'s end-to-end tier renders against the
**globally installed** `repo-tasks`, not a checkout, so the verification there needs this pushed and
`inv repo-tasks.update` run in that repo before its `web_service` combination can go green.~~

**Both prerequisites are already met, confirmed 2026-09-08.** `487c9c8` is on `origin/main` and
contained in `v0.3.0`, and the global tool is at `v0.3.0` — verified by reading the entry in the
installed copy at
`~/.local/share/uv/tools/repo-tasks/lib/python3.14/site-packages/repo_tasks/configs/pytest.ini`
rather than from the version number, since the version alone does not say which commits it carries.
So `inv repo-tasks.update` is a no-op and nothing is ordered behind anything: what remains is
running `scaffoldapy`'s e2e tier, and only that.

[PITFALL: the struck note also said to run `inv repo-tasks.update` **"in that repo"**, which is
wrong independently of the ordering. It is a single global step that moves one `uv tool` install for
the whole machine, not a per-consumer one — `contributing/consumer-sweep.md` says so, corrected on
exactly this by the 2026-08-26 walk-through the now-retired `2026-08-25-consumer-transitions.md`
recorded. Two errors in one sentence, both of which would have sent the next session doing
unnecessary work before the real step.]

## Verification (2026-09-08)

The entry landed in `487c9c8`, written into the root `pytest.ini` and promoted into the shipped copy
with `inv configs.promote --file pytest.ini --apply` — the direction this repo owns, rather than
editing the packaged file directly.

Measured against a throwaway project holding nothing but the shipped `pytest.ini` and one
`from fastapi.testclient import TestClient`, resolved with no project environment in the way, on the
current release of both halves:

| config                        | result                                            |
| ----------------------------- | ------------------------------------------------- |
| the file as it stood at HEAD  | `collected 0 items / 1 error`, exit 2, at line 53 |
| with the new entry            | `1 passed`                                        |
| plus an unrelated deprecation | that test **fails** — the narrow match holds      |

[PITFALL: the obvious probe does not reach this warning. Without `httpx2` installed, starlette's
testclient raises its own earlier deprecation at line 36 and collection dies there instead — a
different error at a different line, which reads as the bug reproducing when it is not. The `httpx2`
dependency that a real web-service consumer already carries is what exposes line 53, so a probe
built to be minimal is a probe that measures the wrong thing.]

The third check is the one that matters and is why the entry is spelled the way it is: silencing the
class would have passed the first two identically.

~~[UNVERIFIED: the original repro, in the repo that found it.~~ **Verified 2026-09-13, and from here
rather than there.** `scaffoldapy`'s `main` (`b2690c6`) was cloned into a sandbox, this repo's
`main` was installed as the global `uv tool` into a throwaway `HOME`, and its whole end-to-end tier
ran: **10 of 10 combinations passed in 88.53s**, `web_service-no-fetch` — the one that was red on
2026-09-07 — included. That was the local replica of the consumer canary, landed the same day as
`.github/workflows/canary.yml`; see
[`../contributing/quality-gate.md`](../contributing/quality-gate.md), "The consumer canary runs as
its own workflow too".

Two things about the shape of that verification are worth keeping, because the obvious version of it
would have been weaker:

- **A clone, not that repo's working tree.** The tier renders from the checkout it stands in, and
  that repo's tree may carry uncommitted work; its `main` is what its CI runs and what every other
  consumer of the template will get.
- **The global tool installed from this checkout, not `inv repo-tasks.update`.** The struck note
  below was right that nothing was blocking as of 2026-09-08, but running the tier against the
  installed tool answers a question about a version. Installing the ref under test answers the one
  this plan is actually asking.

The entry previously read "Held deliberately: the push is the user's call and was declined for now",
which stopped being true when the commit was pushed and stayed on the page afterwards.

[PITFALL: **the consumer's own CI still says red, and will until something pushes there.** Run
`34163701978` on `b2690c6`, 2026-09-07, is its latest and it failed on exactly this collection
error; the fix landed here hours later and that repo has had no push since. So its badge is stale
rather than wrong, and a session reading it as live evidence would re-investigate a bug that no
longer exists. That six-day blind window is the whole argument for the canary.]

The expiry question was answered 2026-09-26 (no trigger; see Open questions). What keeps this plan
open is the DEFERRED drop of the entry itself, once consumer locks have moved past starlette 1.6.0.

## Migrated to

- `pytest.ini` and `src/repo_tasks/configs/pytest.ini`: the entry and the rule for temporary
  ignores, already there.
- `contributing/quality-gate.md`, "What the gate's shipped configs commit every consumer to": no
  expiry machinery and what was rejected; the probe pitfall.
- `plans/2026-09-28-upstream-waits-behind-shipped-config-workarounds.md`: the deferred removal.
- Not migrated: the verification log and the consumer's stale CI badge, which
  `contributing/quality-gate.md` already tells.
