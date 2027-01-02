"""The MFEM backend: steady heat conduction and static linear elasticity (ADR 0026, ADR 0070).

Runs only in the ``mfem`` environment, through the isolated runner, on one process:
PyMFEM's wheels are serial. MFEM is imported only in the solver process that ``run``
starts, and in ``capabilities`` for its version.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path
from typing import Any

from omsys.adapters.environments import environment_python
from omsys.adapters.native.problem import ELASTICITY_FIELDS, HEAT_FIELDS
from omsys.adapters.native.process import collect_results, read_diagnostics, run_solver
from omsys.adapters.native.translate import physics_issues, physics_settings, problem_fields
from omsys.model.errors import ErrorCode, Issue, register
from omsys.model.generated import plain
from omsys.pipeline.interfaces import (
    CONTRACT_VERSION,
    CharacterSupport,
    CheckReport,
    Diagnostics,
    Manifest,
    Mesh,
    NativeCase,
    PhysicsSupport,
    Resources,
    Results,
    RunOutcome,
    SICase,
)

from .problem import MfemProblem

MFEM_BACKEND = "omsys.adapters.mfem:MfemBackend"
"""Import path of the backend, as the runner's worker loads it."""

ADAPTER_VERSION = "0.1.0"
RESULT_FIELDS = HEAT_FIELDS + ELASTICITY_FIELDS
"""Fields the solver may write, each to ``<field>.vtkhdf``."""
PRECONDITIONERS = ("jacobi", "ilu", "none")
"""Preconditioners of the conjugate gradient method; PyMFEM's serial wheels have no AMG."""


def mfem_environment_python() -> list[str]:
    """Return the command that starts Python in the MFEM environment.

    ``OMSYS_MFEM_PYTHON`` names it; otherwise the ``mfem`` pixi environment of this
    checkout, if installed; otherwise the current interpreter.
    """
    return environment_python("mfem", "OMSYS_MFEM_PYTHON")


def mfem_environment_variables() -> dict[str, str]:
    """Return the variables the MFEM environment needs: none."""
    return {}


class MfemBackend:
    """The ``omsys-backend/v1`` contract for MFEM, through PyMFEM."""

    def capabilities(self) -> Manifest:
        """Return the capability manifest."""
        import mfem

        return Manifest(
            name="mfem",
            version=ADAPTER_VERSION,
            contract=CONTRACT_VERSION,
            engine=f"PyMFEM {mfem.__version__}",
            methods=["fem"],
            physics={
                "heat_transfer": PhysicsSupport(
                    boundary_conditions=["temperature", "heat_flux", "convection"],
                    analyses=["steady"],
                    several_domains=True,
                    properties=["constant", "position"],
                ),
                "linear_elasticity": PhysicsSupport(
                    boundary_conditions=["displacement", "traction", "pressure"],
                    analyses=["steady"],
                    features=["thermal_expansion"],
                    several_domains=True,
                    properties=["constant", "position"],
                ),
            },
            mesh_formats=["msh4"],
            solver_choices=True,
            dry_run=True,
            parallel=False,
            platforms=["linux-64", "osx-arm64"],
            characters=CharacterSupport(linearity=["linear"], types=["elliptic"]),
        )

    def validate(self, case: SICase) -> CheckReport:
        """Report what the manifest cannot express (ADR 0070)."""
        return CheckReport(issues=validate_case(case))

    def translate(self, case: SICase, mesh: Mesh, directory: Path) -> NativeCase:
        """Write ``problem.json`` and a copy of the mesh into ``directory``."""
        directory.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(mesh.path, directory / "mesh.msh")
        # An inconsistent case never reaches the solver, even when validate was skipped.
        errors = [i for i in validate_case(case) if i.severity == "error"]
        if errors:
            raise ValueError(errors[0].message)
        problem = MfemProblem(**problem_fields(case, mesh, default_preconditioner="jacobi"))
        (directory / "problem.json").write_text(problem.model_dump_json(indent=2), encoding="utf-8")
        return NativeCase(
            backend="mfem",
            directory=directory,
            files=[Path("problem.json"), Path("mesh.msh")],
            settings=settings_of(problem),
        )

    def run(self, native: NativeCase, resources: Resources) -> RunOutcome:
        """Run the solver on one process."""
        command = [sys.executable, "-m", "omsys.adapters.mfem.solver", str(native.directory)]
        if resources.count_only:
            command.append("--count")
        return run_solver(command, native, resources.wall_time, RESULT_FIELDS)

    def collect(self, native: NativeCase, outcome: RunOutcome) -> Results:
        """Return the result files the solver listed in ``results.json``."""
        return collect_results(native)

    def diagnostics(self, native: NativeCase, outcome: RunOutcome) -> Diagnostics:
        """Return the diagnostics the solver wrote, or what is known without them."""
        return read_diagnostics(native, outcome)


def settings_of(problem: MfemProblem) -> dict[str, Any]:
    """Return the settings the solver applies, for the run record."""
    settings = physics_settings(problem)
    settings["linear_solver"]["implementation"] = (
        "SciPy's SuperLU on the matrix MFEM assembles"
        if problem.linear.method == "direct"
        else "MFEM's conjugate gradients"
    )
    return settings


# --- validate --------------------------------------------------------------------------


def validate_case(case: SICase) -> list[Issue]:
    """Return what this backend cannot run as written, or runs differently."""
    issues: list[Issue] = []
    solver = case.case.solver
    options = (
        {plain(k) for k in plain(solver.backend_options)}
        if solver is not None and solver.backend_options is not None
        else set()
    )
    if "mfem" in options:
        issues.append(
            Issue(
                "mfem.unknown_option",
                "/solver/backend_options/mfem",
                "the MFEM backend has no backend options",
                fix="remove `solver.backend_options.mfem`",
            )
        )
    linear = solver.linear if solver is not None else None
    if linear is not None and linear.method == "iterative" and linear.preconditioner == "amg":
        issues.append(
            Issue(
                "mfem.preconditioner_not_available",
                "/solver/linear/preconditioner",
                "PyMFEM's serial build has no algebraic multigrid",
                found="amg",
                alternatives=PRECONDITIONERS,
                fix="choose `jacobi`, `ilu` or `none`",
            )
        )
    return issues + physics_issues(case)


register(
    ErrorCode(
        "mfem.unknown_option",
        "error",
        "`solver.backend_options.mfem` is given, but the MFEM backend has no options.",
        "Remove it.",
    ),
    ErrorCode(
        "mfem.preconditioner_not_available",
        "error",
        "The case asks for a preconditioner PyMFEM's serial build does not have.",
        "Use `jacobi`, `ilu` or `none`, or another backend.",
    ),
    ErrorCode(
        "mfem.unsupported_element",
        "error",
        "The mesh has elements other than triangles and tetrahedra, or of order 3 or more, "
        "which the MFEM backend does not solve on.",
        "Mesh with triangles or tetrahedra of order 1 or 2.",
    ),
)
