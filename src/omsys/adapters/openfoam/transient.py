"""Transient, laminar, incompressible flow with OpenFOAM, alone or carrying heat.

A flow alone runs in ``pimpleFoam`` (ADR 0112). One that carries heat runs in
``buoyantBoussinesqPimpleFoam``, which solves the temperature with the flow (ADR 0093), with
gravity where the case gives it (ADR 0113). Three things differ from the case as given, and are
undone in the results: OpenFOAM's clock starts at 0, its pressure is divided by the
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
from typing import ClassVar

import numpy as np

from omsys.adapters.native.outputs import CaseIssue
from omsys.adapters.native.problem import not_finite
from omsys.adapters.native.vtkhdf import write_field
from omsys.adapters.openfoam.container import PRECICE_LIBRARY
from omsys.adapters.openfoam.foam import (
    EMPTY,
    judged,
    largest,
    listed_scalars,
    listed_vectors,
    patch,
    read_internal,
    read_steps,
    times_written,
    vectors,
    write,
    write_mesh,
)
from omsys.adapters.openfoam.problem import (
    FLOW_FIELDS,
    THERMAL_FIELDS,
    FlowProblem,
    HeatBoundary,
    ThermalFlowProblem,
)
from omsys.adapters.openfoam.solver import (
    AXES,
    FOLDER,
    VTK_LAGRANGE_TRIANGLE,
    PlaneSolver,
    _inside,
    scalar_at,
    vector_at,
)
from omsys.model.errors import Issue
from omsys.pipeline.interfaces import ConvergenceRecord, CouplingPart

MARGIN = 0.5
"""The share of the tolerance OpenFOAM stops at."""


class TransientSolver(PlaneSolver):
    """A flow in time, from its files to its result files."""

    fields: tuple[str, ...] = FLOW_FIELDS
    application = "pimpleFoam"
    systems: ClassVar[dict[str, tuple[str, ...]]] = {
        "velocity": ("Ux", "Uy"),
        "pressure": ("p",),
    }
    """The equations OpenFOAM names in its log, by field."""
    pressure_name = "p"

    def __init__(self, directory: Path, problem: FlowProblem) -> None:
        """Read the problem's mesh."""
        super().__init__(directory, problem)
        cells = len(self.mesh.cells)
        self.dofs = {"velocity": len(AXES) * cells, "pressure": cells}
        assert problem.time is not None
        self.time = problem.time
        span = self.time.end - self.time.start
        self.steps = round(span / self.time.step)
        self.step = span / self.steps

    # --- what the case gives ----------------------------------------------------------------

    def prepare(self) -> None:
        """Work out the values OpenFOAM is given, and refuse what it cannot be."""
        super().prepare()
        self.start_velocity = self.initial_velocity(self.mesh.centres)
        self.check_varies(self.start_velocity)

    def initial_velocity(self, points: np.ndarray) -> np.ndarray:
        """Return the velocity at the start, points x 3."""
        problem = self.problem
        pointer = f"{problem.physics}/initial_velocity"
        return vector_at(problem.initial_velocity, pointer, points, self.time.start)

    # --- the OpenFOAM case -----------------------------------------------------------------

    def boundary_fields(self) -> list[tuple[str, str, str, str, str]]:
        """Return each field's name, class, dimensions, start and conditions by patch."""
        velocity, pressure = self.flow_patches()
        start = listed_vectors(self.start_velocity)
        return [
            ("U", "volVectorField", "0 1 -1 0 0 0 0", start, velocity),
            (self.pressure_name, "volScalarField", "0 2 -2 0 0 0 0", "uniform 0", pressure),
        ]

    def properties(self) -> str:
        """Return the fluid's properties, for ``transportProperties``."""
        viscosity = self.problem.dynamic_viscosity / self.problem.density
        return f"transportModel Newtonian;\nnu {viscosity:.17g};"

    def write_case(self, case: Path) -> None:
        """Write everything but the mesh: fields, properties, schemes and solver settings."""
        problem = self.problem
        for field, kind_of, dimensions, start, boundary in self.boundary_fields():
            write(
                case / "0" / field,
                kind_of,
                f"dimensions [{dimensions}];\ninternalField {start};\nboundaryField\n{{\n"
                f"{boundary}{EMPTY}\n{{\ntype empty;\n}}\n}}",
            )
        write(case / "constant" / "transportProperties", "dictionary", self.properties())
        write(case / "constant" / "turbulenceProperties", "dictionary", "simulationType laminar;")
        write(
            case / "system" / "controlDict",
            "dictionary",
            f"application {self.application};\nstartFrom startTime;\nstartTime 0;\n"
            f"stopAt endTime;\nendTime {self.steps * self.step:.17g};\n"
            f"deltaT {self.step:.17g};\nadjustTimeStep no;\nwriteControl timeStep;\n"
            "writeInterval 1;\nwriteFormat ascii;\nwritePrecision 16;\n"
            f"timePrecision 12;\nrunTimeModifiable false;{self.write_coupling(case)}",
        )
        scheme = {"implicit_euler": "Euler", "bdf2": "backward"}[self.time.scheme]
        write(case / "system" / "fvSchemes", "dictionary", _SCHEMES.replace("SCHEME", scheme))
        settings = _SOLUTION
        of_velocity, of_pressure = self.relaxation()
        for name, number in (
            ("TOLERANCE", f"{MARGIN * problem.nonlinear.relative_tolerance:.17g}"),
            ("ITERATIONS", str(problem.nonlinear.max_iterations)),
            ("PRESSURE_SHARE", f"{of_pressure:.6g}"),
            ("VELOCITY_SHARE", f"{of_velocity:.6g}"),
            ("PRESSURE", self.pressure_name),
        ):
            settings = settings.replace(name, number)
        write(case / "system" / "fvSolution", "dictionary", settings)

    def write_coupling(self, case: Path) -> str:
        """Return what loads preCICE, for ``controlDict``: nothing without a coupling."""
        return ""

    def relaxation(self) -> tuple[float, float]:
        """Return how much of a new velocity and of a new pressure an iteration takes.

        The pressure correction counts a cell's own velocity only, not what its neighbours
        hold through viscosity. Let ``r`` be the part of the time derivative in a cell's
        coefficient. Relaxing the velocity so that its own part becomes ``s``, and taking the
        share ``s`` of the pressure, the slowest smooth error falls by ``r / s`` in an
        iteration and the slowest rough one by ``s``; ``s = sqrt(r)`` makes them equal.
        """
        mesh, problem = self.mesh, self.problem
        centres = mesh.centres
        a, b, one, other = mesh.internal.T
        lengths = np.linalg.norm(mesh.corners[b] - mesh.corners[a], axis=1)
        apart = np.linalg.norm(centres[other] - centres[one], axis=1)
        exchange = 2 * problem.dynamic_viscosity * float(np.sum(lengths / apart))
        inertia = problem.density * float(mesh.areas.sum()) / self.step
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
        done = self.run(case, self.application, wall_time, self.part())
        for log in case.glob("precice-*.log"):  # where omsys looks for them
            shutil.copy(log, self.directory)
        self.check(*done)
        start = time.monotonic()
        self.write(case)
        self.timings["write_results"] = time.monotonic() - start

    def part(self) -> CouplingPart | None:
        """Return this run's part in a coupled one."""
        return None

    def check(self, status: int, log: str) -> None:
        """Read the log: record the residuals, and stop unless every time step converged."""
        problem = self.problem
        done = read_steps(log)
        limit = problem.nonlinear
        failed: str | None = None
        for step in done:
            now = self.time.start + step.time
            count, residuals = judged(step)
            worst = largest(residuals)
            for system, names in self.systems.items():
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
                f"{self.application} stopped with status {status} in time step {len(done)} "
                f"of {self.steps}"
            )
            fix = (
                f"read {FOLDER}/{self.application}.log in the native case; a shorter step may help"
            )
        elif failed is not None:
            message = failed
            fix = "shorten `solver.time.step`, or raise `solver.nonlinear.max_iterations`"
        else:
            return
        raise CaseIssue(Issue("backend.solver_failed", problem.physics, message, fix=fix))

    # --- the results ------------------------------------------------------------------------

    def write(self, case: Path) -> None:
        """Write the fields at the mesh nodes, at every time step.

        What the case gives at the start is written too. The pressure has no value there: it
        follows from the flow, and the case does not give it.
        """
        mesh = self.mesh
        folders = times_written(case)
        if len(folders) != self.steps:
            raise FileNotFoundError(f"{len(folders)} times written in {case}, not {self.steps}")
        inner = self.inner_cells()
        found = self.at_start()
        for folder in folders:
            for field, values in self.at_step(folder, inner).items():
                found[field].append(values)
        listed = mesh.triangles.tolist()
        types = [VTK_LAGRANGE_TRIANGLE] * len(listed)
        times = [self.time.start + n * self.step for n in range(self.steps + 1)]
        for field, series in found.items():
            at = times[len(times) - len(series) :]
            write_field(self.directory, field, mesh.points, listed, types, series, at)

    def at_start(self) -> dict[str, list[np.ndarray]]:
        """Return the values at the nodes the case gives at the start, by field."""
        return {"velocity": [self.initial_velocity(self.mesh.points)], "pressure": []}

    def at_step(self, folder: Path, inner: np.ndarray) -> dict[str, np.ndarray]:
        """Return the values at the nodes after one time step, by field."""
        cells = len(self.mesh.cells)
        velocity = self.finite(read_internal(folder / "U", cells, 3), folder)
        pressure = self.cell_pressure(folder)
        speeds, level = self.flow_at_nodes(velocity, self.problem.density * pressure, inner)
        return {"velocity": speeds, "pressure": level}

    def cell_pressure(self, folder: Path) -> np.ndarray:
        """Return the pressure over the density in each cell, cells x 1."""
        found = read_internal(folder / self.pressure_name, len(self.mesh.cells), 1)
        return self.finite(found, folder)

    def finite(self, values: np.ndarray, folder: Path) -> np.ndarray:
        """Return the values, or stop the run where one is not a number."""
        if not np.all(np.isfinite(values)):
            raise CaseIssue(not_finite(self.problem.physics, f"the solution in {folder.name}"))
        return values


