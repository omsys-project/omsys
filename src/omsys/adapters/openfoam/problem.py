"""The native flow cases the solver process reads, as ``problem.json`` (ADR 0084, ADR 0093)."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from omsys.adapters.native.problem import Axis, TimeSettings, Value
from omsys.pipeline.interfaces import CouplingPart, Message

FLOW_FIELDS = ("velocity", "pressure")
THERMAL_FIELDS = ("velocity", "pressure", "temperature")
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
    """When the SIMPLE iteration stops, or the PIMPLE iteration of each time step."""

    relative_tolerance: float
    """Largest initial residual of the equations, as OpenFOAM normalises it."""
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


class FlowBoundary(Message):
    """The condition on the flow on the facets with one physical-group tag."""

    pointer: str
    """JSON pointer of the condition in the case, for error messages."""
    region: str
    tag: int
    type: Literal["velocity", "slip", "pressure"]
    components: dict[Axis, Value] = Field(default_factory=dict)
    """Velocity (m/s) by axis, for ``velocity``; components left out are 0."""
    pressure: Value | None = None
    """Pressure (Pa), for ``pressure``."""


class HeatBoundary(Message):
    """The condition on the heat on the facets with one physical-group tag."""

    pointer: str
    region: str
    tag: int
    type: Literal["temperature", "heat_flux"]
    value: Value
    """Temperature (K), or heat flux into the domain (W/m²)."""


class ThermalFlowProblem(Message):
    """Transient, laminar, incompressible flow that carries heat, on a mesh (ADR 0093)."""

    mesh: str
    dimension: int
    physics: str
    domain_tag: int
    density: float
    dynamic_viscosity: float
    conductivity: float
    specific_heat: float
    conditions: list[FlowBoundary]
    """One for every boundary."""
    heat: list[HeatBoundary] = Field(default_factory=list)
    initial_velocity: dict[Axis, Value] = Field(default_factory=dict)
    initial_temperature: Value
    time: TimeSettings
    nonlinear: NonlinearSettings
    coupling: CouplingPart | None = None
    interface_tag: int | None = None
    """The physical group of the interface, in a coupled run."""
