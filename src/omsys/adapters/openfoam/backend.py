"""The OpenFOAM backend: laminar, incompressible flow in 2D, with heat or without.

`incompressible_flow` is steady or in time (ADR 0084, ADR 0112), and `thermal_flow` carries
heat, in time (ADR 0093).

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
from omsys.adapters.native.translate import (
    known_dimension,
    time_settings,
    value,
    vector_components,
)
from omsys.model.errors import ErrorCode, Issue, register
from omsys.model.expressions import variables_of
from omsys.model.generated import plain
from omsys.model.generated.omsys_v0_1 import IncompressibleFlow, Material, ThermalFlow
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
)

from .container import (
    DOCKER_VARIABLE,
    IMAGE,
    OPENFOAM_VERSION,
    precice_missing,
    unavailable,
)
from .problem import (
    MOVING_FIELDS,
    THERMAL_FIELDS,
    FlowBoundary,
    FlowProblem,
    HeatBoundary,
    NonlinearSettings,
    ThermalFlowProblem,
)

OPENFOAM_BACKEND = "omsys.adapters.openfoam:OpenfoamBackend"
"""Import path of the backend, as the runner's worker loads it."""

ADAPTER_VERSION = "0.1.0"
RELATIVE_TOLERANCE = 1e-6
"""Default bound on the initial residuals of the last iteration (ADR 0084)."""
MAX_ITERATIONS = 10000
MAX_STEP_ITERATIONS = 1000
"""The most iterations in each time step, when the case gives none (ADR 0093)."""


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
    """The ``omsys-backend/v1`` contract for OpenFOAM's incompressible solvers."""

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
                    boundary_conditions=["velocity", "slip", "pressure"],
                    analyses=["steady", "transient"],
                    coupling=CouplingSupport(takes=["displacement"], gives=["force"], listens=True),
                ),
                "thermal_flow": PhysicsSupport(
                    boundary_conditions=[
                        "velocity",
                        "slip",
                        "pressure",
                        "temperature",
                        "heat_flux",
                    ],
                    analyses=["transient"],
                    features=["buoyancy"],
                    coupling=CouplingSupport(
                        takes=["heat_flux"], gives=["temperature"], listens=True
                    ),
                ),
            },
            mesh_formats=["msh4"],
            dry_run=True,
            parallel=False,
            platforms=["linux-64", "linux-aarch64", "osx-arm64"],
            characters=CharacterSupport(linearity=["nonlinear"], types=["elliptic", "parabolic"]),
        )

    def validate(self, case: SICase) -> CheckReport:
        """Report what the manifest cannot express, and whether the container can start."""
        issues = validate_case(case)
        if case.coupling is not None:
            lacking = precice_missing(case.coupling.pointer)
            issues += [] if lacking is None else [lacking]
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
        thermal = native.settings["application"] == "buoyantBoussinesqPimpleFoam"
        fields = THERMAL_FIELDS if thermal else MOVING_FIELDS
        return run_solver(command, native, resources.wall_time, fields)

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
    if not isinstance(physics, IncompressibleFlow | ThermalFlow):
        raise TypeError(f"no native flow problem for {physics.type!r}")
    material = (case.case.materials or {})[plain(physics.material)]
    if not isinstance(material, Material):  # material files are read before any backend runs
        raise TypeError("the material was not read from its file (ADR 0064)")
    properties = {plain(k): plain(v) for k, v in material.root.items()}
    base = f"/physics/{plain(key)}"
    asked = case.case.solver.nonlinear if case.case.solver is not None else None
    tolerance = asked.relative_tolerance if asked is not None else None
    most = asked.max_iterations if asked is not None else None
    in_time = case.analysis == "transient"
    default = MAX_STEP_ITERATIONS if in_time else MAX_ITERATIONS
    common: dict[str, Any] = {
        "mesh": "mesh.msh",
        "dimension": mesh.dimension,
        "physics": base,
        "domain_tag": mesh.regions[plain(physics.region)].tag,
        "density": float(properties["density"]),
        "dynamic_viscosity": float(properties["dynamic_viscosity"]),
        "nonlinear": NonlinearSettings(
            relative_tolerance=RELATIVE_TOLERANCE if tolerance is None else tolerance,
            max_iterations=default if most is None else most,
        ),
    }
    given = []
    for i, entry in enumerate(physics.boundary_conditions):
        condition = plain(entry)
        region = plain(condition.boundary)
        pointer = f"{base}/boundary_conditions/{i}"
        where = {"pointer": pointer, "region": region, "tag": mesh.regions[region].tag}
        given.append((condition, where))
    flow, heat = [], []
    for condition, where in given:
        kind, pointer = condition.type, f"{where['pointer']}/value"
        if kind in ("temperature", "heat_flux"):
            amount = value(case, pointer, condition.value)
            assert amount is not None
            heat.append(HeatBoundary(**where, type=kind, value=amount))
        elif kind == "velocity":
            components = vector_components(case, pointer, condition.value)
            flow.append(FlowBoundary(**where, type=kind, components=components))
        elif kind == "pressure":
            amount = value(case, pointer, condition.value)
            flow.append(FlowBoundary(**where, type=kind, pressure=amount))
        else:
            flow.append(FlowBoundary(**where, type=kind))
    velocity = physics.initial_velocity
    part = case.coupling
    interface = None if part is None else mesh.regions[part.interface].tag
    if part is not None and "displacement" in part.takes:
        # Last, so that a point it shares with another boundary goes where the solid does.
        where = {"pointer": part.pointer, "region": part.interface, "tag": interface}
        flow.append(FlowBoundary(**where, type="moving"))
    common |= {
        "coupling": part,
        "interface_tag": interface,
        "conditions": flow,
        "initial_velocity": vector_components(case, f"{base}/initial_velocity", velocity),
        "time": time_settings(case),
    }
    if not isinstance(physics, ThermalFlow):
        return FlowProblem(**common)
    start = value(case, f"{base}/initial_temperature", physics.initial_temperature)
    if start is None or common["time"] is None:  # the catalog entry asks for both
        raise TypeError("a thermal flow without a start")
    if physics.gravity is not None:
        g = vector_components(case, f"{base}/gravity", physics.gravity)
        common["gravity"] = tuple(g.get(axis, 0.0) for axis in ("x", "y", "z"))
        common["expansion"] = float(properties["volumetric_expansion"])
        common["reference_temperature"] = float(plain(physics.reference_temperature))
    return ThermalFlowProblem(
        **common,
        conductivity=float(properties["conductivity"]),
        specific_heat=float(properties["specific_heat"]),
        heat=heat,
        initial_temperature=start,
    )


