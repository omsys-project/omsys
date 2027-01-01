"""Transient, laminar, incompressible flow that carries heat, with OpenFOAM (ADR 0093).

The solver is ``buoyantBoussinesqPimpleFoam`` without gravity: the release has no other
that solves the temperature with the flow. Three things differ from the case as given,
and are undone in the results: OpenFOAM's clock starts at 0, its pressure is divided by the
density and counted from the mean prescribed, and its temperature is counted from the mean
at the start. The last two keep a field that does not vary exactly at 0. OpenFOAM measures
a residual against how much the field varies, so round-off in a constant would never pass.

In a coupled run, preCICE's OpenFOAM adapter exchanges the fields on the interface from
inside the solver (ADR 0094). It gives the other solver OpenFOAM's temperature as it is, so
that is then not shifted.
"""

from __future__ import annotations

import math
import shutil
import time
from functools import partial
from pathlib import Path

import numpy as np

from omsys.adapters.native.outputs import CaseIssue
from omsys.adapters.native.problem import not_finite
from omsys.adapters.native.vtkhdf import write_field
from omsys.adapters.openfoam.container import PRECICE_LIBRARY
from omsys.adapters.openfoam.foam import (
    EMPTY,
    PRESSURE_CONDITION,
    judged,
    largest,
    patch,
    read_internal,
    read_steps,
    times_written,
    vectors,
    write,
    write_mesh,
)
from omsys.adapters.openfoam.problem import (
    THERMAL_FIELDS,
    FlowBoundary,
    HeatBoundary,
    ThermalFlowProblem,
)
from omsys.adapters.openfoam.solver import (
    AXES,
    FOLDER,
    RINGS,
    UNIFORM,
    VTK_LAGRANGE_TRIANGLE,
    PlaneSolver,
    _inside,
    scalar_at,
    vector_at,
    velocity_at,
)
from omsys.model.errors import Issue
from omsys.pipeline.interfaces import ConvergenceRecord

APPLICATION = "buoyantBoussinesqPimpleFoam"
SYSTEMS = {"velocity": ("Ux", "Uy"), "pressure": ("p_rgh",), "temperature": ("T",)}
"""The equations OpenFOAM names in its log, by field."""

MARGIN = 0.5
"""The share of the tolerance OpenFOAM stops at."""


def _listed(kind: str, rows: str, count: int) -> str:
    return f"nonuniform List<{kind}>\n{count}\n(\n{rows}\n)"


def _scalars(values: np.ndarray) -> str:
    rows = "\n".join(f"{v:.17g}" for v in values.ravel())
    return _listed("scalar", rows, values.size)


def _vectors(values: np.ndarray) -> str:
    return _listed("vector", vectors(values), len(values))


