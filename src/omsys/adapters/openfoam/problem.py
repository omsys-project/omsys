"""The native flow cases the solver process reads, as ``problem.json`` (ADR 0084, ADR 0093)."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from omsys.adapters.native.problem import Axis, TimeSettings, Value
from omsys.pipeline.interfaces import CouplingPart, Message

FLOW_FIELDS = ("velocity", "pressure")
MOVING_FIELDS = (*FLOW_FIELDS, "mesh_displacement")
"""Those of a flow whose boundary a solid moves (ADR 0125)."""
THERMAL_FIELDS = ("velocity", "pressure", "temperature")
"""The result fields the solver writes, one VTKHDF file each."""


class FlowBoundary(Message):
    """The condition on the flow on the facets with one physical-group tag."""

    pointer: str
    """JSON pointer of the condition in the case, for error messages."""
    region: str
    tag: int
    type: Literal["velocity", "slip", "pressure", "moving"]
    """``moving``: the other solver of a coupled run moves the boundary, and the fluid on it."""
    components: dict[Axis, Value] = Field(default_factory=dict)
    """Velocity (m/s) by axis, for ``velocity``; components left out are 0."""
    pressure: Value | None = None
    """Pressure (Pa), for ``pressure``."""


class NonlinearSettings(Message):
    """When the SIMPLE iteration stops, or the PIMPLE iteration of each time step."""

    relative_tolerance: float
    """Largest initial residual of the equations, as OpenFOAM normalises it."""
    max_iterations: int


class FlowProblem(Message):
    """Laminar, incompressible flow on a mesh: steady, or in time (ADR 0112)."""

    mesh: str
    """Mesh file name, relative to the native case directory."""
    dimension: int
    physics: str
    """JSON pointer of the physics block in the case, for error messages."""
    domain_tag: int
    density: float
    dynamic_viscosity: float
    conditions: list[FlowBoundary]
    """One for every boundary."""
    initial_velocity: dict[Axis, Value] = Field(default_factory=dict)
    time: TimeSettings | None = None
    """None for a steady flow, which has no start either."""
    nonlinear: NonlinearSettings
    coupling: CouplingPart | None = None
    interface_tag: int | None = None
    """The physical group of the interface, in a coupled run."""

    @property
    def moving(self) -> bool:
        """Return whether the other solver of a coupled run moves the interface."""
        return self.coupling is not None and "displacement" in self.coupling.takes


class HeatBoundary(Message):
    """The condition on the heat on the facets with one physical-group tag."""

    pointer: str
    region: str
    tag: int
    type: Literal["temperature", "heat_flux"]
    value: Value
    """Temperature (K), or heat flux into the domain (W/m²)."""


class ThermalFlowProblem(FlowProblem):
    """Transient flow that carries heat (ADR 0093)."""

    conductivity: float
    specific_heat: float
    heat: list[HeatBoundary] = Field(default_factory=list)
    initial_temperature: Value
    gravity: tuple[float, float, float] | None = None
    """The acceleration (m/s²) that makes warm fluid rise; None without buoyancy (ADR 0113)."""
    expansion: float = 0.0
    """The coefficient of volumetric thermal expansion, 1/K."""
    reference_temperature: float = 0.0
    """The temperature (K) without buoyancy."""
