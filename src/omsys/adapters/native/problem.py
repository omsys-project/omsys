"""The native case every adapter's solver reads, by its fields (ADR 0057, ADR 0070).

``translate`` writes it as JSON into the native case, next to a copy of the mesh. It
holds data only: values in SI, expression trees, region tags and solver choices. A
solver reads it; no source code is generated. Each backend adds its own fields.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import Field

from omsys.model.catalog import CATALOG_KEY, catalog_entries, in_range
from omsys.model.errors import Issue
from omsys.model.validation import out_of_range
from omsys.pipeline.interfaces import ExpressionConversion, Message

Value = float | ExpressionConversion
"""A value in SI, or an expression with its conversion to SI."""


class Table(Message):
    """A material property against the temperature, linear between the rows (ADR 0110)."""

    temperatures: list[float]
    """In kelvins, increasing."""
    values: list[float]


Property = Value | Table
"""A material property in SI: constant, a formula in the position and the temperature (the
variable T, in kelvins), or a table."""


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
MOTION_FIELDS = ("displacement", "velocity", "stress", "von_mises_stress")
"""Those of an elastic body in time (ADR 0119)."""
PLASTIC_FIELDS = (*ELASTICITY_FIELDS, "equivalent_plastic_strain")
"""Those of a body that yields (ADR 0122)."""
WEAK_FIELDS = ("solution",)
"""That of a weak form of the user's own (ADR 0129)."""


class ElasticCondition(Message):
    """A boundary condition of linear elasticity on the facets with one tag."""

    pointer: str
    region: str
    tag: int
    type: Literal["displacement", "symmetry", "traction", "pressure"]
    components: dict[Axis, Value] = Field(default_factory=dict)
    """Displacement (m) or traction (Pa) by axis; displacements left out are free,
    tractions left out are 0."""
    pressure: Value | None = None
    """Pressure (Pa) pushing on the boundary, for ``pressure``."""


class Elasticity(Message):
    """A solid: ``linear_elasticity``, ``hyperelasticity`` (ADR 0121), ``plasticity`` (ADR 0122)."""

    model: Literal["linear", "neo_hookean", "von_mises"] = "linear"
    plane: Literal["stress", "strain"] | None
    """On two-dimensional meshes, plane stress or plane strain; None in 3D."""
    body_force: dict[Axis, Value] = Field(default_factory=dict)
    initial_displacement: dict[Axis, Value] = Field(default_factory=dict)
    initial_velocity: dict[Axis, Value] = Field(default_factory=dict)
    """The state a run in time starts from (ADR 0119)."""
    temperature: Value | None = None
    """The body's temperature (K); None without thermal expansion (ADR 0108), and where
    ``temperature_file`` has it."""
    temperature_file: Path | None = None
    """The result file with the temperature another physics block computed (ADR 0109)."""
    reference_temperature: float = 0.0
    conditions: list[ElasticCondition] = Field(default_factory=list)


@dataclass(frozen=True)
class ElasticConstants:
    """The constants of Hooke's law in the form the solvers use (ADR 0066, ADR 0108).

    Each is a number, or what a solver computes with where the material varies: its own
    expression, or the value at one point (ADR 0110).
    """

    mu: Any
    lam: Any
    in_plane: Any
    """What multiplies tr(eps) in the mesh's own directions: lambda, but in plane stress."""
    thermal: Any
    """The stress in the mesh's own directions of one kelvin held back."""
    thermal_zz: Any
    """The same across the plane, in plane strain."""


def elastic_constants(
    E: Any, nu: Any, expansion: Any, plane: Literal["stress", "strain"] | None
) -> ElasticConstants:
    """Return the constants; in plane stress the free thickness lowers two of them."""
    mu = E / (2 * (1 + nu))
    lam = E * nu / ((1 + nu) * (1 - 2 * nu))
    held = (3 * lam + 2 * mu) * expansion
    free = 2 * mu / (lam + 2 * mu) if plane == "stress" else 1.0
    return ElasticConstants(mu, lam, lam * free, held * free, held)


class TimeSettings(Message):
    """Fixed-step time integration."""

    start: float
    end: float
    step: float
    scheme: Literal["implicit_euler", "bdf2", "crank_nicolson"]
    chosen_by: Literal["case", "default", "character", "retry"] = "case"
    """Who chose the scheme: the case, the backend's default, or omsys (ADR 0080)."""
    written: list[float] | None = None
    """The times to write results at; None for every step (ADR 0120)."""
    checkpoints: list[float] | None = None
    """The times to keep what a later run goes on from; None for never (ADR 0134)."""
    resume: float | None = None
    """The time to go on from, from the checkpoint in the native case."""
    adaptive: AdaptiveSettings | None = None


class AdaptiveSettings(Message):
    """Time steps that follow the error (ADR 0120)."""

    tolerance: float
    """The largest error of one step, in the unit of the field (K)."""
    min_step: float
    max_step: float


class LinearSolverSettings(Message):
    """The linear solver, after omsys's defaults are applied; recorded in the run record."""

    method: Literal["direct", "iterative"]
    preconditioner: Literal["none", "jacobi", "ilu", "amg"] | None
    relative_tolerance: float
    max_iterations: int
    chosen_by: Literal["case", "default", "character", "retry"]
    """Who chose the method: the case, the backend's default, or omsys from the
    mathematical character or as an alternative after a failure (ADR 0080)."""


class Domain(Message):
    """One domain of a physics, and the material it is made of (ADR 0111)."""

    region: str
    tag: int
    material: str
    """JSON pointer of the material in the case."""
    properties: dict[str, Property]
    """In SI, those of the physics that the material gives."""


