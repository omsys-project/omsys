"""The OpenFOAM backend: steady, laminar, incompressible flow in 2D (ADR 0084).

Its steps run in the ``openfoam`` environment, through the isolated runner; OpenFOAM
runs in its container, which only the solver process that ``run`` starts uses.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path
from typing import Any

from omsys.adapters.environments import environment_python
from omsys.adapters.native.process import collect_results, read_diagnostics, run_solver
from omsys.adapters.native.translate import known_dimension, vector_components
from omsys.model.errors import ErrorCode, Issue, register
from omsys.model.generated import plain
from omsys.model.generated.omsys_v0_1 import IncompressibleFlow, Material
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

from .container import DOCKER_VARIABLE, IMAGE, OPENFOAM_VERSION, unavailable
from .problem import FLOW_FIELDS, FlowProblem, NonlinearSettings, VelocityBoundary

OPENFOAM_BACKEND = "omsys.adapters.openfoam:OpenfoamBackend"
"""Import path of the backend, as the runner's worker loads it."""

ADAPTER_VERSION = "0.1.0"
RELATIVE_TOLERANCE = 1e-6
"""Default bound on the initial residuals of the last iteration (ADR 0084)."""
MAX_ITERATIONS = 10000


def openfoam_environment_python() -> list[str]:
    """Return the command that starts Python in the ``openfoam`` environment.

    ``OMSYS_OPENFOAM_PYTHON`` names it; otherwise the ``openfoam`` pixi environment of
    this checkout, if installed; otherwise the current interpreter.
    """
    return environment_python("openfoam", "OMSYS_OPENFOAM_PYTHON")


def openfoam_environment_variables() -> dict[str, str]:
    """Return the variables the environment needs: none, Docker's own are inherited."""
    return {}


class OpenfoamBackend:
    """The ``omsys-backend/v1`` contract for OpenFOAM's ``simpleFoam``."""

    def capabilities(self) -> Manifest:
        """Return the capability manifest; it needs no Docker, since ``auto`` always asks."""
        return Manifest(
            name="openfoam",
            version=ADAPTER_VERSION,
            contract=CONTRACT_VERSION,
            engine=f"OpenFOAM {OPENFOAM_VERSION}",
            methods=["fvm"],
            physics={
                "incompressible_flow": PhysicsSupport(
                    boundary_conditions=["velocity"], analyses=["steady"]
                )
            },
            mesh_formats=["msh4"],
            dry_run=True,
            parallel=False,
            platforms=["linux-64", "linux-aarch64", "osx-arm64"],
            characters=CharacterSupport(linearity=["nonlinear"], types=["elliptic"]),
        )

    def validate(self, case: SICase) -> CheckReport:
        """Report what the manifest cannot express, and whether the container can start."""
        issues = validate_case(case)
        missing = unavailable()
        return CheckReport(issues=issues if missing is None else [*issues, missing])

    def translate(self, case: SICase, mesh: Mesh, directory: Path) -> NativeCase:
        """Write ``problem.json`` and a copy of the mesh into ``directory``."""
        directory.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(mesh.path, directory / "mesh.msh")
        errors = validate_case(case)
        if errors:  # an inconsistent case never reaches the solver
            raise ValueError(errors[0].message)
        problem = problem_of(case, mesh)
        (directory / "problem.json").write_text(problem.model_dump_json(indent=2), encoding="utf-8")
        return NativeCase(
            backend="openfoam",
            directory=directory,
            files=[Path("problem.json"), Path("mesh.msh")],
            settings=settings_of(problem),
        )

    def run(self, native: NativeCase, resources: Resources) -> RunOutcome:
        """Run the solver process, which starts the container."""
        command = [sys.executable, "-m", "omsys.adapters.openfoam.solver", str(native.directory)]
        if resources.count_only:
            command.append("--count")
        if resources.wall_time is not None:
            command += ["--wall-time", f"{resources.wall_time:.3f}"]
        return run_solver(command, native, resources.wall_time, FLOW_FIELDS)

    def collect(self, native: NativeCase, outcome: RunOutcome) -> Results:
        """Return the result files the solver listed in ``results.json``."""
        return collect_results(native)

    def diagnostics(self, native: NativeCase, outcome: RunOutcome) -> Diagnostics:
        """Return the diagnostics the solver wrote, or what is known without them."""
        return read_diagnostics(native, outcome)


def problem_of(case: SICase, mesh: Mesh) -> FlowProblem:
    """Translate the case's one flow block on ``mesh``."""
    ((key, block),) = case.case.physics.items()
    physics = block.root
    if not isinstance(physics, IncompressibleFlow):
        raise TypeError(f"no native flow problem for {physics.type!r}")
    material = (case.case.materials or {})[plain(physics.material)]
    if not isinstance(material, Material):  # material files are read before any backend runs
        raise TypeError("the material was not read from its file (ADR 0064)")
    properties = {plain(k): plain(v) for k, v in material.root.items()}
    base = f"/physics/{plain(key)}"
    conditions = []
    for i, entry in enumerate(physics.boundary_conditions):
        condition = plain(entry)
        pointer = f"{base}/boundary_conditions/{i}"
        region = plain(condition.boundary)
        conditions.append(
            VelocityBoundary(
                pointer=pointer,
                region=region,
                tag=mesh.regions[region].tag,
                components=vector_components(case, f"{pointer}/value", condition.value),
            )
        )
    asked = case.case.solver.nonlinear if case.case.solver is not None else None
    tolerance = asked.relative_tolerance if asked is not None else None
    most = asked.max_iterations if asked is not None else None
    return FlowProblem(
        mesh="mesh.msh",
        dimension=mesh.dimension,
        physics=base,
        domain_tag=mesh.regions[plain(physics.region)].tag,
        density=float(properties["density"]),
        dynamic_viscosity=float(properties["dynamic_viscosity"]),
        conditions=conditions,
        nonlinear=NonlinearSettings(
            relative_tolerance=RELATIVE_TOLERANCE if tolerance is None else tolerance,
            max_iterations=MAX_ITERATIONS if most is None else most,
        ),
    )


