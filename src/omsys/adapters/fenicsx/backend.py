"""The FEniCSx backend: heat conduction and linear elasticity on dolfinx 0.11 (ADR 0057, ADR 0069).

Runs only in the ``fenicsx`` environment, through the isolated runner. dolfinx is
imported only in the solver process that ``run`` starts, and in ``capabilities``
for its version.
"""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any

from omsys.adapters.environments import environment_python
from omsys.adapters.native.problem import HEAT_FIELDS, MOTION_FIELDS, WEAK_FIELDS
from omsys.adapters.native.process import collect_results, read_diagnostics, run_solver
from omsys.adapters.native.translate import physics_issues, physics_settings, problem_fields
from omsys.model.errors import ErrorCode, Issue, register
from omsys.model.generated import plain
from omsys.pipeline.interfaces import (
    CONTRACT_VERSION,
    CharacterSupport,
    CheckReport,
    CouplingSupport,
    Diagnostics,
    Manifest,
    Mesh,
    NativeCase,
    PhysicsSupport,
    Resources,
    Results,
    RunOutcome,
    SICase,
    SISystem,
    SystemOutcome,
)

from .checkpoints import RESUME
from .problem import FenicsxProblem, petsc_options_for
from .system import integrate

FENICSX_BACKEND = "omsys.adapters.fenicsx:FenicsxBackend"
"""The factory the runner uses to make the backend in its environment."""

ADAPTER_VERSION = "0.1.0"
RESULT_FIELDS = HEAT_FIELDS + MOTION_FIELDS + WEAK_FIELDS
"""Fields the solver may write, each to ``<field>.vtkhdf``."""


MPI_DEFAULTS = {"MPIR_CVAR_CH4_NETMOD": "ofi"}
"""MPICH's network layer: OFI. On Linux, conda-forge's MPICH also has UCX, which it would
pick first, and UCX fails to start on some machines (``MPIDI_UCX_init_worker``)."""


def fenicsx_environment_variables() -> dict[str, str]:
    """Return the variables the FEniCSx environment needs; a value already set is kept."""
    return {name: value for name, value in MPI_DEFAULTS.items() if name not in os.environ}


def fenicsx_environment_python() -> list[str]:
    """Return the command that starts Python in the FEniCSx environment.

    ``OMSYS_FENICSX_PYTHON`` names it; otherwise the ``fenicsx`` pixi environment of
    this checkout, if installed; otherwise the current interpreter.
    """
    return environment_python("fenicsx", "OMSYS_FENICSX_PYTHON")


