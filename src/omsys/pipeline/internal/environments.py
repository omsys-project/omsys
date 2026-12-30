"""What is installed in an environment, for the run record (ADR 0012, ADR 0058).

A fixed script runs in the environment's own Python and lists its conda packages
(from ``conda-meta``) and Python distributions. The list is saved beside
``run.json`` and its SHA-256 goes into the record, so a run names exactly what it
ran with, whether or not a lockfile is at hand. Paths, user names and environment
variables are never recorded.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from omsys.pipeline.internal.runner import Environment

_SCRIPT = r"""
import importlib.metadata, json, pathlib, platform, sys
packages = []
for meta in sorted(pathlib.Path(sys.prefix, "conda-meta").glob("*.json")):
    try:
        record = json.loads(meta.read_text("utf-8"))
        packages.append(f"conda {record['name']}={record['version']}={record['build']}")
    except (OSError, ValueError, KeyError):
        packages.append(f"conda ? {meta.name}")
for dist in importlib.metadata.distributions():
    name = dist.metadata["Name"]
    if name:
        packages.append(f"python {name}=={dist.version}")
json.dump({
    "python": platform.python_version(),
    "platform": f"{sys.platform}-{platform.machine()}",
    "packages": sorted(set(packages)),
}, sys.stdout)
"""


class EnvironmentRecord(BaseModel):
    """An environment a run used, identified by what was installed in it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    kind: Literal["packages"] = "packages"
    """How the environment is identified. The container image an engine runs in is recorded
    by its backend, in ``backend.settings`` (ADR 0084)."""
    python: str
    platform: str
    packages: int
    """Number of packages listed."""
    sha256: str
    """SHA-256 of the package list file."""
    file: str
    """The package list, relative to the run directory."""


class EnvironmentNotDescribed(Exception):
    """The environment's Python could not describe it."""


def describe_environment(environment: Environment, run_directory: Path) -> EnvironmentRecord:
    """List what ``environment`` holds into ``environments/<name>.txt`` and record it."""
    command = [*environment.python, "-I", "-c", _SCRIPT]
    completed = subprocess.run(command, capture_output=True, check=False, timeout=120, text=True)
    if completed.returncode != 0:
        last = completed.stderr.strip().splitlines()[-1:]
        raise EnvironmentNotDescribed(last[0] if last else f"exit status {completed.returncode}")
    found = json.loads(completed.stdout)
    text = "".join(f"{line}\n" for line in found["packages"])
    relative = Path("environments") / f"{environment.name}.txt"
    path = run_directory / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return EnvironmentRecord(
        name=environment.name,
        python=found["python"],
        platform=found["platform"],
        packages=len(found["packages"]),
        sha256=hashlib.sha256(text.encode()).hexdigest(),
        file=relative.as_posix(),
    )