def settings_of(problem: FlowProblem) -> dict[str, Any]:
    """Return the settings the solver applies, for the run record."""
    return {
        "application": "simpleFoam",
        "container_image": IMAGE,
        "schemes": "second-order central for the convection and the diffusion",
        "nonlinear_solver": {
            "method": "SIMPLEC",
            **problem.nonlinear.model_dump(mode="json"),
        },
        "node_values": {
            "velocity": "interpolated: a linear least-squares fit to the cells around each "
            "node; on the boundary, the velocity prescribed there",
            "pressure": "interpolated: a linear least-squares fit to the cells around each "
            "node that have no face on the boundary, so extrapolated to it; shifted to mean 0",
        },
    }


# --- validate --------------------------------------------------------------------------


def validate_case(case: SICase) -> list[Issue]:
    """Return what this backend cannot run as written."""
    issues: list[Issue] = []
    solver = case.case.solver
    options = (
        {plain(k) for k in plain(solver.backend_options)}
        if solver is not None and solver.backend_options is not None
        else set()
    )
    if "openfoam" in options:
        issues.append(
            Issue(
                "openfoam.unknown_option",
                "/solver/backend_options/openfoam",
                "the OpenFOAM backend has no backend options",
                fix="remove `solver.backend_options.openfoam`",
            )
        )
    if solver is not None and solver.linear is not None:
        issues.append(
            Issue(
                "openfoam.setting_not_available",
                "/solver/linear",
                "SIMPLE solves its linear systems roughly, many times over, with solvers of its "
                "own; the OpenFOAM backend cannot apply `solver.linear`",
                fix="remove `solver.linear`; `solver.nonlinear` says when the iteration stops",
            )
        )
    nonlinear = solver.nonlinear if solver is not None else None
    if nonlinear is not None and nonlinear.absolute_tolerance is not None:
        issues.append(
            Issue(
                "openfoam.setting_not_available",
                "/solver/nonlinear/absolute_tolerance",
                "OpenFOAM's residuals are normalised, so it has no absolute tolerance",
                fix="use `relative_tolerance`",
            )
        )
    if known_dimension(case) == 3:
        issues.append(
            Issue(
                "openfoam.two_dimensions_only",
                "/geometry",
                "the OpenFOAM backend solves flow in two dimensions only",
                expected="2",
                found="3",
                fix="pose the flow in a plane",
            )
        )
    return issues


register(
    ErrorCode(
        "openfoam.docker_unavailable",
        "error",
        "OpenFOAM runs in a container, and Docker is not installed or does not answer.",
        f"Install and start Docker, or name its command in `{DOCKER_VARIABLE}`.",
    ),
    ErrorCode(
        "openfoam.image_missing",
        "error",
        "The OpenFOAM container image is not on this machine; a run never downloads it.",
        "Run the `docker pull` command the message gives.",
    ),
    ErrorCode(
        "openfoam.container_failed",
        "error",
        "The container ended before OpenFOAM solved anything.",
        "Read the engine log; Docker may not share the run's folder.",
    ),
    ErrorCode(
        "openfoam.unknown_option",
        "error",
        "`solver.backend_options.openfoam` is given, but the backend has no options.",
        "Remove it.",
    ),
    ErrorCode(
        "openfoam.setting_not_available",
        "error",
        "The case gives a solver setting that OpenFOAM's segregated solver cannot apply.",
        "Remove it, or use `solver.nonlinear` as the message says.",
    ),
    ErrorCode(
        "openfoam.two_dimensions_only",
        "error",
        "The case is three-dimensional, and the OpenFOAM backend solves flow in 2D only.",
        "Pose the flow in a plane.",
    ),
    ErrorCode(
        "openfoam.outside_xy_plane",
        "error",
        "The geometry is a surface that does not lie flat in the x-y plane.",
        "Draw it in the x-y plane.",
    ),
    ErrorCode(
        "openfoam.uniform_flow",
        "error",
        "The velocity is the same on the whole boundary, and OpenFOAM's residuals cannot tell "
        "when such a flow has converged.",
        "Prescribe a velocity that varies along the boundary.",
    ),
    ErrorCode(
        "openfoam.unsupported_element",
        "error",
        "The mesh has elements other than triangles of order 1.",
        "Mesh with triangles of order 1.",
    ),
    ErrorCode(
        "openfoam.boundary_inside",
        "error",
        "A velocity is prescribed on facets inside the domain.",
        "Prescribe it on the boundary of the domain.",
    ),
)
