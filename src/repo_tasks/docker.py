"""Docker image build/push/release tasks. Registry, image name, and Dockerfile path always come
from projects.discover_docker_images (repo-tasks.toml's [[docker]] entries, or the zero-config
Dockerfile-at-root default) — never hardcoded here, so the task logic stays identical across every
consumer repo even though image names/registries legitimately differ per repo."""

from invoke import Collection, Context, task

from .interactive import run_interactive
from .projects import DockerImage, discover_docker_images
from .refusal import Refusal
from .requirements import DOCKER, NETWORK, requires
from .version import Version, current_version, set_dev

_NO_IMAGES = "no repo-tasks.toml [[docker]] entries and no root Dockerfile — nothing to do"


def registry_host(image: str) -> str:
    """The registry `docker login` has to name, from an image reference. Docker's own rule: the
    first path segment is a registry only when it looks like a host — it contains a dot or a port,
    or it is exactly `localhost`. Anything else is a Docker Hub namespace, and Docker Hub is what a
    bare `docker login` targets.

    Public because `helm.py` asks the same question of every [[docker]] entry, to say when a chart
    registry shares a host with an image registry — and a second copy of this rule there is exactly
    what would drift."""
    first, _, rest = image.partition("/")
    if rest and ("." in first or ":" in first or first == "localhost"):
        return first
    return "docker.io"


def _resolve_image(c: Context, project: str | None) -> DockerImage | None:
    """The image to act on, or None when the repo has no images at all — tasks no-op cleanly on
    None (an imageless repo is a normal state, so a composite can wire these unconditionally), but
    an explicit --project naming nothing is an error, never a guess. Same shape as helm.py."""
    images = discover_docker_images(c)
    if project is not None:
        images = [i for i in images if i.name == project]
        if not images:
            raise Refusal(f"no docker image found for project {project!r}")
        return images[0]
    return images[0] if images else None


@requires(DOCKER)
@task(
    help={
        "project": "Image to build (default: the sole/first discovered image)",
        "tag": "Tag override (default: the image's group's current version)",
        "platforms": "Comma-separated platform list (e.g. linux/amd64,linux/arm64) — opts into "
        "docker buildx, which pushes as part of build itself (no separate push step for this path)",
        "dev": "Build a dev-build tag (X.Y.Z-dev.N.gHASH) — rewrites the working tree's version first, uncommitted",
    }
)
def build(
    c: Context, project: str | None = None, tag: str | None = None, platforms: str | None = None, dev: bool = False
):
    """Build a docker image (docker build, or docker buildx build --push when platforms is
    given — buildx can't --load a multi-platform result into local docker images). The default
    tag is the group's version in its SemVer spelling (`1.1.0-rc.1` for `1.1.0rc1`). No-ops
    cleanly in a repo with no images."""
    image = _resolve_image(c, project)
    if image is None:
        print(f"[docker.build] {_NO_IMAGES}")
        return
    if dev:
        set_dev(c, group=image.group)
    resolved_tag = tag or Version.parse(current_version(c, group=image.group)).semver()
    target = f"{image.image}:{resolved_tag}"
    # Forward slashes whatever the platform: `str(Path)` is `examples\sample\Dockerfile` on Windows,
    # which is not what any doc, test or pasted command in this family spells.
    build_args = f"-t {target} -f {image.dockerfile.as_posix()} {image.path.as_posix()}"
    if platforms:
        cmd = f"docker buildx build --platform {platforms} {build_args} --push"
    else:
        cmd = f"docker build {build_args}"
    c.run(cmd, echo=True)


@requires(DOCKER)
@task(help={"project": "Image to check (default: every discovered image)"})
def check(c: Context, project: str | None = None):
    """Run BuildKit's own build checks (`docker build --check`) over each discovered image's
    Dockerfile. They cover build semantics and casing rules hadolint does not look at. It needs a
    reachable Docker daemon and the network behind it.

    The rules are `FromAsCasing`, `StageNameCasing`, `LegacyKeyValueFormat`, `UndefinedVar`,
    `CopyIgnoredFile` and `SecretsUsedInArgOrEnv`. It resolves base-image metadata and evaluates
    the build graph, which is why the daemon and the network. That is also why this is standalone
    and hadolint is the gate step, rather than either replacing the other:
    `quality.dockerfile-check` has to run offline in every consumer, and this cannot.
    tests/integration/ is what runs it against this repo's own images.

    No-ops cleanly in a repo with no images. `--check` builds nothing and writes no image; it
    reports the findings and exits non-zero if there are any."""
    if project is None:
        # Every image, unlike build/push/release, which act on one. Checking is cheap and reporting
        # only the first repo's findings would be a check that quietly ignores half the repo.
        images = discover_docker_images(c)
    else:
        one = _resolve_image(c, project)
        images = [one] if one is not None else []
    if not images:
        print(f"[docker.check] {_NO_IMAGES}")
        return
    for image in images:
        c.run(f"docker build --check -f {image.dockerfile.as_posix()} {image.path.as_posix()}", echo=True)


