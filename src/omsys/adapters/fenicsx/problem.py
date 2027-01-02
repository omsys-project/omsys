"""The native case of the FEniCSx backend: ``problem.json`` (ADR 0057).

The shared problem (``omsys.adapters.native.problem``) with PETSc options; its
solver reads it, and no source code is generated.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from omsys.adapters.native.problem import LinearSolverSettings, PhysicsProblem
from omsys.pipeline.interfaces import CouplingPart


class FenicsxProblem(PhysicsProblem):
    """The problem as the FEniCSx solver reads it, with its PETSc options."""

    format: Literal["omsys-fenicsx/v1"] = "omsys-fenicsx/v1"
    petsc_options: dict[str, str | int | float | bool] = Field(default_factory=dict)
    """``solver.backend_options.fenicsx.petsc_options``, applied after omsys's own options."""
    coupling: CouplingPart | None = None
    """The part to play in a coupled run (ADR 0092)."""
    interface_tag: int | None = None
    """The tag of the boundary shared with the other solver."""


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
    options = petsc_options(problem.linear, ranks, vector=vector)
    unsymmetric = problem.nonlinear is not None or problem.weak is not None
    if unsymmetric and problem.linear.method == "iterative":
        options["ksp_type"] = "gmres"  # a Jacobian and a weak form need not be symmetric
    return options | dict(problem.petsc_options)
