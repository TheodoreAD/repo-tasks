"""Every task module this package ships is importable directly (`from repo_tasks import quality`)
for a consumer that wants to hand-pick a subset, but `ns` is the recommended default: a
ready-made root Collection with every module already nested under its own name, so a consumer's
`tasks.py` only ever needs `from repo_tasks import ns` — no per-repo `add_collection` boilerplate,
and no consumer-side change needed when a new module (helm, ...) ships here."""

from invoke import Collection

from . import (
    agents,
    ci,
    configs,
    configure,
    consumers,
    dev_env,
    direnv,
    dist,
    docker,
    docs,
    doctor,
    gitflow,
    helm,
    imports,
    javascript,
    positionals,
    protect,
    quality,
    release,
    runner,
    selfinstall,
    semver,
    tasklist,
    testing,
    trunkflow,
    typecheck,
    version,
)
from . import deps as deps_module
from . import venv as venv_module

# Before any task runs, so every `shutil.which` and `c.run` sees the project's own tools whichever
# `inv` was started. A no-op where the venv is already active.
_ = venv_module.expose_project_venv()

# Unnested, unlike every other module below — the one command anything outside this package
# should ever need to depend on by name (see configure.py). Mirrors power-user-linux-setup's own
# `namespace = Collection(setup.setup, ...)` pattern for its single top-level entrypoint. Passed
# to the constructor, not `ns.add_task()` — invoke's `@task` decorator has no type stub, so
# a type checker falls back to the plain undecorated function signature for anything decorated with it;
# the constructor's `*args: Any` tolerates that, `add_task`'s `task: Task` parameter doesn't.
#
# `tasklist.show` is `inv help`, and the collection's default task: it is what a bare `inv` runs. A
# consumer that hand-builds its own root lists it in the same constructor and gets the same bare `inv`;
# one that already has a default task of its own gets invoke's "cannot be the default" at import, which
# is the loud answer to a choice only it can make.
ns: Collection = Collection(configure.configure, doctor.doctor, tasklist.show)
ns.add_collection(Collection.from_module(quality), name="quality")
ns.add_collection(Collection.from_module(testing), name="test")
ns.add_collection(Collection.from_module(version), name="version")
ns.add_collection(Collection.from_module(semver), name="semver")
ns.add_collection(Collection.from_module(protect), name="protect")
ns.add_collection(Collection.from_module(gitflow), name="gitflow")
ns.add_collection(Collection.from_module(trunkflow), name="trunkflow")
ns.add_collection(Collection.from_module(release), name="release")
ns.add_collection(Collection.from_module(dev_env), name="dev_env")
ns.add_collection(Collection.from_module(docs), name="docs")
ns.add_collection(Collection.from_module(venv_module), name="venv")
ns.add_collection(Collection.from_module(deps_module), name="deps")
ns.add_collection(Collection.from_module(direnv), name="direnv")
ns.add_collection(Collection.from_module(ci), name="ci")
ns.add_collection(Collection.from_module(agents), name="agents")
ns.add_collection(Collection.from_module(dist), name="dist")
ns.add_collection(Collection.from_module(docker), name="docker")
ns.add_collection(Collection.from_module(helm), name="helm")
ns.add_collection(Collection.from_module(imports), name="imports")
ns.add_collection(Collection.from_module(javascript), name="javascript")
ns.add_collection(Collection.from_module(configs), name="configs")
ns.add_collection(Collection.from_module(typecheck), name="typecheck")
# Nested like the rest, so it ships to every consumer rather than only to this repo. Harmless
# there and deliberate: a consumer declares no `[[consumer]]` entries, so the task says it has
# nothing to measure and exits 0 — the same shape as every other task here that no-ops cleanly
# when the artifact kind it owns is absent.
ns.add_collection(Collection.from_module(consumers), name="consumers")
ns.add_collection(Collection.from_module(selfinstall), name="repo_tasks")

# Report mode, and nothing at all when it is off: with REPO_TASKS_RUN_REPORT unset this package
# never touches invoke's config, so `inv` behaves exactly as invoke documents. Swapping
# `runners.local` is invoke's own extension point — `Context.run` builds its runner from that key —
# so one line reaches every `c.run` in the package with no call-site changes.
#
# This reaches `ns` and nothing else, which is the whole of what it can reach: a consumer that
# hand-builds its own root Collection calls `runner.configure` on that object itself, or stays on
# stock invoke with nothing saying so. See runner.py and contributing/quality-gate.md.
runner.configure(ns)

# `inv <task> --help` for a task with a required argument, which invoke would run. Installed on the
# tasks themselves, so a consumer that hand-builds its own root gets it with no call. See positionals.py.
positionals.install(ns)
# The same shape, for the same reason: `docs.generate` renders a table of every task and what it
# needs, and a module inside the collection cannot import the collection. Handed over here, on the
# first line where it is complete. A consumer hand-building its own root Collection registers that
# object itself if it carries a generated block — without the call, generation says so rather than
# rendering a table of half a namespace.
docs.register_root(ns)
