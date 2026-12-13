"""The FEniCSx backend: heat conduction on dolfinx 0.10 (ADR 0029, ADR 0057).

Runs only in the ``fenicsx`` environment, through the isolated runner. dolfinx is
imported only in the solver process that ``run`` starts, and in ``capabilities``
for its version.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Literal

from omsys.model.errors import ErrorCode, Issue, register
from omsys.pipeline.interfaces import (
    CONTRACT_VERSION,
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
    Condition,
    FenicsxProblem,
    LinearSolverSettings,
    TimeSettings,
    Value,
)

FENICSX_BACKEND = "omsys.adapters.fenicsx:FenicsxBackend"
"""The factory the runner uses to make the backend in its environment."""

ADAPTER_VERSION = "0.1.0"
TIMED_OUT = 124
"""Exit status reported when the engine run passed its wall-time limit and was stopped."""


def fenicsx_environment_python() -> list[str]:
    """Return the command that starts Python in the FEniCSx environment.

    ``OMSYS_FENICSX_PYTHON`` names it; otherwise the ``fenicsx`` pixi environment of
    this checkout, if installed; otherwise the current interpreter.
    """
    explicit = os.environ.get("OMSYS_FENICSX_PYTHON")
    if explicit:
        return explicit.split()
    for parent in Path(__file__).resolve().parents:
        candidate = parent / ".pixi" / "envs" / "fenicsx" / "bin" / "python"
        if candidate.exists():
            return [str(candidate)]
    return [sys.executable]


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
                )
            },
            mesh_formats=["msh4"],
            parallel=True,
        )

    def validate(self, case: SICase) -> CheckReport:
        """Report what the manifest cannot express (ADR 0057)."""
        return CheckReport(issues=validate_case(case))

    def translate(self, case: SICase, mesh: Mesh, directory: Path) -> NativeCase:
        """Write ``problem.json`` and a copy of the mesh into ``directory``."""
        directory.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(mesh.path, directory / "mesh.msh")
        problem = build_problem(case, mesh)
        # An inconsistent case never reaches the solver, even when validate was skipped.
        errors = [i for i in validate_case(case) if i.severity == "error"]
        if errors:
            raise ValueError(errors[0].message)
        (directory / "problem.json").write_text(problem.model_dump_json(indent=2), encoding="utf-8")
        return NativeCase(
            backend="fenicsx",
            directory=directory,
            files=[Path("problem.json"), Path("mesh.msh")],
        )

    def run(self, native: NativeCase, resources: Resources) -> RunOutcome:
        """Run the solver, under MPI when more than one rank is asked for."""
        python = sys.executable
        command = [python, "-m", "omsys.adapters.fenicsx.solver", str(native.directory)]
        if resources.ranks > 1:
            mpiexec = Path(python).parent / "mpiexec"
            command = [str(mpiexec), "-n", str(resources.ranks), *command]
        log = native.directory / "engine.log"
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
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
                exit_code = TIMED_OUT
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
        message = (
            "the run passed its wall-time limit and was stopped"
            if outcome.exit_code == TIMED_OUT
            else "the solver wrote no diagnostics; see the engine log"
        )
        return Diagnostics(
            converged=False, messages=[EngineMessage(severity="error", text=message)]
        )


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
        elif not isinstance(value, dict) or not all(
            isinstance(v, str | int | float | bool) for v in value.values()
        ):
            issues.append(
                Issue(
                    "fenicsx.unknown_option",
                    pointer,
                    "`petsc_options` must map PETSc option names to single values",
                    expected="{option: value}",
                )
            )
    if solver is not None and solver.nonlinear is not None:
        issues.append(
            Issue(
                "fenicsx.setting_not_used",
                "/solver/nonlinear",
                "the problem is linear, so the nonlinear solver settings are not used",
                fix="remove `solver.nonlinear`",
            )
        )
    for name, block in case.case.physics.items():
        physics = block.root
        types = {entry.root.type for entry in physics.boundary_conditions or []}
        steady = solver is None or solver.time is None
        if steady and not types & {"temperature", "convection"}:
            issues.append(
                Issue(
                    "fenicsx.temperature_not_determined",
                    f"/physics/{_v(name)}/boundary_conditions",
                    "a steady run needs a temperature or convection condition on some "
                    "boundary; with heat flux conditions only, the temperature is not "
                    "determined",
                    fix="add a temperature or convection condition, or run transient",
                )
            )
    return issues


def _backend_options(case: SICase) -> dict[str, Any]:
    solver = case.case.solver
    if solver is None or solver.backend_options is None:
        return {}
    options = {_v(k): _v(v) for k, v in _v(solver.backend_options).items()}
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
        "fenicsx.setting_not_used",
        "warning",
        "A solver setting does not apply to this problem and is not used.",
        "Remove the setting.",
    ),
    ErrorCode(
        "fenicsx.temperature_not_determined",
        "error",
        "A steady heat conduction run has no temperature or convection condition, so its "
        "temperature is not determined.",
        "Add a temperature or convection condition on a boundary.",
    ),
    ErrorCode(
        "fenicsx.linear_solver_failed",
        "error",
        "The linear solver stopped without converging.",
        "Use the direct solver, or raise `solver.linear.max_iterations`.",
    ),
)


# --- translate -------------------------------------------------------------------------


def _v(value: Any) -> Any:
    while hasattr(value, "root"):
        value = value.root
    return value


def _value(case: SICase, pointer: str, value: Any) -> Value | None:
    """Return a value in SI, or the expression entry for its pointer."""
    if value is None:
        return None
    if pointer in case.expressions:
        return case.expressions[pointer]
    return float(_v(value))


def build_problem(case: SICase, mesh: Mesh) -> FenicsxProblem:
    """Translate the case and its mesh into the solver's native problem."""
    ((name, block),) = case.case.physics.items()
    name = _v(name)
    physics = block.root
    base = f"/physics/{name}"
    material_name = _v(physics.material)
    material = {_v(k): _v(v) for k, v in (case.case.materials or {})[material_name].root.items()}
    region = _v(physics.region)
    pointers = {"conductivity": f"/materials/{material_name}/conductivity"}
    conditions = []
    for i, entry in enumerate(physics.boundary_conditions or []):
        condition = entry.root
        pointer = f"{base}/boundary_conditions/{i}"
        boundary = _v(condition.boundary)
        conditions.append(
            Condition(
                region=boundary,
                tag=mesh.regions[boundary].tag,
                type=condition.type,
                value=_value(case, f"{pointer}/value", getattr(condition, "value", None)),
                coefficient=(
                    float(_v(condition.coefficient)) if condition.type == "convection" else None
                ),
                ambient=_value(case, f"{pointer}/ambient", getattr(condition, "ambient", None)),
            )
        )
        pointers[f"condition {i}"] = pointer
    time_settings = None
    solver = case.case.solver
    if solver is not None and solver.time is not None:
        t = solver.time
        time_settings = TimeSettings(
            start=float(_v(t.start)) if t.start is not None else 0.0,
            end=float(_v(t.end)),
            step=float(_v(t.step)),
            scheme=_v(t.scheme) or "implicit_euler",
        )
    pointers["source"] = f"{base}/source"
    pointers["initial_temperature"] = f"{base}/initial_temperature"
    return FenicsxProblem(
        mesh="mesh.msh",
        dimension=mesh.dimension,
        domain_region=region,
        domain_tag=mesh.regions[region].tag,
        conductivity=float(_v(material["conductivity"])),
        density=float(_v(material["density"])) if "density" in material else None,
        specific_heat=(
            float(_v(material["specific_heat"])) if "specific_heat" in material else None
        ),
        source=_value(case, f"{base}/source", physics.source),
        initial_temperature=_value(
            case, f"{base}/initial_temperature", physics.initial_temperature
        ),
        conditions=conditions,
        time=time_settings,
        linear=_linear(case),
        petsc_options=dict(_backend_options(case).get("petsc_options") or {}),
        pointers=pointers,
    )


def _linear(case: SICase) -> LinearSolverSettings:
    """Apply omsys's defaults to the case's linear solver settings (ADR 0057).

    Heat conduction gives a symmetric positive-definite system: the default is a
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
