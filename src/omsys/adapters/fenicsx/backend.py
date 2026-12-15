"""The FEniCSx backend: heat conduction on dolfinx 0.10 (ADR 0029, ADR 0057).

Runs only in the ``fenicsx`` environment, through the isolated runner. dolfinx is
imported only in the solver process that ``run`` starts, and in ``capabilities``
for its version.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Literal

from omsys.adapters.environments import environment_python
from omsys.model.errors import ErrorCode, Issue, register
from omsys.model.generated import plain
from omsys.model.generated.omsys_v0_1 import (
    DisplacementCondition,
    HeatTransfer,
    LinearElasticity,
    Material,
)
from omsys.pipeline.interfaces import (
    CONTRACT_VERSION,
    CharacterSupport,
    CheckReport,
    Diagnostics,
    EngineMessage,
    FieldInfo,
    Manifest,
    Mesh,
    NativeCase,
    PhysicsSupport,
    Resources,
    ResultFile,
    Results,
    RunOutcome,
    SICase,
)

from .problem import (
    Axis,
    Condition,
    ElasticCondition,
    Elasticity,
    FenicsxProblem,
    LinearSolverSettings,
    TimeSettings,
    Value,
    petsc_options_for,
)

FENICSX_BACKEND = "omsys.adapters.fenicsx:FenicsxBackend"
"""The factory the runner uses to make the backend in its environment."""

ADAPTER_VERSION = "0.1.0"
RESULT_FIELDS = ("temperature", "displacement", "stress", "von_mises_stress")
"""Fields the solver may write, each to ``<field>.vtkhdf``."""
TIMED_OUT = "timed_out"
"""File ``run`` leaves in the native case when it stopped the solver at the wall time."""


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
                ),
                "linear_elasticity": PhysicsSupport(
                    boundary_conditions=["displacement", "traction", "pressure"],
                    analyses=["steady"],
                ),
            },
            mesh_formats=["msh4"],
            parallel=True,
            platforms=["linux-64", "linux-aarch64", "osx-arm64"],
            characters=CharacterSupport(linearity=["linear"], types=["elliptic", "parabolic"]),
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
        if resources.ranks > 1:
            mpiexec = Path(python).parent / "mpiexec"
            command = [str(mpiexec), "-n", str(resources.ranks), *command]
        log = native.directory / "engine.log"
        written = [f"{name}.vtkhdf" for name in RESULT_FIELDS]
        for stale in ("results.json", "diagnostics.json", *written, TIMED_OUT):
            (native.directory / stale).unlink(missing_ok=True)
        start = time.monotonic()
        with log.open("wb") as out:
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=subprocess.STDOUT,
                cwd=native.directory,
                start_new_session=True,
            )
            try:
                exit_code = process.wait(timeout=resources.wall_time)
            except subprocess.TimeoutExpired:
                _stop(process)
                exit_code = process.returncode
                (native.directory / TIMED_OUT).touch()
            except BaseException:
                _stop(process)
                raise
        return RunOutcome(exit_code=exit_code, wall_time=time.monotonic() - start, log=log)

    def collect(self, native: NativeCase, outcome: RunOutcome) -> Results:
        """Return the result files the solver listed in ``results.json``."""
        listed = json.loads((native.directory / "results.json").read_text("utf-8"))
        return Results(
            files=[
                ResultFile(
                    path=native.directory / entry["path"],
                    format=entry["format"],
                    fields=[FieldInfo(**f) for f in entry["fields"]],
                )
                for entry in listed["files"]
            ]
        )

    def diagnostics(self, native: NativeCase, outcome: RunOutcome) -> Diagnostics:
        """Return the diagnostics the solver wrote, or what is known without them."""
        path = native.directory / "diagnostics.json"
        if path.is_file():
            return Diagnostics.from_json(path.read_bytes())
        if (native.directory / TIMED_OUT).is_file():
            message = "the run passed its wall-time limit and was stopped"
            return Diagnostics(
                converged=False,
                messages=[EngineMessage(severity="error", text=message)],
                issues=[Issue("backend.timed_out", "", message, fix=f"read the log {outcome.log}")],
            )
        message = "the solver wrote no diagnostics; see the engine log"
        return Diagnostics(
            converged=False, messages=[EngineMessage(severity="error", text=message)]
        )


def _stop(process: subprocess.Popen[bytes]) -> None:
    """Stop the solver and every process in its session, MPI ranks included."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    process.wait()


# --- validate --------------------------------------------------------------------------

OPTIONS = ("petsc_options",)
"""Keys of ``solver.backend_options.fenicsx``."""


