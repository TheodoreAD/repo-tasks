---
status: idea
updated: 2026-12-23
source_repo: personal/power-user-linux-setup
source_session: 031400cd-75a0-4dc5-a640-937b454ddff1.jsonl
source_moment: 2026-12-23T11:14:00Z
source_plan: # the filing repo's plan that owns this decision, or blank if it reports a fact
---

# kind and Tilt on every OS, for any project

## Context

The user, 2026-12-23: _"record the tilt issue as something we need to look into, tilt will be an
important part of our development stack. same with the kind problem. spowse could add those, but we
can't ask people to use spowse, which is very heavy, to use our other projects."_

Filed here because a private project's cluster and Tilt tasks are piloted in its `tasks/` and are to
move into repo-tasks once proven. A project that uses them must work for somebody who has only that
project, Docker, kind, Tilt, Helm and kubectl, installed in whatever way they like.

## The problems

- **`ctlptl` cannot create a kind cluster on Windows without Docker Desktop.** It takes every local
  engine for Docker Desktop, `tcp://127.0.0.1` too, and stops when Docker Desktop's settings cannot
  be read (`IsLocalDockerDesktop` in `pkg/docker/docker.go`, `Restart` in `pkg/cluster/machine.go`,
  v0.9.6). That project dropped it: `tasks/cluster.py` calls kind and sets up the registry the way
  kind's guide does.
- **Tilt's `helm_resource` extension needs `py -3` on Windows**, which only python.org's installer
  brings. `helm_remote`-like extensions were not tried. That project renders its chart with
  `helm template`. Of the extensions Tilt had fetched, `honeycomb`, `k8s_yaml_glob`, `pypiserver`
  and `pulumi` mention Python too.
- **Port-forwards are slow**: 44 ms a round trip against 0.1 ms for a port published by kind,
  measured on Windows. That project's plan tries published ports.
- **After a stop, pods are reported as they were**, and `tilt ci` gives up on them. That project's
  `cluster.apply` replaces them.
- **Something has to answer for Docker on Windows.** Docker Desktop, or the relay in
  power-user-linux-setup's `tasks/docker_pipe.py`. No project may require either one: it needs only
  a `docker` that works.

## Open questions

- [DECISION: Not yet, and not dropped. User, 2026-12-23: "don't report yet, i don't have a good way
  of managing that relationship, we have some plans to integrate gmail in our agentic routines which
  isn't done. keep them in the plan for now as something we shouldn't drop." (decided 2026-12-23)]
  - The question as it stood: Report the first two to their projects? The fixes look small: tell
    Docker Desktop by the engine's own answer, and try `python3` and `python` when there is no `py`.
    It publishes under the user's name.
- Which Tilt extensions do we expect to use? Each is to be tried on Windows before a project relies
  on it.
- Should the relay become a small package of its own, run with `uvx`, so nobody needs a spowse
  checkout for it? It is one file of standard-library Python already.

## Contributing to Tilt

The user, 2026-12-23: _"it might be nicer to come up with solutions and propose them with a pr, if
the etiquette isn't broken. i have big plans for tilt extensions. some of them could get a lot of
love, they are very basic, so i'd like to become a tilt contributor in general, if the maintainers
would agree to my way of doing code."_ And: _"we should also look how tilt tests its own code, we
might learn a thing or two"_.

[DEFERRED: the two reports, as pull requests with a fix, once the user has a way to keep up with the
replies.]

**Etiquette, from their `CONTRIBUTING.md`:** pull requests are welcome without asking, small ones
preferred, and a major feature starts with an issue. So a small `helm_resource` fix with a test
fits; plans for the extensions start with an issue. `tilt-extensions` has no `CONTRIBUTING.md`; its
`README.md` was not read yet. Its last commit here is from 2026-11-18, to `helm_resource` itself.

**How they test**, read in the clones on 2026-12-23 (both are in the research library now):

- **tilt**: about 1,970 Go tests and 45 files with fakes; `make shorttest` leaves out by build tag
  what needs Docker. The integration tests build the real `tilt` and drive it as a program against
  small projects, one folder each, with a time limit and random free ports. CI has a Windows job,
  which runs the short tests only.
- **tilt-extensions**: 37 of 63 extensions have a `test/` folder: a `test.sh` that runs `tilt ci`
  and `tilt down` against a sample chart on a real kind cluster. `test.py --changed` runs only the
  changed ones. Its folder has a space in its name on purpose. **CI is Linux only**, which is how
  `py -3` stayed.

**Worth taking over:** a test folder with a space in its path; only the changed parts tested; whole
programs driven against tiny projects.

**`py -3` is in** `helm_resource/Tiltfile`, its test's `Tiltfile`, and `k8s_yaml_glob/Tiltfile`. One
helper that finds a Python could serve all three.

## Recommended direction

1. Fix at the source where possible: an upstream fix helps everybody and couples nothing.
2. Until then a project avoids what doesn't work everywhere, as that project does, and never tells
   people to install spowse for it.
3. Move that project's `cluster` tasks here once published ports have proven themselves, with the
   names of cluster, registry and ports as settings.