class ThermalSolver(TransientSolver):
    """A flow in time that carries heat."""

    fields = THERMAL_FIELDS
    application = "buoyantBoussinesqPimpleFoam"
    systems: ClassVar[dict[str, tuple[str, ...]]] = {
        "velocity": ("Ux", "Uy"),
        "pressure": ("p_rgh",),
        "temperature": ("T",),
    }
    pressure_name = "p_rgh"
    problem: ThermalFlowProblem

    def __init__(self, directory: Path, problem: ThermalFlowProblem) -> None:
        """Read the problem's mesh."""
        super().__init__(directory, problem)
        self.dofs["temperature"] = len(self.mesh.cells)
        for condition in problem.heat:
            if condition.tag not in self.mesh.boundaries:  # every outer facet has a flow condition
                raise CaseIssue(_inside(condition))
        self.temperature_level = 0.0
        if problem.gravity is not None:
            self.wall_pressure = "fixedFluxPressure"  # the weight crosses the wall too

    # --- what the case gives ----------------------------------------------------------------

    def prepare(self) -> None:
        """Work out the values OpenFOAM is given, and refuse what it cannot be."""
        super().prepare()
        problem, mesh = self.problem, self.mesh
        given = self.initial_temperature(mesh.centres)
        if problem.coupling is not None:
            self.temperature_level = 0.0
        elif float(np.ptp(given)) == 0:
            self.temperature_level = float(given[0])
        else:
            self.temperature_level = float(mesh.areas @ given) / float(mesh.areas.sum())
        self.start_temperature = given - self.temperature_level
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

    def initial_temperature(self, points: np.ndarray) -> np.ndarray:
        """Return the temperature at the start, by point."""
        problem = self.problem
        pointer = f"{problem.physics}/initial_temperature"
        given = problem.initial_temperature
        return scalar_at(given, pointer, "the temperature", points, self.time.start)

    def heat_at(self, condition: HeatBoundary, points: np.ndarray) -> np.ndarray:
        """Return the temperature or the heat flux a condition prescribes, points x 1."""
        what = "the temperature" if condition.type == "temperature" else "the heat flux"
        return scalar_at(condition.value, f"{condition.pointer}/value", what, points)[:, None]

    # --- the OpenFOAM case -----------------------------------------------------------------

    def boundary_fields(self) -> list[tuple[str, str, str, str, str]]:
        """Return each field's name, class, dimensions, start and conditions by patch."""
        problem = self.problem
        temperature, diffusivity = "", ""
        for condition in problem.conditions:
            name = patch(condition.tag)
            diffusivity += f"{name}\n{{\ntype calculated;\nvalue uniform 0;\n}}\n"
            kind, values = self.heat.get(condition.tag, (None, None))
            if kind is None or values is None:
                heat = "type zeroGradient;"
            elif kind == "temperature":
                level = listed_scalars(values - self.temperature_level)
                heat = f"type fixedValue;\nvalue {level};"
            else:
                slope = listed_scalars(values / problem.conductivity)
                heat = f"type fixedGradient;\ngradient {slope};"
            temperature += f"{name}\n{{\n{heat}\n}}\n"
        start = listed_scalars(self.start_temperature)
        return [
            *super().boundary_fields(),
            ("T", "volScalarField", "0 0 0 1 0 0 0", start, temperature),
            ("alphat", "volScalarField", "0 2 -1 0 0 0 0", "uniform 0", diffusivity),
        ]

    def properties(self) -> str:
        """Return the fluid's properties, for ``transportProperties``."""
        problem = self.problem
        viscosity = problem.dynamic_viscosity / problem.density
        spread = problem.conductivity / (problem.density * problem.specific_heat)
        reference = 0.0
        if problem.gravity is not None:
            reference = problem.reference_temperature - self.temperature_level
        prandtl = f"{viscosity / spread:.17g}"
        weight = f"beta {problem.expansion:.17g};\nTRef {reference:.17g};"
        return f"{super().properties()}\n{weight}\nPr {prandtl};\nPrt 1;"

    def write_case(self, case: Path) -> None:
        """Write everything but the mesh: fields, properties, schemes and solver settings."""
        super().write_case(case)
        write(
            case / "constant" / "g",
            "uniformDimensionedVectorField",
            f"dimensions [0 1 -2 0 0 0 0];\nvalue {vectors([self.problem.gravity or (0, 0, 0)])};",
        )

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

    def part(self) -> CouplingPart | None:
        """Return this run's part in a coupled one."""
        return self.problem.coupling

    # --- the weight of the fluid (ADR 0113) ---------------------------------------------------

    def depth(self, points: np.ndarray) -> np.ndarray:
        """Return g·x at points, points x 1, which OpenFOAM calls ``gh``."""
        return points @ np.array(self.problem.gravity or (0.0, 0.0, 0.0))[:, None]

    def open_pressure(self, tag: int, level: np.ndarray) -> str:
        """Return OpenFOAM's condition for a pressure over the density, faces x 1.

        OpenFOAM is given the whole pressure there, with the weight of the fluid at rest, and
        takes the weight at the temperature it finds from it.
        """
        if self.problem.gravity is None:
            return super().open_pressure(tag, level)
        edges = self.mesh.boundaries[tag]
        middles = (self.mesh.corners[edges[:, 0]] + self.mesh.corners[edges[:, 1]]) / 2
        whole = listed_scalars(level + self.depth(middles))
        return f"type prghPressure;\nrho rhok;\np {whole};\nvalue uniform 0;"

    def cell_pressure(self, folder: Path) -> np.ndarray:
        """Return the pressure over the density in each cell, less the fluid's weight at rest.

        OpenFOAM's ``p_rgh`` leaves out the weight at the temperature in the cell instead.
        """
        found = super().cell_pressure(folder)
        problem = self.problem
        if problem.gravity is None:
            return found
        heat = self.finite(read_internal(folder / "T", len(self.mesh.cells), 1), folder)
        above = heat + self.temperature_level - problem.reference_temperature
        return found - problem.expansion * above * self.depth(self.mesh.centres)

    # --- the results ------------------------------------------------------------------------

    def at_start(self) -> dict[str, list[np.ndarray]]:
        """Return the values at the nodes the case gives at the start, by field."""
        temperature = self.initial_temperature(self.mesh.points)[:, None]
        return {**super().at_start(), "temperature": [temperature]}

    def at_step(self, folder: Path, inner: np.ndarray) -> dict[str, np.ndarray]:
        """Return the values at the nodes after one time step, by field."""
        mesh, cells = self.mesh, len(self.mesh.cells)
        heat = self.finite(read_internal(folder / "T", cells, 1), folder) + self.temperature_level
        temperature = self.at_nodes(heat, np.arange(cells))
        for hot in reversed(self.problem.heat):  # the first in the case wins
            if hot.type == "temperature":
                nodes = np.unique(mesh.edges[hot.tag])
                temperature[nodes] = self.heat_at(hot, mesh.points[nodes])
        return {**super().at_step(folder, inner), "temperature": temperature}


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
    "PRESSURE.*" { solver GAMG; smoother GaussSeidel; tolerance 1e-14; relTol 0.01; }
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
        "(U|PRESSURE|T)" { tolerance TOLERANCE; relTol 0; }
    }
}
relaxationFactors
{
    fields { "PRESSURE.*" PRESSURE_SHARE; }
    equations { "U.*" VELOCITY_SHARE; "T.*" 1; }
}"""
"""One pressure solve in each iteration, so that the residual ``residualControl`` compares,
that of the last solve, is the first's too."""