CELLS = "one around each mesh node, built from the elements (ADR 0096, ADR 0115, ADR 0116)"


PRESSURE_AT_NODES = (
    "interpolated: a linear least-squares fit to the cells around each node that have no face on "
    "a `velocity` or `slip` boundary, so extrapolated to those; the pressure prescribed on a "
    "boundary that has one, and shifted to mean 0 where none has"
)


def settings_of(problem: FlowProblem) -> dict[str, Any]:
    """Return the settings the solver applies, for the run record."""
    thermal = isinstance(problem, ThermalFlowProblem)
    settings: dict[str, Any] = {
        "application": "simpleFoam",
        "container_image": IMAGE,
        "cells": CELLS,
        "schemes": "second-order central for the convection and the diffusion",
        "nonlinear_solver": {
            "method": "SIMPLEC",
            **problem.nonlinear.model_dump(mode="json"),
        },
        "node_values": {
            "velocity": "interpolated: the value of the cell around each node, carried to it by a "
            "linear least-squares fit; the velocity prescribed on a boundary that has one",
            "pressure": PRESSURE_AT_NODES,
        },
    }
    if problem.time is not None:
        settings["application"] = "buoyantBoussinesqPimpleFoam" if thermal else "pimpleFoam"
        settings["time"] = problem.time.model_dump(mode="json")
        settings["nonlinear_solver"]["method"] = "PIMPLE, repeated in each time step"
    if problem.moving:
        settings["mesh_motion"] = (
            "the displacement of the interface, carried into the mesh by Laplace's equation with a "
            "diffusivity that falls with the square of the distance from it"
        )
        settings["node_values"]["mesh_displacement"] = (
            "interpolated: what OpenFOAM moved the cell around each node by, carried to it by a "
            "linear least-squares fit; on the boundary, that of the face on the node"
        )
    if isinstance(problem, ThermalFlowProblem):
        settings["gravity"] = (
            "none: the temperature does not act on the flow"
            if problem.gravity is None
            else "the fluid's weight changes linearly with its temperature (Boussinesq)"
        )
        settings["node_values"]["temperature"] = (
            "interpolated: the value of the cell around each node, carried to it by a linear "
            "least-squares fit; the temperature prescribed on a boundary that has one"
        )
    return settings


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
                "OpenFOAM solves its linear systems roughly, many times over, with solvers of its "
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
    time = solver.time if solver is not None else None
    if (
        time is not None
        and "scheme" in time.model_fields_set
        and plain(time.scheme) == "crank_nicolson"
    ):
        issues.append(
            Issue(
                "openfoam.setting_not_available",
                "/solver/time/scheme",
                "the OpenFOAM backend has no Crank-Nicolson scheme for a flow",
                expected="implicit_euler, bdf2",
                found="crank_nicolson",
                fix="use `bdf2`, which is of order 2 in time too",
            )
        )
    moving = case.coupling is not None and "displacement" in case.coupling.takes
    if moving and time is not None and plain(time.scheme) == "bdf2":
        issues.append(
            Issue(
                "backend.unsupported_coupling",
                "/solver/time/scheme",
                "OpenFOAM moves the fluid along a moving wall at the mean speed of the time step, "
                "which is of order 1 in time, so beside a solid that moves it is not solved "
                "with bdf2",
                found="bdf2",
                alternatives=("implicit_euler",),
            )
        )
    issues += _time_dependent(case)
    if case.coupling is not None and known_dimension(case) == 3:
        issues.append(
            Issue(
                "openfoam.two_dimensions_only",
                "/geometry",
                "the OpenFOAM backend solves a flow beside a solid in two dimensions only",
                expected="2",
                found="3",
                fix="pose the flow in a plane",
            )
        )
    return issues


