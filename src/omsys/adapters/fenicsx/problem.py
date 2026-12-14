"""The native case of the FEniCSx backend: ``problem.json`` (ADR 0057).

``translate`` writes everything the solver needs into this one inspectable file,
next to a copy of the mesh. It holds data only: values in SI, expression trees,
region tags and solver choices. The solver reads it; no source code is generated.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from omsys.pipeline.interfaces import ExpressionConversion, Message

Value = float | ExpressionConversion
"""A value in SI, or an expression with its conversion to SI."""


class Condition(Message):
    """A boundary condition on the facets with one physical-group tag."""

    region: str
    tag: int
    type: Literal["temperature", "heat_flux", "convection"]
    value: Value | None = None
    """Temperature (K) or heat flux into the domain (W/m²)."""
    coefficient: float | None = None
    """Heat transfer coefficient, W/(m²·K), for convection."""
    ambient: Value | None = None
    """Ambient temperature (K), for convection."""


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
    """Heat conduction on a mesh, as the FEniCSx solver reads it."""

    format: Literal["omsys-fenicsx/v1"] = "omsys-fenicsx/v1"
    mesh: str
    """Mesh file name, relative to the native case directory."""
    dimension: Literal[2, 3]
    degree: int | None = Field(default=None, ge=1, le=2)
    """Degree of the Lagrange elements; None for the order of the mesh's geometry."""
    domain_region: str
    domain_tag: int
    conductivity: float
    density: float | None = None
    specific_heat: float | None = None
    source: Value | None = None
    initial_temperature: Value | None = None
    conditions: list[Condition] = Field(default_factory=list)
    time: TimeSettings | None = None
    linear: LinearSolverSettings
    petsc_options: dict[str, str | int | float | bool] = Field(default_factory=dict)
    """``solver.backend_options.fenicsx.petsc_options``, applied after omsys's own options."""
    pointers: dict[str, str] = Field(default_factory=dict)
    """JSON pointer in the case of each value above, for error messages."""


def petsc_options(linear: LinearSolverSettings, ranks: int) -> dict[str, Any]:
    """Return the PETSc options for the linear solver settings (ADR 0057)."""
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
        options |= {"pc_type": "hypre", "pc_hypre_type": "boomeramg"}
    elif preconditioner == "ilu":
        options |= (
            {"pc_type": "ilu"} if ranks == 1 else {"pc_type": "bjacobi", "sub_pc_type": "ilu"}
        )
    else:
        options["pc_type"] = preconditioner
    return options


def petsc_options_for(problem: FenicsxProblem, ranks: int) -> dict[str, Any]:
    """Return every PETSc option the solver sets: omsys's, then the case's own."""
    return petsc_options(problem.linear, ranks) | dict(problem.petsc_options)