class FenicsxBackend:
    """The ``omsys-backend/v1`` contract for FEniCSx."""

    def capabilities(self) -> Manifest:
        """Return the capability manifest."""
        import dolfinx

        return Manifest(
            name="fenicsx",
            version=ADAPTER_VERSION,
            contract=CONTRACT_VERSION,
            engine=f"dolfinx {dolfinx.__version__}",
            methods=["fem"],
            physics={
                "heat_transfer": PhysicsSupport(
                    boundary_conditions=["temperature", "heat_flux", "convection"],
                    analyses=["steady", "transient"],
                    coupling=CouplingSupport(
                        takes=["temperature", "heat_flux"], gives=["temperature", "heat_flux"]
                    ),
                    monolithic=True,
                    several_domains=True,
                    properties=["constant", "position", "temperature"],
                    time_stepping=["output", "adaptive", "checkpoints"],
                ),
                "linear_elasticity": PhysicsSupport(
                    boundary_conditions=["displacement", "symmetry", "traction", "pressure"],
                    analyses=["steady", "transient"],
                    features=["thermal_expansion"],
                    coupling=CouplingSupport(takes=["force"], gives=["displacement"]),
                    several_domains=True,
                    properties=["constant", "position"],
                    time_stepping=["output", "checkpoints"],
                ),
                "plasticity": PhysicsSupport(
                    boundary_conditions=["displacement", "symmetry", "traction", "pressure"],
                    analyses=["transient"],
                    several_domains=True,
                    properties=["constant", "position"],
                    time_stepping=["output"],
                ),
                "hyperelasticity": PhysicsSupport(
                    boundary_conditions=["displacement", "symmetry", "traction", "pressure"],
                    analyses=["steady"],
                    several_domains=True,
                    properties=["constant", "position"],
                ),
                "weak_form": PhysicsSupport(boundary_conditions=["value"], analyses=["steady"]),
            },
            mesh_formats=["msh4"],
            kinds=["field", "dynamic_system"],
            solver_choices=True,
            dry_run=True,
            parallel=True,
            platforms=["linux-64", "linux-aarch64", "osx-arm64"],
            characters=CharacterSupport(
                linearity=["linear", "nonlinear"],
                types=["elliptic", "parabolic", "hyperbolic", "unclassified"],
            ),
        )

    def validate(self, case: SICase) -> CheckReport:
        """Report what the manifest cannot express (ADR 0057)."""
        return CheckReport(issues=validate_case(case))

    def translate(self, case: SICase, mesh: Mesh, directory: Path) -> NativeCase:
        """Write ``problem.json`` and a copy of the mesh into ``directory``."""
        directory.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(mesh.path, directory / "mesh.msh")
        # An inconsistent case never reaches the solver, even when validate was skipped.
        errors = [i for i in validate_case(case) if i.severity == "error"]
        if errors:
            raise ValueError(errors[0].message)
        if case.continued is not None:
            shutil.copyfile(case.continued.file, directory / RESUME)
        problem = build_problem(case, mesh)
        (directory / "problem.json").write_text(problem.model_dump_json(indent=2), encoding="utf-8")
        return NativeCase(
            backend="fenicsx",
            directory=directory,
            files=[Path("problem.json"), Path("mesh.msh")],
            settings=settings_of(problem, case.case.resources.ranks if case.case.resources else 1),
        )

    def run(self, native: NativeCase, resources: Resources) -> RunOutcome:
        """Run the solver, under MPI when more than one rank is asked for."""
        python = sys.executable
        command = [python, "-m", "omsys.adapters.fenicsx.solver", str(native.directory)]
        if resources.count_only:
            command.append("--count")
        if resources.ranks > 1:
            mpiexec = Path(python).parent / "mpiexec"
            command = [str(mpiexec), "-n", str(resources.ranks), *command]
        return run_solver(command, native, resources.wall_time, RESULT_FIELDS)

    def collect(self, native: NativeCase, outcome: RunOutcome) -> Results:
        """Return the result files the solver listed in ``results.json``."""
        return collect_results(native)

    def diagnostics(self, native: NativeCase, outcome: RunOutcome) -> Diagnostics:
        """Return the diagnostics the solver wrote, or what is known without them."""
        return read_diagnostics(native, outcome)

    def integrate(self, system: SISystem, directory: Path, resources: Resources) -> SystemOutcome:
        """Follow a dynamic system on PETSc's time integrators (ADR 0130)."""
        return integrate(system, directory, resources)


# --- validate --------------------------------------------------------------------------

OPTIONS = ("petsc_options",)
"""Keys of ``solver.backend_options.fenicsx``."""


def validate_case(case: SICase) -> list[Issue]:
    """Return what this backend cannot run as written, or runs differently."""
    issues: list[Issue] = []
    options = _backend_options(case)
    for key, value in options.items():
        pointer = f"/solver/backend_options/fenicsx/{key}"
        if key not in OPTIONS:
            issues.append(
                Issue(
                    "fenicsx.unknown_option",
                    pointer,
                    f"the FEniCSx backend has no option {key!r}",
                    found=key,
                    alternatives=OPTIONS,
                )
            )
        elif not isinstance(value, dict):
            issues.append(
                Issue(
                    "fenicsx.unknown_option",
                    pointer,
                    "`petsc_options` must map PETSc option names to single values",
                    expected="{option: value}",
                )
            )
        else:
            issues += [
                issue
                for option, setting in value.items()
                if (issue := _check_petsc_option(f"{pointer}/{option}", option, setting))
            ]
    return issues + physics_issues(case) + _coupling_issues(case)