class ThermalSolver(PlaneSolver):
    """One thermal flow, from its files to its result files."""

    fields = THERMAL_FIELDS
    problem: ThermalFlowProblem

    def __init__(self, directory: Path, problem: ThermalFlowProblem) -> None:
        """Read the problem's mesh."""
        super().__init__(directory, problem)
        cells = len(self.mesh.triangles)
        self.dofs = {
            "velocity": len(AXES) * cells,
            "pressure": cells,
            "temperature": cells,
        }
        for condition in problem.heat:
            if condition.tag not in self.mesh.boundaries:  # every outer facet has a flow condition
                raise CaseIssue(_inside(condition))
        span = problem.time.end - problem.time.start
        self.steps = round(span / problem.time.step)
        self.step = span / self.steps
        self.pressure_level = 0.0
        self.temperature_level = 0.0

    # --- what the case gives ----------------------------------------------------------------

    def prepare(self) -> None:
        """Work out the values OpenFOAM is given, and refuse what it cannot be."""
        problem, mesh = self.problem, self.mesh
        centres = mesh.points[mesh.triangles].mean(axis=1)
        self.start_velocity = self.initial_velocity(centres)
        given = self.initial_temperature(centres)
        self.temperature_level = float(self.areas @ given) / float(self.areas.sum())
        if float(np.ptp(given)) == 0:
            self.temperature_level = float(given[0])
        if problem.coupling is not None:
            self.temperature_level = 0.0
        self.start_temperature = given - self.temperature_level
        self.velocities: dict[int, np.ndarray] = {}
        self.pressures: dict[int, np.ndarray] = {}
        net = speed = 0.0
        for condition in problem.conditions:
            if condition.type == "velocity":
                values, through, size = self.on_faces(
                    condition.tag, partial(velocity_at, condition)
                )
                self.velocities[condition.tag] = values
                net, speed = net + through, speed + size
            elif condition.type == "pressure":
                self.pressures[condition.tag] = self.on_faces(
                    condition.tag, partial(self.pressure_at, condition)
                )[0]
        if self.pressures:
            values = np.concatenate(list(self.pressures.values()))
            flat = float(np.ptp(values)) == 0
            self.pressure_level = float(values[0, 0] if flat else values.mean())
        else:
            self.check_net_flow(net, speed)
        self.heat = {
            condition.tag: (
                condition.type,
                self.on_faces(condition.tag, partial(self.heat_at, condition))[0],
            )
            for condition in problem.heat
        }
        part = problem.coupling
        if part is not None and problem.interface_tag is not None and "heat_flux" in part.takes:
            nothing = np.zeros((len(self.mesh.owners[problem.interface_tag]), 1))
            self.heat[problem.interface_tag] = ("heat_flux", nothing)  # until the first is read
        self.check_varies()

    def initial_velocity(self, points: np.ndarray) -> np.ndarray:
        """Return the velocity at the start, points x 3."""
        problem = self.problem
        pointer = f"{problem.physics}/initial_velocity"
        return vector_at(problem.initial_velocity, pointer, points, problem.time.start)

    def initial_temperature(self, points: np.ndarray) -> np.ndarray:
        """Return the temperature at the start, by point."""
        problem = self.problem
        pointer = f"{problem.physics}/initial_temperature"
        given = problem.initial_temperature
        return scalar_at(given, pointer, "the temperature", points, problem.time.start)

    def pressure_at(self, condition: FlowBoundary, points: np.ndarray) -> np.ndarray:
        """Return the pressure a condition prescribes, points x 1."""
        assert condition.pressure is not None
        pointer = f"{condition.pointer}/value"
        return scalar_at(condition.pressure, pointer, "the pressure", points)[:, None]

    def heat_at(self, condition: HeatBoundary, points: np.ndarray) -> np.ndarray:
        """Return the temperature or the heat flux a condition prescribes, points x 1."""
        what = "the temperature" if condition.type == "temperature" else "the heat flux"
        return scalar_at(condition.value, f"{condition.pointer}/value", what, points)[:, None]

    def check_varies(self) -> None:
        """Refuse a flow that is the same everywhere from its start and is not at rest."""
        slips = [c for c in self.problem.conditions if c.type == "slip"]
        given = np.concatenate([self.start_velocity, *self.velocities.values()])
        largest = float(np.abs(given).max())
        if largest == 0 or float(np.ptp(given, axis=0).max()) > UNIFORM * largest:
            return
        for condition in slips:  # a slip boundary the flow crosses turns it
            edges = self.mesh.points[self.mesh.boundaries[condition.tag]]
            along = edges[:, 1] - edges[:, 0]
            across = given[0, 0] * along[:, 1] - given[0, 1] * along[:, 0]
            if float(np.abs(across).max()) > UNIFORM * largest * float(np.abs(along).max()):
                return
        levels = [v for v in self.pressures.values()]
        if levels and float(np.ptp(np.concatenate(levels))) > 0:
            return
        raise CaseIssue(
            Issue(
                "openfoam.uniform_flow",
                f"{self.problem.physics}/boundary_conditions",
                "the velocity is the same everywhere, at the start and on the boundary; OpenFOAM "
                "measures its residuals against how much the flow varies, so it cannot tell when "
                "such a flow has converged",
                fix="prescribe a velocity that varies, such as 0 on a wall",
            )
        )

    # --- the OpenFOAM case -----------------------------------------------------------------

    def write_case(self, case: Path) -> None:
        """Write everything but the mesh: fields, properties, schemes and solver settings."""
        problem = self.problem
        velocity, pressure, temperature, diffusivity = "", "", "", ""
        for condition in problem.conditions:
            tag, name = condition.tag, patch(condition.tag)
            flow = f"type {PRESSURE_CONDITION};"
            if tag in self.velocities:
                speed = f"type fixedValue;\nvalue {_vectors(self.velocities[tag])};"
            elif tag in self.pressures:
                speed = "type zeroGradient;"
                level = (self.pressures[tag] - self.pressure_level) / problem.density
                flow = f"type fixedValue;\nvalue {_scalars(level)};"
            else:
                speed = "type slip;"
            velocity += f"{name}\n{{\n{speed}\n}}\n"
            pressure += f"{name}\n{{\n{flow}\n}}\n"
            diffusivity += f"{name}\n{{\ntype calculated;\nvalue uniform 0;\n}}\n"
            kind, values = self.heat.get(tag, (None, None))
            if kind is None or values is None:
                heat = "type zeroGradient;"
            elif kind == "temperature":
                heat = f"type fixedValue;\nvalue {_scalars(values - self.temperature_level)};"
            else:
                heat = f"type fixedGradient;\ngradient {_scalars(values / problem.conductivity)};"
            temperature += f"{name}\n{{\n{heat}\n}}\n"
        for field, kind_of, dimensions, start, boundary in (
            ("U", "volVectorField", "0 1 -1 0 0 0 0", _vectors(self.start_velocity), velocity),
            ("p_rgh", "volScalarField", "0 2 -2 0 0 0 0", "uniform 0", pressure),
            ("T", "volScalarField", "0 0 0 1 0 0 0", _scalars(self.start_temperature), temperature),
            ("alphat", "volScalarField", "0 2 -1 0 0 0 0", "uniform 0", diffusivity),
        ):
            write(
                case / "0" / field,
                kind_of,
                f"dimensions [{dimensions}];\ninternalField {start};\nboundaryField\n{{\n"
                f"{boundary}{EMPTY}\n{{\ntype empty;\n}}\n}}",
            )
        viscosity = problem.dynamic_viscosity / problem.density
        spread = problem.conductivity / (problem.density * problem.specific_heat)
        write(
            case / "constant" / "transportProperties",
            "dictionary",
            f"transportModel Newtonian;\nnu {viscosity:.17g};\nbeta 0;\nTRef 0;\n"
            f"Pr {viscosity / spread:.17g};\nPrt 1;",
        )
        write(
            case / "constant" / "g",
            "uniformDimensionedVectorField",
            "dimensions [0 1 -2 0 0 0 0];\nvalue (0 0 0);",
        )
        write(case / "constant" / "turbulenceProperties", "dictionary", "simulationType laminar;")
        write(
            case / "system" / "controlDict",
            "dictionary",
            f"application {APPLICATION};\nstartFrom startTime;\nstartTime 0;\n"
            f"stopAt endTime;\nendTime {self.steps * self.step:.17g};\n"
            f"deltaT {self.step:.17g};\nadjustTimeStep no;\nwriteControl timeStep;\n"
            "writeInterval 1;\nwriteFormat ascii;\nwritePrecision 16;\n"
            f"timePrecision 12;\nrunTimeModifiable false;{self.write_coupling(case)}",
        )
        scheme = {"implicit_euler": "Euler", "bdf2": "backward"}[problem.time.scheme]
        write(case / "system" / "fvSchemes", "dictionary", _SCHEMES.replace("SCHEME", scheme))
        settings = _SOLUTION
        of_velocity, of_pressure = self.relaxation()
        for name, number in (
            ("TOLERANCE", f"{MARGIN * problem.nonlinear.relative_tolerance:.17g}"),
            ("ITERATIONS", str(problem.nonlinear.max_iterations)),
            ("PRESSURE_SHARE", f"{of_pressure:.6g}"),
            ("VELOCITY_SHARE", f"{of_velocity:.6g}"),
        ):
            settings = settings.replace(name, number)
        write(case / "system" / "fvSolution", "dictionary", settings)

    def write_coupling(self, case: Path) -> str:
        """Write what preCICE's adapter reads; return what loads it, for ``controlDict``."""
        problem, part = self.problem, self.problem.coupling
        if part is None or problem.interface_tag is None:
            return ""
        material = (
            ("rho", "1 -3 0 0 0 0 0", problem.density),
            ("Cp", "0 2 -2 -1 0 0 0", problem.specific_heat),
            (
                "Pr",
                "0 0 0 0 0 0 0",
                problem.dynamic_viscosity * problem.specific_heat / problem.conductivity,
            ),
        )
        properties = " ".join(f"{n} {n} [{d}] {v:.17g};" for n, d, v in material)
        write(
            case / "system" / "preciceDict",
            "dictionary",
            f'preciceConfig "{part.configuration}";\nparticipant {part.participant};\n'
            "modules (CHT);\ninterfaces\n{\ninterface\n{\n"
            f"mesh {part.mesh};\npatches ({patch(problem.interface_tag)});\n"
            f"locations faceCenters;\nreadData ({' '.join(part.takes.values())});\n"
            f"writeData ({' '.join(part.gives.values())});\n}}\n}}\n"
            f"CHT {{ solverType incompressible; {properties} }}",
        )
        load = f'type preciceAdapterFunctionObject; libs ("{PRECICE_LIBRARY}"); errors strict;'
        return f"\nfunctions {{ precice {{ {load} }} }}"

    def relaxation(self) -> tuple[float, float]:
        """Return how much of a new velocity and of a new pressure an iteration takes.

        The pressure correction counts a cell's own velocity only, not what its neighbours
        hold through viscosity. Let ``r`` be the part of the time derivative in a cell's
        coefficient. Relaxing the velocity so that its own part becomes ``s``, and taking the
        share ``s`` of the pressure, the slowest smooth error falls by ``r / s`` in an
        iteration and the slowest rough one by ``s``; ``s = sqrt(r)`` makes them equal.
        """
        mesh, problem = self.mesh, self.problem
        centres = mesh.points[mesh.triangles].mean(axis=1)
        a, b, one, other = mesh.internal.T
        lengths = np.linalg.norm(mesh.points[b] - mesh.points[a], axis=1)
        apart = np.linalg.norm(centres[other] - centres[one], axis=1)
        exchange = 2 * problem.dynamic_viscosity * float(np.sum(lengths / apart))
        inertia = problem.density * float(self.areas.sum()) / self.step
        r = inertia / (inertia + exchange)
        share = math.sqrt(r)
        return (1 - share) / (1 - r), share

    # --- the solve --------------------------------------------------------------------------

    def solve(self, wall_time: float | None) -> None:
        """Run OpenFOAM and write the result files."""
        start = time.monotonic()
        self.prepare()
        case = self.directory / FOLDER
        write_mesh(case, self.mesh)
        self.write_case(case)
        self.timings["write_case"] = time.monotonic() - start
        done = self.run(case, APPLICATION, wall_time, self.problem.coupling)
        for log in case.glob("precice-*.log"):  # where omsys looks for them
            shutil.copy(log, self.directory)
        self.check(*done)
        start = time.monotonic()
        self.write(case)
        self.timings["write_results"] = time.monotonic() - start

    def check(self, status: int, log: str) -> None:
        """Read the log: record the residuals, and stop unless every time step converged."""
        problem = self.problem
        done = read_steps(log)
        limit = problem.nonlinear
        failed: str | None = None
        for step in done:
            now = problem.time.start + step.time
            count, residuals = judged(step)
            worst = largest(residuals)
            for system, names in SYSTEMS.items():
                values = [residuals[n] for n in names if n in residuals]
                if not values:
                    continue
                finite = all(map(math.isfinite, values))
                self.convergence.append(
                    ConvergenceRecord(
                        iteration=count,
                        residual=max(values) if finite else None,
                        time=now,
                        system=system,
                        measure="nonlinear",
                    )
                )
            if failed is None and not worst <= limit.relative_tolerance:
                failed = (
                    f"the time step to t = {now:g} s did not converge: after "
                    f"{len(step.residuals)} iterations its largest residual is {worst:.3g}, above "
                    f"{limit.relative_tolerance:g}"
                )
        if status != 0 or len(done) != self.steps:
            message = (
                f"{APPLICATION} stopped with status {status} in time step {len(done)} "
                f"of {self.steps}"
            )
            fix = f"read {FOLDER}/{APPLICATION}.log in the native case; a shorter step may help"
        elif failed is not None:
            message = failed
            fix = "shorten `solver.time.step`, or raise `solver.nonlinear.max_iterations`"
        else:
            return
        raise CaseIssue(Issue("backend.solver_failed", problem.physics, message, fix=fix))

    # --- the results ------------------------------------------------------------------------

    def write(self, case: Path) -> None:
        """Write the fields at the mesh nodes, at every time step.

        The velocity and the temperature have the start too, as the case gives them. The
        pressure has none there: it follows from the flow, and the case does not give it.
        """
        problem, mesh = self.problem, self.mesh
        folders = times_written(case)
        if len(folders) != self.steps:
            raise FileNotFoundError(f"{len(folders)} times written in {case}, not {self.steps}")
        cells = len(mesh.triangles)
        everywhere = np.arange(cells)
        beside = [mesh.owners[c.tag] for c in problem.conditions if c.type != "pressure"]
        inner = np.setdiff1d(everywhere, np.concatenate([np.zeros(0, dtype=int), *beside]))
        if len(inner) < RINGS:
            inner = everywhere
            self.warn_few_cells()
        speeds = [self.initial_velocity(mesh.points)]
        temperatures = [self.initial_temperature(mesh.points)[:, None]]
        pressures = []
        for folder in folders:
            velocity = read_internal(folder / "U", cells, 3)
            pressure = problem.density * read_internal(folder / "p_rgh", cells, 1)
            heat = read_internal(folder / "T", cells, 1) + self.temperature_level
            if not all(np.all(np.isfinite(v)) for v in (velocity, pressure, heat)):
                raise CaseIssue(not_finite(problem.physics, f"the solution in {folder.name}"))
            flat = self.at_nodes(velocity[:, :2], everywhere)
            speeds.append(np.hstack([flat, np.zeros((len(flat), 1))]))
            pressures.append(self.at_nodes(pressure, inner) + self.pressure_level)
            temperatures.append(self.at_nodes(heat, everywhere))
        for condition in reversed(problem.conditions):  # the first in the case wins
            nodes = np.unique(mesh.boundaries[condition.tag])
            if condition.type == "velocity":
                given = velocity_at(condition, mesh.points[nodes])
                for speed in speeds[1:]:
                    speed[nodes] = given
            elif condition.type == "pressure":
                level = self.pressure_at(condition, mesh.points[nodes])
                for pressure in pressures:
                    pressure[nodes] = level
        for hot in reversed(problem.heat):
            if hot.type == "temperature":
                nodes = np.unique(mesh.boundaries[hot.tag])
                given = self.heat_at(hot, mesh.points[nodes])
                for temperature in temperatures[1:]:
                    temperature[nodes] = given
        if not self.pressures:
            pressures = [self.centred(p) for p in pressures]
        listed = mesh.triangles.tolist()
        types = [VTK_LAGRANGE_TRIANGLE] * cells
        times = [problem.time.start + n * self.step for n in range(self.steps + 1)]
        for field, values, at in (
            ("velocity", speeds, times),
            ("pressure", pressures, times[1:]),
            ("temperature", temperatures, times),
        ):
            write_field(self.directory, field, mesh.points, listed, types, values, at)