@requires(DOCKER)
@task(
    help={
        "project": "Image to push (default: the sole/first discovered image)",
        "tag": "Tag override (default: the image's group's current version)",
    }
)
def push(c: Context, project: str | None = None, tag: str | None = None):
    """Push a docker image (docker push). Single-arch path only — a multi-platform build already
    pushed as part of build itself. No-ops cleanly in a repo with no images."""
    image = _resolve_image(c, project)
    if image is None:
        print(f"[docker.push] {_NO_IMAGES}")
        return
    resolved_tag = tag or Version.parse(current_version(c, group=image.group)).semver()
    c.run(f"docker push {image.image}:{resolved_tag}", echo=True)


@requires(DOCKER)
@task(help={"project": "Image to release (default: the sole/first discovered image)"})
def release(c: Context, project: str | None = None):
    """Build and push an image tagged with its group's current version, plus `latest` for a final
    version only.

    A pre-release (rc or dev build) is opt-in for whoever pulls it, the same way helm and pip treat
    theirs, and `latest` is the one tag that opts everyone in. No-ops cleanly, as one unit, in a
    repo with no images."""
    image = _resolve_image(c, project)
    if image is None:
        print(f"[docker.release] {_NO_IMAGES}")
        return
    version = Version.parse(current_version(c, group=image.group))
    tag = version.semver()
    build(c, project=project, tag=tag)
    push(c, project=project, tag=tag)
    if not version.is_final:
        print(f"[docker.release] {tag} is a pre-release — not tagged latest")
        return
    c.run(f"docker tag {image.image}:{tag} {image.image}:latest", echo=True)
    push(c, project=project, tag="latest")


# set_dev is imported for the --dev flag; an explicit collection keeps it from being published a
# second time as docker.set-dev (contributing/task-module-conventions.md).
@requires(DOCKER, NETWORK)
@task(help={"project": "Image whose registry to log in to (default: the sole/first discovered image)"})
def login(c: Context, project: str | None = None):
    """Log in to the registry an image pushes to (docker login), prompting for the credentials.

    This task never reads, stores, forwards or echoes a credential — docker prompts for it, and
    where `~/.docker/config.json` names a `credsStore` docker's own helper puts it in the OS
    secret store. The only thing being automated is the registry host, which comes from
    repo-tasks.toml rather than being retyped. No-ops cleanly in a repo with no images.

    Runs as a plain subprocess with the real terminal attached, never through `c.run` — with or
    without `pty=True`, invoke cannot forward a typed password on Python 3.14 and races the child
    for it on every earlier version. `interactive.py` has both causes."""
    image = _resolve_image(c, project)
    if image is None:
        print(f"[docker.login] {_NO_IMAGES}")
        return
    run_interactive(f"docker login {registry_host(image.image)}")


@task(help={"project": "Image entry whose registry to log out of (default: the only one)"})
def logout(c: Context, project: str | None = None):
    """Remove the credential `docker.login` stored for an image's registry (docker logout).

    Erases it from wherever docker keeps it — the OS secret store under a `credsStore`, or the
    config file otherwise — and deletes the host's `auths` entry. **Local only: it does not revoke
    the token.** A leaked or retired token is revoked where it was issued (GitHub's token settings
    for ghcr.io), and this task cannot reach that.

    **On a registry helm also uses, this ends helm's access too**, by either of two routes: helm
    reads docker's store as a fallback, and where both configs name the same `credsStore` the
    keyring holds one entry per host that both tools share. `helm.logout` says the same from its
    side; for a shared host, run both.

    docker prints "Removing login credentials" and exits 0 whether or not a credential was there,
    so that line is not evidence one existed. Nothing is prompted, so this runs through `c.run`."""
    image = _resolve_image(c, project)
    if image is None:
        print(f"[docker.logout] {_NO_IMAGES}")
        return
    c.run(f"docker logout {registry_host(image.image)}", echo=True)


ns: Collection = Collection(check, build, push, release, login, logout)
