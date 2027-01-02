"""Complete cases that ship with omsys, one for each way of giving a geometry (ADR 0100).

Each is a case file ``NAME.yaml`` with the geometry file it reads, if any, beside it.
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib.resources import files


@dataclass(frozen=True)
class Example:
    """A shipped case."""

    summary: str
    geometry: str | None = None
    """The name of its geometry file."""


EXAMPLES = {
    "shape": Example(
        "A built-in shape, with its own names for its sides: steady heat conduction in a wall."
    ),
    "parts": Example("Built-in shapes combined: a plate with a hole cut out, in plane stress."),
    "template": Example("A template of a common part: a quarter of a plate with a hole."),
    "geo_file": Example(
        "A Gmsh .geo file with physical groups: a plate with a hole in plane stress.",
        "plate_with_hole.geo",
    ),
    "step_file": Example(
        "A STEP file whose parts the case selects: a cantilever bar in 3D.", "bar.step"
    ),
    "oscillator": Example(
        "Ordinary differential equations without a geometry: a mass on a spring with a damper."
    ),
}


def read(file: str) -> str:
    """Return the text of a shipped file."""
    return files(__name__).joinpath(file).read_text("utf-8")