class HeatBlock(Message):
    """What a ``heat_transfer`` block says of its own domains."""

    physics: str
    """JSON pointer of the block in the case."""
    tags: list[int]
    """Its domains."""
    source: Value | None = None
    initial_temperature: Value | None = None


class NewtonSettings(Message):
    """When Newton's iteration for a nonlinear problem stops (ADR 0110)."""

    relative_tolerance: float = 1e-10
    """Of the residual to the right-hand side of the linearised system."""
    absolute_tolerance: float = 0.0
    max_iterations: int = 50


class FormIntegral(Message):
    """One integral of a weak form (ADR 0129)."""

    pointer: str
    region: str
    tag: int
    boundary: bool
    """Whether it is over a boundary; otherwise it is over every domain of the problem."""
    integrand: str
    """As written and checked; ``omsys.model.weak_forms.parse_integrand`` gives its tree."""


class FormCondition(Message):
    """A prescribed value of the unknown of a weak form."""

    pointer: str
    region: str
    tag: int
    value: Value


class WeakProblem(Message):
    """A weak form of the user's own for one scalar unknown at rest (ADR 0129)."""

    coefficients: dict[str, float] = Field(default_factory=dict)
    """In SI."""
    integrals: list[FormIntegral] = Field(min_length=1)
    initial_guess: Value | None = None
    conditions: list[FormCondition] = Field(default_factory=list)

    @property
    def placed(self) -> list[FormIntegral | FormCondition]:
        """What needs a boundary of the mesh."""
        return [*self.conditions, *(i for i in self.integrals if i.boundary)]


class PhysicsProblem(Message):
    """Heat conduction, a solid or a weak form on a mesh.

    ``elasticity`` is set for a solid and ``weak`` for a weak form; otherwise the problem is
    heat conduction, with ``blocks`` and the fields after it.
    """

    mesh: str
    """Mesh file name, relative to the native case directory."""
    dimension: Literal[2, 3]
    physics: str
    """JSON pointer of the physics block in the case, for error messages."""
    domains: list[Domain] = Field(min_length=1)
    """Where the physics is solved, each part with its material (ADR 0111)."""
    elasticity: Elasticity | None = None
    weak: WeakProblem | None = None
    blocks: list[HeatBlock] = Field(default_factory=list)
    """The heat_transfer blocks solved together: one, or two as one system (ADR 0124)."""
    conditions: list[Condition] = Field(default_factory=list)
    time: TimeSettings | None = None
    linear: LinearSolverSettings
    nonlinear: NewtonSettings | None = None
    """Set for a nonlinear problem (ADR 0110)."""

    @property
    def boundary_conditions(
        self,
    ) -> Sequence[Condition | ElasticCondition | FormIntegral | FormCondition]:
        """What is given on boundaries, of whichever physics."""
        if self.weak is not None:
            return self.weak.placed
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


def start_conflict(pointer: str, apart: float) -> Issue:
    """Return the issue of a body whose initial displacement a condition does not hold at."""
    return Issue(
        "backend.start_conflict",
        pointer,
        f"at the start the initial displacement is up to {apart:g} m away from what this "
        "condition prescribes, so the body would jump there at once",
        found=f"{apart:g} m",
        fix="let the initial displacement meet the condition, or prescribe a displacement that "
        "starts from it and grows with t",
    )


def step_too_short(t: float, step: float, error: float, limits: AdaptiveSettings) -> Issue:
    """Return the issue of a step whose error is too large and that may not be shorter."""
    return Issue(
        "backend.step_too_short",
        "/solver/time/adaptive",
        f"at t = {t:g} s the shortest step allowed, {step:g} s, has an error of {error:.3g} K, and "
        f"{limits.tolerance:g} K is the tolerance",
        expected=f"at most {limits.tolerance:g} K",
        found=f"{error:.3g} K",
        fix="raise `tolerance`, lower `min_step`, or remove a jump from the conditions",
    )


def not_finite(pointer: str, what: str) -> Issue:
    """Return the issue of a value that is NaN or infinite: ``what`` names it."""
    return Issue("backend.non_finite_value", pointer, f"{what} is not a finite number")


class Placed(Protocol):
    """A condition of any physics: where it is in the case, and its region."""

    pointer: str
    region: str


def property_issue(
    physics: str, name: str, lowest: float, highest: float, pointer: str
) -> Issue | None:
    """Return the issue of a property whose values on the mesh the catalog does not allow."""
    (prop,) = (
        p
        for p in catalog_entries()[physics][CATALOG_KEY]["material_properties"]
        if p["name"] == name
    )
    for value in (lowest, highest):
        if not in_range(value, prop.get("range")):
            return out_of_range(pointer, prop, value, " at a mesh node")
    return None


def outside_table(table: Table, name: str, lowest: float, highest: float, pointer: str) -> Issue:
    """Return the issue of a solution whose temperature a property's table does not cover."""
    first, last = table.temperatures[0], table.temperatures[-1]
    return Issue(
        "backend.outside_table",
        f"{pointer}/table",
        f"the temperature goes from {lowest:g} K to {highest:g} K, and the table of {name} "
        f"covers {first:g} K to {last:g} K",
        expected=f"{first:g} K to {last:g} K",
        found=f"{lowest:g} K to {highest:g} K",
    )


def boundary_not_in_mesh(condition: Placed) -> Issue:
    """Return the issue of a condition that would be dropped: its region has no facets."""
    return Issue(
        "backend.boundary_not_in_mesh",
        f"{condition.pointer}/{'over' if isinstance(condition, FormIntegral) else 'boundary'}",
        f"the boundary {condition.region!r} has no facets in the mesh, so what is given "
        "there would have no effect",
        found=condition.region,
    )
