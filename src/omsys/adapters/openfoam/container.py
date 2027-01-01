"""Running OpenFOAM in its official container image, and stopping it (ADR 0084).

The image is pinned by digest and never pulled by a run. The container has no network
and sees one folder, the OpenFOAM case. It ends with the process that started it: its
script stops the solver when its standard input closes, which happens however that
process dies, and ``timeout`` stops it at the wall time in any event.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from omsys.model.errors import Issue

OPENFOAM_VERSION = "v2512"
IMAGE = (
    "opencfd/openfoam-run@sha256:707421ab7d1e5201d86723945a6649490e292a0c46ed03d36982449e6b3b7243"
)
"""OpenCFD's run-time image, ``opencfd/openfoam-run:2512``, for linux/amd64 and linux/arm64."""

DOCKER_VARIABLE = "OMSYS_DOCKER"
"""Names the ``docker`` command to use, when it is not on the PATH."""
_PLACES = (
    "/usr/local/bin/docker",
    "/opt/homebrew/bin/docker",
    "/Applications/Docker.app/Contents/Resources/bin/docker",
)
"""Where Docker is installed when the PATH does not name it, as in a desktop app."""

LABEL = "omsys.openfoam"
"""Label of every container omsys starts; its value is the case folder."""

QUERY_TIMEOUT = 20.0
"""Seconds Docker has to answer a question about itself."""

_SCRIPT = f"""
source /usr/lib/openfoam/openfoam{OPENFOAM_VERSION[1:]}/etc/bashrc > /dev/null 2>&1
exec 3<&0
( checkMesh > checkMesh.log 2>&1; exec "$1" > "$1.log" 2>&1 ) < /dev/null &
work=$!
( cat <&3 > /dev/null; kill -9 -1 ) &
wait $work
"""
"""``kill -9 -1`` reaches every process in the container but this shell, which then ends."""


def docker_command() -> str | None:
    """Return the ``docker`` command, or None when none is installed."""
    named = os.environ.get(DOCKER_VARIABLE)
    if named:
        return shutil.which(named)
    found = shutil.which("docker")
    if found is not None:
        return found
    return next((place for place in _PLACES if os.access(place, os.X_OK)), None)


def _ask(*arguments: str) -> tuple[bool, str]:
    """Run a short ``docker`` command; return whether it worked, and what it said."""
    docker = docker_command()
    if docker is None:
        return False, "no `docker` command was found"
    try:
        done = subprocess.run(
            [docker, *arguments],
            capture_output=True,
            check=False,
            stdin=subprocess.DEVNULL,
            text=True,
            timeout=QUERY_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError) as err:
        return False, str(err)
    said = (done.stdout if done.returncode == 0 else done.stderr).strip()
    return done.returncode == 0, said or f"exit status {done.returncode}"


def unavailable() -> Issue | None:
    """Return why OpenFOAM's container cannot start here, or None when it can."""
    if docker_command() is None:
        return Issue(
            "openfoam.docker_unavailable",
            "",
            "OpenFOAM runs in a container, and no `docker` command was found",
            fix=f"install Docker, or name its command in {DOCKER_VARIABLE}",
        )
    running, said = _ask("version", "--format", "{{.Server.Version}}")
    if not running:
        return Issue(
            "openfoam.docker_unavailable",
            "",
            f"OpenFOAM runs in a container, and Docker does not answer: {said}",
            fix="start Docker",
        )
    present, _ = _ask("image", "inspect", IMAGE, "--format", "{{.Id}}")
    if not present:
        return Issue(
            "openfoam.image_missing",
            "",
            f"the OpenFOAM image {IMAGE} is not on this machine",
            found=IMAGE,
            fix=f"download it: docker pull {IMAGE}",
        )
    return None


def image_platform() -> str:
    """Return the platform of the image on this machine, such as ``linux/arm64``."""
    known, said = _ask("image", "inspect", IMAGE, "--format", "{{.Os}}/{{.Architecture}}")
    return said if known else "unknown"


def _user() -> list[str]:
    """Return the option that makes the container write its files as this user.

    Rootless Docker maps the container's root to this user, and any other user to one that
    cannot write to the case.
    """
    known, said = _ask("info", "--format", "{{json .SecurityOptions}}")
    if known and "name=rootless" in said:
        return []
    return [f"--user={os.getuid()}:{os.getgid()}"]


def _mount(directory: Path) -> str:
    source = f"source={directory}".replace('"', '""')
    return f'type=bind,"{source}",target=/case'


def run_openfoam(directory: Path, application: str, wall_time: float | None) -> int:
    """Check the mesh and run ``application`` on the case in ``directory``; return its status.

    Their output goes to ``checkMesh.log`` and ``<application>.log`` there.
    """
    docker = docker_command()
    if docker is None:
        raise FileNotFoundError("no `docker` command was found")
    limit = [] if wall_time is None else ["timeout", "--signal=KILL", f"{wall_time:.3f}"]
    command = [docker, "run", "--rm", "--interactive", "--pull=never", "--network=none"]
    command += ["--cap-drop=ALL", "--security-opt=no-new-privileges"]
    command += [*_user(), f"--label={LABEL}={directory}"]
    command += [f"--mount={_mount(directory)}", "--workdir=/case", "--entrypoint="]
    command += [IMAGE, *limit, "/bin/bash", "-c", _SCRIPT, "omsys", application]
    with subprocess.Popen(command, stdin=subprocess.PIPE) as process:
        # Nothing is written to the pipe; it closes when this process ends, however it does.
        return process.wait()
