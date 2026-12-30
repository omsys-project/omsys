"""The native flow case the solver process reads, as ``problem.json`` (ADR 0084)."""

from __future__ import annotations

from pydantic import Field

from omsys.adapters.native.problem import Axis, Value
from omsys.pipeline.interfaces import Message

FLOW_FIELDS = ("velocity", "pressure")
"""The result fields the solver writes, one VTKHDF file each."""


class VelocityBoundary(Message):
    """The velocity prescribed on the facets with one physical-group tag."""

    pointer: str
    """JSON pointer of the condition in the case, for error messages."""
    region: str
    tag: int
    components: dict[Axis, Value]
    """Velocity (m/s) by axis; components left out are 0."""


class NonlinearSettings(Message):
    """When the SIMPLE iteration stops."""

    relative_tolerance: float
    """Largest initial residual of the velocity and pressure equations, as OpenFOAM
    normalises it."""
    max_iterations: int


class FlowProblem(Message):
    """Steady, laminar, incompressible flow on a mesh."""

    mesh: str
    """Mesh file name, relative to the native case directory."""
    dimension: int
    physics: str
    """JSON pointer of the physics block in the case, for error messages."""
    domain_tag: int
    density: float
    dynamic_viscosity: float
    conditions: list[VelocityBoundary] = Field(default_factory=list)
    nonlinear: NonlinearSettings
