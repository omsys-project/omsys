"""Build preCICE and its OpenFOAM adapter for the container OpenFOAM runs in (ADR 0094).

OpenCFD's image has neither. `pixi run openfoam-precice` builds both in a container, against
the same OpenFOAM release, and puts the libraries into the `openfoam` environment, from where
a coupled run mounts them into the unmodified image. What is built is kept in ``.cache``,
named by what it was built from.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

from omsys.adapters.openfoam.container import PRECICE_FOLDER, docker_command

ROOT = Path(__file__).resolve().parent.parent
CONTEXT = ROOT / "tools" / "openfoam_precice"
COMMITS = {
    "PRECICE_COMMIT": "e72f2ffe90094fa3516aee4f5115fb38a65543e9",
    "ADAPTER_COMMIT": "0801887b958f3101389cb719838dc8fc864d5369",
}
"""The commits that the tags v3.5.0 of preCICE and v1.4.0 of the adapter name."""


def main() -> None:
    """Build the libraries unless they are cached, and install them."""
    docker = docker_command()
    if docker is None:
        raise SystemExit("no `docker` command was found")
    asked = [docker, "version", "--format", "{{.Server.Arch}}"]
    platform = subprocess.run(asked, capture_output=True, check=True, text=True).stdout.strip()
    text = (CONTEXT / "Dockerfile").read_text("utf-8") + repr(sorted(COMMITS.items())) + platform
    key = hashlib.sha256(text.encode()).hexdigest()[:16]
    cached = ROOT / ".cache" / "openfoam-precice" / f"{platform}-{key}"
    if not cached.is_dir():
        partial = cached.with_name(f"{cached.name}.partial")
        shutil.rmtree(partial, ignore_errors=True)
        partial.mkdir(parents=True)
        arguments = [f"--build-arg={name}={value}" for name, value in COMMITS.items()]
        command = [docker, "build", f"--output=type=local,dest={partial}", *arguments, str(CONTEXT)]
        subprocess.run(command, check=True, env={**os.environ, "DOCKER_BUILDKIT": "1"})
        partial.rename(cached)
    shutil.rmtree(PRECICE_FOLDER, ignore_errors=True)
    shutil.copytree(cached, PRECICE_FOLDER)
    print(f"preCICE's libraries for OpenFOAM are in {PRECICE_FOLDER}")


if __name__ == "__main__":
    main()