def _time_dependent(case: SICase) -> list[Issue]:
    """Report the conditions of a flow that change in time, which are not supported."""
    issues = []
    for name, block in case.case.physics.items():
        if not isinstance(block.root, IncompressibleFlow | ThermalFlow):
            continue
        base = f"/physics/{plain(name)}/boundary_conditions/"
        issues += [
            Issue(
                "openfoam.time_dependent_condition",
                pointer,
                "the OpenFOAM backend keeps the conditions on a flow's boundary constant in "
                "time, and this one depends on `t`",
                found=given.formula,
                fix="give a value without `t`",
            )
            for pointer, given in case.expressions.items()
            if pointer.startswith(base) and "t" in variables_of(given.tree)
        ]
    return issues


register(
    ErrorCode(
        "openfoam.port_unavailable",
        "error",
        "In a coupled run, the port on which the other solver reaches OpenFOAM is taken.",
        "Run it again: another port is chosen.",
    ),
    ErrorCode(
        "openfoam.time_dependent_condition",
        "error",
        "A condition on the boundary of a flow depends on time, which the OpenFOAM "
        "backend cannot apply.",
        "Give a value without `t`.",
    ),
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
        "The case is three-dimensional, and the OpenFOAM backend solves a flow coupled to a "
        "solid in 2D only.",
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
        "The velocity prescribed does not vary, and OpenFOAM's residuals cannot tell "
        "when such a flow has converged.",
        "Prescribe a velocity that varies, such as 0 on a wall.",
    ),
    ErrorCode(
        "openfoam.unsupported_element",
        "error",
        "The mesh has elements other than triangles and quadrilaterals, or in 3D tetrahedra, of "
        "order 1.",
        "Mesh with elements of order 1, and in 3D with tetrahedra.",
    ),
    ErrorCode(
        "openfoam.boundary_inside",
        "error",
        "A condition is prescribed on facets inside the domain.",
        "Prescribe it on the boundary of the domain.",
    ),
)
