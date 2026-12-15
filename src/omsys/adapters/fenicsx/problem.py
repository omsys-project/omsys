"""The native case of the FEniCSx backend: ``problem.json`` (ADR 0057).

``translate`` writes everything the solver needs into this one inspectable file,
next to a copy of the mesh. It holds data only: values in SI, expression trees,
region tags and solver choices. The solver reads it; no source code is generated.
"""

from __future__ import annotations

from typing import Any, Literal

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
    conditions: list[ElasticCondition] = Field(default_factory=list)


class TimeSettings(Message):
    """Fixed-step time integration."""

    start: float
    end: float
    step: float
    scheme: Literal["implicit_euler", "bdf2", "crank_nicolson"]


class LinearSolverSettings(Message):
    """The linear solver, after omsys's defaults are applied; recorded in the run record."""

    method: Literal["direct", "iterative"]
    preconditioner: Literal["none", "jacobi", "ilu", "amg"] | None
    relative_tolerance: float
    max_iterations: int
    chosen_by: Literal["case", "default"]
    """Whether the case set the method or omsys chose it."""


class FenicsxProblem(Message):
    """Heat conduction or linear elasticity on a mesh, as the FEniCSx solver reads it.

    ``elasticity`` is set for linear elasticity; otherwise the problem is heat
    conduction, with ``conductivity`` and the fields after it.
    """

    format: Literal["omsys-fenicsx/v1"] = "omsys-fenicsx/v1"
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
    petsc_options: dict[str, str | int | float | bool] = Field(default_factory=dict)
    """``solver.backend_options.fenicsx.petsc_options``, applied after omsys's own options."""


def petsc_options(
    linear: LinearSolverSettings, ranks: int, *, vector: bool = False
) -> dict[str, Any]:
    """Return the PETSc options for the linear solver settings (ADR 0057).

    Algebraic multigrid is BoomerAMG for a scalar field, and PETSc's GAMG for a
    vector one, which builds its coarse spaces from the rigid-body modes the solver
    attaches (ADR 0069).
    """
    if linear.method == "direct":
        return {
            "ksp_type": "preonly",
            "pc_type": "lu",
            "pc_factor_mat_solver_type": "mumps",
        }
    options: dict[str, Any] = {
        "ksp_type": "cg",
        "ksp_rtol": linear.relative_tolerance,
        "ksp_max_it": linear.max_iterations,
    }
    preconditioner = linear.preconditioner or "amg"
    if preconditioner == "amg":
        options |= (
            {"pc_type": "gamg"} if vector else {"pc_type": "hypre", "pc_hypre_type": "boomeramg"}
        )
    elif preconditioner == "ilu":
        options |= (
            {"pc_type": "ilu"} if ranks == 1 else {"pc_type": "bjacobi", "sub_pc_type": "ilu"}
        )
    else:
        options["pc_type"] = preconditioner
    return options


def petsc_options_for(problem: FenicsxProblem, ranks: int) -> dict[str, Any]:
    """Return every PETSc option the solver sets: omsys's, then the case's own."""
    vector = problem.elasticity is not None
    return petsc_options(problem.linear, ranks, vector=vector) | dict(problem.petsc_options)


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