_SCHEMES = """ddtSchemes { default SCHEME; }
gradSchemes { default pointCellsLeastSquares; }
divSchemes
{
    default none;
    div(phi,U) Gauss skewCorrected linear;
    div(phi,T) Gauss skewCorrected linear;
    div((nuEff*dev2(T(grad(U))))) Gauss linear;
}
laplacianSchemes { default Gauss linear corrected; }
interpolationSchemes { default skewCorrected linear; }
snGradSchemes { default corrected; }"""

_SOLUTION = """solvers
{
    "p_rgh.*" { solver GAMG; smoother GaussSeidel; tolerance 1e-14; relTol 0.01; }
    "(U|T).*" { solver PBiCGStab; preconditioner DILU; tolerance 1e-14; relTol 0.01; }
}
PIMPLE
{
    momentumPredictor yes;
    nOuterCorrectors ITERATIONS;
    nCorrectors 1;
    nNonOrthogonalCorrectors 0;
    pRefCell 0;
    pRefValue 0;
    residualControl
    {
        "(U|p_rgh|T)" { tolerance TOLERANCE; relTol 0; }
    }
}
relaxationFactors
{
    fields { "p_rgh.*" PRESSURE_SHARE; }
    equations { "U.*" VELOCITY_SHARE; "T.*" 1; }
}"""
"""One pressure solve in each iteration, so that the residual ``residualControl`` compares,
that of the last solve, is the first's too."""