def _coupling_issues(case: SICase) -> list[Issue]:
    """Report what stops the solver from taking its part in a coupled run (ADR 0092)."""
    if case.coupling is None:
        return []
    issues = []
    solver = case.case.solver
    if solver is not None and solver.time is not None and solver.time.scheme == "crank_nicolson":
        issues.append(
            Issue(
                "backend.unsupported_coupling",
                "/solver/time/scheme",
                "FEniCSx does not couple a block solved with crank_nicolson, whose fluxes and "
                "forces are those of the middle of a time step and not of its end",
                found="crank_nicolson",
                alternatives=("implicit_euler", "bdf2"),
            )
        )
    if importlib.util.find_spec("precice") is None:
        issues.append(
            Issue(
                "backend.precice_missing",
                case.coupling.pointer,
                "preCICE is not installed in the environment of FEniCSx",
                fix="build it there with `pixi run precice`",
            )
        )
    return issues


PETSC_OPTION = re.compile(
    r"^(ksp_(type|rtol|atol|divtol|max_it|gmres_restart|norm_type|initial_guess_nonzero)"
    r"|pc_(type|factor_mat_solver_type|factor_levels|hypre_type|hypre_boomeramg_[a-z_]+"
    r"|gamg_[a-z_]+|jacobi_type|sor_[a-z_]+|asm_overlap)"
    r"|sub_(ksp_type|pc_type|pc_factor_levels)"
    r"|mat_mumps_(icntl|cntl)_[0-9]+)$"
)
"""PETSc options passed through: solver and preconditioner choices only (ADR 0057)."""
PETSC_VALUE = re.compile(r"^[A-Za-z0-9_.+-]+$")
CODE_TYPES = {"python", "shell"}
"""``*_type`` values that would run code from outside omsys."""


def _check_petsc_option(pointer: str, option: str, value: Any) -> Issue | None:
    """Return an issue when a PETSc option could write files or load code."""
    if not PETSC_OPTION.match(option):
        return Issue(
            "fenicsx.option_not_allowed",
            pointer,
            f"the PETSc option {option!r} is not passed through",
            found=option,
            fix="use a ksp_, pc_, sub_ or mat_mumps_ solver option",
        )
    text = str(value).lower() if isinstance(value, bool) else str(value)
    if not isinstance(value, str | int | float | bool) or not PETSC_VALUE.match(text):
        return Issue(
            "fenicsx.option_not_allowed",
            pointer,
            f"the value of {option!r} must be a single word or number",
            found=text,
        )
    if option.endswith("_type") and text in CODE_TYPES:
        return Issue(
            "fenicsx.option_not_allowed",
            pointer,
            f"{option} {text!r} would run code from outside omsys",
            found=text,
        )
    return None


def _backend_options(case: SICase) -> dict[str, Any]:
    solver = case.case.solver
    if solver is None or solver.backend_options is None:
        return {}
    options = {plain(k): plain(v) for k, v in plain(solver.backend_options).items()}
    found = options.get("fenicsx")
    return dict(found) if isinstance(found, dict) else {}


register(
    ErrorCode(
        "fenicsx.unknown_option",
        "error",
        "`solver.backend_options.fenicsx` holds an option the FEniCSx backend does not have.",
        "Use `petsc_options`, a mapping of PETSc option names to values.",
    ),
    ErrorCode(
        "fenicsx.option_not_allowed",
        "error",
        "A PETSc option is not one the FEniCSx backend passes through, or its value is not "
        "a plain word or number.",
        "Use an option from the allowed list; options that write files or load code are "
        "never passed (ADR 0028).",
    ),
)


# --- translate -------------------------------------------------------------------------


def build_problem(case: SICase, mesh: Mesh) -> FenicsxProblem:
    """Translate the case and its mesh into the solver's native problem."""
    return FenicsxProblem(
        **problem_fields(case, mesh, default_preconditioner="amg"),
        petsc_options=dict(_backend_options(case).get("petsc_options") or {}),
        coupling=case.coupling,
        interface_tag=None if case.coupling is None else mesh.regions[case.coupling.interface].tag,
    )


def settings_of(problem: FenicsxProblem, ranks: int) -> dict[str, Any]:
    """Return the settings the solver applies on ``ranks`` ranks, for the run record."""
    settings: dict[str, Any] = {}
    for key, value in physics_settings(problem).items():
        settings[key] = value
        if key == "linear_solver":  # where the run record has always shown them
            settings["petsc_options"] = petsc_options_for(problem, ranks)
    return settings