def validate_case(case: SICase) -> list[Issue]:
    """Return what this backend cannot run as written, or runs differently."""
    issues: list[Issue] = []
    solver = case.case.solver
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
    if solver is not None and solver.nonlinear is not None:
        issues.append(
            Issue(
                "backend.setting_not_used",
                "/solver/nonlinear",
                "the problem is linear, so the nonlinear solver settings are not used",
                fix="remove `solver.nonlinear`",
            )
        )
    for name, block in case.case.physics.items():
        physics = block.root
        if isinstance(physics, LinearElasticity):
            issues += _elasticity_issues(plain(name), physics)
            continue
        types = {plain(entry).type for entry in physics.boundary_conditions or []}
        if case.analysis == "steady" and not types & {"temperature", "convection"}:
            issues.append(
                Issue(
                    "backend.not_well_posed",
                    f"/physics/{plain(name)}/boundary_conditions",
                    "a steady run needs a temperature or convection condition on some "
                    "boundary; with heat flux conditions only, the temperature is not "
                    "determined",
                    fix="add a temperature or convection condition, or run transient",
                )
            )
    return issues


def _elasticity_issues(name: str, physics: LinearElasticity) -> list[Issue]:
    """Report an axis along which no displacement is prescribed: the body would slide.

    Rigid rotations are not detected; a case must also prevent those.
    """
    axes = ("x", "y") if physics.plane is not None else ("x", "y", "z")
    held = {
        axis
        for entry in physics.boundary_conditions or []
        if isinstance(condition := plain(entry), DisplacementCondition)
        for axis in axes
        if getattr(condition, axis) is not None
    }
    free = [axis for axis in axes if axis not in held]
    if not free:
        return []
    return [
        Issue(
            "backend.not_well_posed",
            f"/physics/{name}/boundary_conditions",
            "no boundary prescribes the displacement along "
            + " or ".join(free)
            + ", so the body is free to move that way and the displacement is not determined",
            found=", ".join(free),
            fix="add a displacement condition with " + ", ".join(f"`{a}`" for a in free),
        )
    ]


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


def _value(case: SICase, pointer: str, value: Any) -> Value | None:
    """Return a value in SI, or the expression entry for its pointer."""
    if value is None:
        return None
    if pointer in case.expressions:
        return case.expressions[pointer]
    return float(plain(value))


def build_problem(case: SICase, mesh: Mesh) -> FenicsxProblem:
    """Translate the case and its mesh into the solver's native problem."""
    ((name, block),) = case.case.physics.items()
    name = plain(name)
    physics = block.root
    base = f"/physics/{name}"
    material_name = plain(physics.material)
    given = (case.case.materials or {})[material_name]
    if not isinstance(given, Material):  # material files are read before any backend runs
        raise TypeError(f"material {material_name!r} was not read from its file (ADR 0064)")
    material = {plain(k): plain(v) for k, v in given.root.items()}
    region = plain(physics.region)
    if isinstance(physics, LinearElasticity):
        return FenicsxProblem(
            mesh="mesh.msh",
            dimension=mesh.dimension,
            physics=base,
            domain_region=region,
            domain_tag=mesh.regions[region].tag,
            elasticity=_elasticity(case, base, physics, material, mesh),
            linear=_linear(case),
            petsc_options=dict(_backend_options(case).get("petsc_options") or {}),
        )
    if not isinstance(physics, HeatTransfer):
        raise TypeError(f"unknown physics {name!r}")
    conditions = []
    for i, entry in enumerate(physics.boundary_conditions or []):
        condition = entry.root
        pointer = f"{base}/boundary_conditions/{i}"
        boundary = plain(condition.boundary)
        conditions.append(
            Condition(
                pointer=pointer,
                region=boundary,
                tag=mesh.regions[boundary].tag,
                type=condition.type,
                value=_value(case, f"{pointer}/value", getattr(condition, "value", None)),
                coefficient=(
                    float(plain(condition.coefficient)) if condition.type == "convection" else None
                ),
                ambient=_value(case, f"{pointer}/ambient", getattr(condition, "ambient", None)),
            )
        )
    time_settings = None
    solver = case.case.solver
    if solver is not None and solver.time is not None:
        t = solver.time
        time_settings = TimeSettings(
            start=float(plain(t.start)) if t.start is not None else 0.0,
            end=float(plain(t.end)),
            step=float(plain(t.step)),
            scheme=plain(t.scheme) or "implicit_euler",
        )
    return FenicsxProblem(
        mesh="mesh.msh",
        dimension=mesh.dimension,
        physics=base,
        domain_region=region,
        domain_tag=mesh.regions[region].tag,
        conductivity=float(plain(material["conductivity"])),
        density=float(plain(material["density"])) if "density" in material else None,
        specific_heat=(
            float(plain(material["specific_heat"])) if "specific_heat" in material else None
        ),
        source=_value(case, f"{base}/source", physics.source),
        initial_temperature=_value(
            case, f"{base}/initial_temperature", physics.initial_temperature
        ),
        conditions=conditions,
        time=time_settings,
        linear=_linear(case),
        petsc_options=dict(_backend_options(case).get("petsc_options") or {}),
    )


