"""The native case every adapter's solver reads, by its fields (ADR 0057, ADR 0070).

``translate`` writes it as JSON into the native case, next to a copy of the mesh. It
holds data only: values in SI, expression trees, region tags and solver choices. A
solver reads it; no source code is generated. Each backend adds its own fields.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from pydantic import Field

from omsys.model.errors import Issue
from omsys.pipeline.interfaces import ExpressionConversion, Message

Value = float | ExpressionConversion
"""A value in SI, or an expression with its conversion to SI."""


class Condition(Message):
    """A boundary condition on the facets with one physical-group tag."""

    pointer: str
    """JSON pointer of the condition in the case, for error messages."""
    region: str
    tag: int
    type: Literal["temperature", "heat_flux", "convection"]
    value: Value | None = None
    """Temperature (K) or heat flux into the domain (W/m²)."""
    coefficient: float | None = None
    """Heat transfer coefficient, W/(m²·K), for convection."""
    ambient: Value | None = None
    """Ambient temperature (K), for convection."""


Axis = Literal["x", "y", "z"]
HEAT_FIELDS = ("temperature",)
ELASTICITY_FIELDS = ("displacement", "stress", "von_mises_stress")
"""The result fields the solver writes, one VTKHDF file each (ADR 0057, ADR 0069)."""


class ElasticCondition(Message):
    """A boundary condition of linear elasticity on the facets with one tag."""

    pointer: str
    region: str
    tag: int
    type: Literal["displacement", "traction", "pressure"]
    components: dict[Axis, Value] = Field(default_factory=dict)
    """Displacement (m) or traction (Pa) by axis; displacements left out are free,
    tractions left out are 0."""
    pressure: Value | None = None
    """Pressure (Pa) pushing on the boundary, for ``pressure``."""


class Elasticity(Message):
    """Linear elasticity, for the ``linear_elasticity`` catalog entry (ADR 0066)."""

    youngs_modulus: float
    poisson_ratio: float
    plane: Literal["stress", "strain"] | None
    """On two-dimensional meshes, plane stress or plane strain; None in 3D."""
    body_force: dict[Axis, Value] = Field(default_factory=dict)
    temperature: Value | None = None
    """The body's temperature (K); None without thermal expansion (ADR 0108), and where
    ``temperature_file`` has it."""
    temperature_file: Path | None = None
    """The result file with the temperature another physics block computed (ADR 0109)."""
    reference_temperature: float = 0.0
    thermal_expansion: float = 0.0
    """The coefficient of linear thermal expansion, 1/K."""
    conditions: list[ElasticCondition] = Field(default_factory=list)


@dataclass(frozen=True)
class ElasticConstants:
    """The constants of Hooke's law in the form the solvers use (ADR 0066, ADR 0108)."""

    mu: float
    lam: float
    in_plane: float
    """What multiplies tr(eps) in the mesh's own directions: lambda, but in plane stress."""
    thermal: float
    """The stress in the mesh's own directions of one kelvin held back."""
    thermal_zz: float
    """The same across the plane, in plane strain."""


def elastic_constants(elasticity: Elasticity) -> ElasticConstants:
    """Return the constants; in plane stress the free thickness lowers two of them."""
    E, nu = elasticity.youngs_modulus, elasticity.poisson_ratio
    mu = E / (2 * (1 + nu))
    lam = E * nu / ((1 + nu) * (1 - 2 * nu))
    held = (3 * lam + 2 * mu) * elasticity.thermal_expansion
    free = 2 * mu / (lam + 2 * mu) if elasticity.plane == "stress" else 1.0
    return ElasticConstants(mu, lam, lam * free, held * free, held)


class TimeSettings(Message):
    """Fixed-step time integration."""

    start: float
    end: float
    step: float
    scheme: Literal["implicit_euler", "bdf2", "crank_nicolson"]
    chosen_by: Literal["case", "default", "character", "retry"] = "case"
    """Who chose the scheme: the case, the backend's default, or omsys (ADR 0080)."""


class LinearSolverSettings(Message):
    """The linear solver, after omsys's defaults are applied; recorded in the run record."""

    method: Literal["direct", "iterative"]
    preconditioner: Literal["none", "jacobi", "ilu", "amg"] | None
    relative_tolerance: float
    max_iterations: int
    chosen_by: Literal["case", "default", "character", "retry"]
    """Who chose the method: the case, the backend's default, or omsys from the
    mathematical character or as an alternative after a failure (ADR 0080)."""


class PhysicsProblem(Message):
    """Heat conduction or linear elasticity on a mesh.

    ``elasticity`` is set for linear elasticity; otherwise the problem is heat
    conduction, with ``conductivity`` and the fields after it.
    """

    mesh: str
    """Mesh file name, relative to the native case directory."""
    dimension: Literal[2, 3]
    physics: str
    """JSON pointer of the physics block in the case, for error messages."""
    domain_region: str
    domain_tag: int
    elasticity: Elasticity | None = None
    conductivity: float | None = None
    density: float | None = None
    specific_heat: float | None = None
    source: Value | None = None
    initial_temperature: Value | None = None
    conditions: list[Condition] = Field(default_factory=list)
    time: TimeSettings | None = None
    linear: LinearSolverSettings

    @property
    def boundary_conditions(self) -> Sequence[Condition | ElasticCondition]:
        """The boundary conditions, of either physics."""
        return self.conditions if self.elasticity is None else self.elasticity.conditions


def sliding(pointer: str, free: list[str]) -> Issue:
    """Return the issue of an elastic body whose displacement no boundary holds along ``free``.

    The body could slide that way, so the displacement is not determined.
    """
    return Issue(
        "backend.not_well_posed",
        pointer,
        "no boundary prescribes the displacement along "
        + " or ".join(free)
        + ", so the body is free to move that way and the displacement is not determined",
        found=", ".join(free),
        fix="add a displacement condition with " + ", ".join(f"`{a}`" for a in free),
    )


def not_finite(pointer: str, what: str) -> Issue:
    """Return the issue of a value that is NaN or infinite: ``what`` names it."""
    return Issue("backend.non_finite_value", pointer, f"{what} is not a finite number")


class Placed(Protocol):
    """A condition of any physics: where it is in the case, and its region."""

    pointer: str
    region: str


def boundary_not_in_mesh(condition: Placed) -> Issue:
    """Return the issue of a condition that would be dropped: its region has no facets."""
    return Issue(
        "backend.boundary_not_in_mesh",
        f"{condition.pointer}/boundary",
        f"the boundary {condition.region!r} has no facets in the mesh, so its condition "
        "would have no effect",
        found=condition.region,
    )
