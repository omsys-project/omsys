"""Finding the Python of an adapter's own environment (ADR 0012, ADR 0052)."""

from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path


def environment_python(name: str, variable: str) -> list[str]:
    """Return the command that starts Python in the environment ``name``.

    The variable ``variable`` names it (a path, or a command such as
    ``pixi run -e NAME python``); otherwise the ``NAME`` pixi environment of this
    checkout, if installed; otherwise the current interpreter, which still runs as a
    separate process from omsys's own.
    """
    explicit = os.environ.get(variable)
    if explicit:
        return shlex.split(explicit)
    for parent in Path(__file__).resolve().parents:
        candidate = parent / ".pixi" / "envs" / name / "bin" / "python"
        if candidate.exists():
            return [str(candidate)]
    return [sys.executable]