def _components(case: SICase, pointer: str, vector: Any) -> dict[Axis, Value]:
    """Return the components a vector gives, by axis, in SI."""
    found: dict[Axis, Value] = {}
    for axis in ("x", "y", "z"):
        value = _value(case, f"{pointer}/{axis}", getattr(vector, axis, None))
        if value is not None:
            found[axis] = value
    return found


def _elasticity(
    case: SICase, base: str, physics: LinearElasticity, material: dict[str, Any], mesh: Mesh
) -> Elasticity:
    """Translate a ``linear_elasticity`` block (ADR 0066)."""
    conditions = []
    for i, entry in enumerate(physics.boundary_conditions or []):
        condition = plain(entry)
        pointer = f"{base}/boundary_conditions/{i}"
        boundary = plain(condition.boundary)
        common = {"pointer": pointer, "region": boundary, "tag": mesh.regions[boundary].tag}
        if isinstance(condition, DisplacementCondition):
            components = _components(case, pointer, condition)
            conditions.append(
                ElasticCondition(type="displacement", components=components, **common)
            )
        elif condition.type == "traction":
            components = _components(case, f"{pointer}/value", condition.value)
            conditions.append(ElasticCondition(type="traction", components=components, **common))
        else:
            pressure = _value(case, f"{pointer}/value", condition.value)
            conditions.append(ElasticCondition(type="pressure", pressure=pressure, **common))
    return Elasticity(
        youngs_modulus=float(plain(material["youngs_modulus"])),
        poisson_ratio=float(plain(material["poisson_ratio"])),
        plane=plain(physics.plane),
        body_force=_components(case, f"{base}/body_force", physics.body_force),
        conditions=conditions,
    )


def settings_of(problem: FenicsxProblem, ranks: int) -> dict[str, Any]:
    """Return the settings the solver applies on ``ranks`` ranks, for the run record."""
    linear = problem.linear
    settings: dict[str, Any] = {
        "element": "Lagrange",
        "degree": "mesh order",
        "linear_solver": {
            "method": linear.method,
            "preconditioner": linear.preconditioner,
            "relative_tolerance": linear.relative_tolerance,
            "max_iterations": linear.max_iterations,
            "chosen_by": linear.chosen_by,
        },
        "petsc_options": petsc_options_for(problem, ranks),
    }
    if problem.elasticity is not None:
        settings["element"] = "vector Lagrange"
        settings["plane"] = problem.elasticity.plane
        settings["stress"] = "L2 projection onto Lagrange elements of the mesh order"
    if problem.time is not None:
        t = problem.time
        steps = round((t.end - t.start) / t.step)
        settings["time"] = {
            "scheme": t.scheme,
            "start": t.start,
            "end": t.end,
            "step": t.step,
            "steps": steps,
            "first_step": "implicit_euler" if t.scheme == "bdf2" else t.scheme,
        }
    return settings


def _linear(case: SICase) -> LinearSolverSettings:
    """Apply omsys's defaults to the case's linear solver settings (ADR 0057).

    Heat conduction and linear elasticity with enough fixed displacements give
    symmetric positive-definite systems: the default is a
    direct factorisation, and an iterative method defaults to algebraic multigrid.
    """
    linear = case.case.solver.linear if case.case.solver else None
    given = linear.method if linear is not None else None
    preconditioner = linear.preconditioner if linear is not None else None
    chosen_by: Literal["case", "default"] = "case" if given is not None else "default"
    method: Literal["direct", "iterative"] = given or "direct"
    if method == "iterative" and preconditioner is None:
        preconditioner = "amg"
    return LinearSolverSettings(
        method=method,
        preconditioner=preconditioner if method == "iterative" else None,
        relative_tolerance=(
            float(linear.relative_tolerance)
            if linear is not None and linear.relative_tolerance is not None
            else 1e-10
        ),
        max_iterations=(
            int(linear.max_iterations)
            if linear is not None and linear.max_iterations is not None
            else 1000
        ),
        chosen_by=chosen_by,
    )
