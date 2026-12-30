"""Solve a native flow case: write it for OpenFOAM, run the container, read it back (ADR 0084).

Runs in the ``openfoam`` environment, as the process ``run`` starts, outside the container:

    python -m omsys.adapters.openfoam.solver DIRECTORY [--count] [--wall-time SECONDS]
"""

from __future__ import annotations

import argparse
import math
import sys
import time
import traceback
from collections.abc import Callable
from pathlib import Path

import gmsh
import numpy as np

from omsys.adapters.native.outputs import (
    CASE_ISSUE_EXIT,
    CaseIssue,
    write_diagnostics,
    write_results,
)
from omsys.adapters.native.problem import Axis, Value, boundary_not_in_mesh, not_finite
from omsys.adapters.native.vtkhdf import write_field
from omsys.adapters.openfoam.container import IMAGE, OPENFOAM_VERSION, image_platform, run_openfoam
from omsys.adapters.openfoam.foam import (
    PlaneMesh,
    last_time,
    read_internal,
    read_iterations,
    write_case,
    write_mesh,
)
from omsys.adapters.openfoam.problem import FLOW_FIELDS, FlowProblem, VelocityBoundary
from omsys.model.errors import Issue
from omsys.model.expressions import evaluate
from omsys.pipeline.interfaces import ConvergenceRecord, EngineMessage

FOLDER = "openfoam"
"""The OpenFOAM case, in the native case; the container sees nothing else."""

AXES: tuple[Axis, ...] = ("x", "y")
TRIANGLE = 2
"""Gmsh's element type of a triangle of order 1; 1 is its edge."""
VTK_LAGRANGE_TRIANGLE = 69

FLAT = 1e-9
"""The largest extent of the mesh along z, over its largest extent, taken as flat."""

NET_FLOW = 1e-9
"""The largest net flow through the boundary, over the integral of the speed on it.
OpenFOAM stops on a relative imbalance of 1e-8."""

_ABSCISSAE, _WEIGHTS = np.polynomial.legendre.leggauss(8)
"""The rule a boundary velocity is averaged with over a face, exact to degree 15."""

UNIFORM = 1e-9
"""The largest variation of the boundary velocity, over its size, taken as none.
OpenFOAM normalises residuals by how much the fields vary, so with none they are round-off
divided by round-off, and never small."""

RINGS = 6
"""The fewest cells a value at a node is fitted to; with fewer around it, their
neighbours join."""


class Solver:
    """One flow problem, from its files to its result files."""

    def __init__(self, directory: Path) -> None:
        """Read the problem and its mesh."""
        self.directory = directory
        self.problem = FlowProblem.from_json((directory / "problem.json").read_bytes())
        self.timings: dict[str, float] = {}
        self.convergence: list[ConvergenceRecord] = []
        self.messages: list[EngineMessage] = []
        start = time.monotonic()
        self.mesh = self.read_mesh()
        self.timings["read_mesh"] = time.monotonic() - start
        cells = len(self.mesh.triangles)
        self.dofs = {"velocity": len(AXES) * cells, "pressure": cells}

    # --- the mesh ---------------------------------------------------------------------------

    def read_mesh(self) -> PlaneMesh:
        """Return the triangles of the domain, and the edges of every condition."""
        if self.problem.dimension != 2:
            raise CaseIssue(three_dimensions("/mesh"))
        gmsh.initialize(interruptible=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.open(str(self.directory / self.problem.mesh))
            tags, coordinates, _ = gmsh.model.mesh.getNodes()
            triangles = _group(2, self.problem.domain_tag, "/mesh")
            edges = {c.tag: _group(1, c.tag, "/mesh") for c in self.problem.conditions}
        finally:
            gmsh.finalize()
        used, triangles = np.unique(triangles, return_inverse=True)
        triangles = triangles.reshape(-1, 3)
        order = np.argsort(tags)
        places = order[np.searchsorted(tags, used, sorter=order)]
        points = np.asarray(coordinates, dtype=float).reshape(-1, 3)[places]
        self.check_plane(points)
        a, b, c = (points[triangles[:, i], :2] for i in range(3))
        area = (b - a)[:, 0] * (c - a)[:, 1] - (b - a)[:, 1] * (c - a)[:, 0]
        triangles[area < 0] = triangles[area < 0][:, [0, 2, 1]]
        self.areas = np.abs(area) / 2
        return self.connect(points, triangles, used, edges)

    def check_plane(self, points: np.ndarray) -> None:
        """Refuse a surface that is not flat in x and y, the only axes solved for."""
        extent = np.ptp(points, axis=0)
        if extent[2] > FLAT * extent.max():
            raise CaseIssue(
                Issue(
                    "openfoam.outside_xy_plane",
                    "/geometry",
                    "the OpenFOAM backend solves flow in the x-y plane, and the geometry spans "
                    f"{extent[2]:.6g} m along z",
                    expected="one value of z",
                    found=f"{extent[2]:.6g} m",
                    fix="draw the geometry in the x-y plane",
                )
            )

    def check_one_piece(self, cells: int, internal: list[tuple[int, int, int, int]]) -> None:
        """Refuse cells that do not all hang together: each piece has a pressure of its own.

        Two pieces that share a corner only are apart, since nothing flows through a corner.
        """
        neighbours: list[list[int]] = [[] for _ in range(cells)]
        for _, _, one, other in internal:
            neighbours[one].append(other)
            neighbours[other].append(one)
        reached, waiting = {0}, [0]
        while waiting:
            for cell in neighbours[waiting.pop()]:
                if cell not in reached:
                    reached.add(cell)
                    waiting.append(cell)
        if len(reached) < cells:
            raise CaseIssue(
                Issue(
                    "backend.not_well_posed",
                    f"{self.problem.physics}/region",
                    "the domain is in pieces that share no edge, so nothing sets the pressure in "
                    "one against that in another",
                    found=f"{len(reached)} of {cells} cells in the first piece",
                    fix="solve each piece as a case of its own",
                )
            )

    def connect(
        self,
        points: np.ndarray,
        triangles: np.ndarray,
        used: np.ndarray,
        edges: dict[int, np.ndarray],
    ) -> PlaneMesh:
        """Find the edges between cells, and the cell of each boundary edge."""
        left: dict[tuple[int, int], int] = {}
        for cell, (a, b, c) in enumerate(triangles.tolist()):
            for edge in ((a, b), (b, c), (c, a)):
                left[edge] = cell
        internal = [
            (a, b, cell, left[b, a])
            for (a, b), cell in left.items()
            if (b, a) in left and cell < left[b, a]
        ]
        self.check_one_piece(len(triangles), internal)
        outer = {edge: cell for edge, cell in left.items() if edge[::-1] not in left}
        boundaries: dict[int, np.ndarray] = {}
        owners: dict[int, np.ndarray] = {}
        for condition in self.problem.conditions:
            placed = np.searchsorted(used, edges[condition.tag]).tolist()
            found = [e if e in outer else e[::-1] for e in map(tuple, placed)]
            if not found:
                raise CaseIssue(boundary_not_in_mesh(condition))
            if not all(e in outer for e in found):
                raise CaseIssue(_inside(condition))
            boundaries[condition.tag] = np.array(found, dtype=np.int64)
            owners[condition.tag] = np.array([outer.pop(e) for e in found], dtype=np.int64)
        if outer:  # the core finds this before the run (ADR 0084)
            raise ValueError(f"{len(outer)} boundary edges have no condition")
        return PlaneMesh(
            points=points,
            triangles=triangles,
            boundaries=boundaries,
            owners=owners,
            internal=np.array(internal, dtype=np.int64).reshape(-1, 4),
        )

    # --- the boundary velocities ------------------------------------------------------------

    def boundary_velocities(self) -> dict[int, np.ndarray]:
        """Return each condition's velocity averaged over each of its faces, by tag.

        The average, not the value at the centre: a finite volume takes what flows through
        a face, so a flow that is balanced stays so on the mesh.
        """
        found: dict[int, np.ndarray] = {}
        net = speed = 0.0
        for condition in self.problem.conditions:
            edges = self.mesh.boundaries[condition.tag]
            a, b = self.mesh.points[edges[:, 0]], self.mesh.points[edges[:, 1]]
            values = np.zeros((len(edges), 3))
            for s, weight in zip(_ABSCISSAE, _WEIGHTS, strict=True):
                values += weight / 2 * self.velocity(condition, a + (s + 1) / 2 * (b - a))
            along = b - a
            net += float(np.sum(values[:, 0] * along[:, 1] - values[:, 1] * along[:, 0]))
            speed += float(np.sum(np.linalg.norm(values, axis=1) * np.linalg.norm(along, axis=1)))
            found[condition.tag] = values
        if abs(net) > NET_FLOW * speed:
            raise CaseIssue(
                Issue(
                    "backend.net_boundary_flow",
                    f"{self.problem.physics}/boundary_conditions",
                    f"the velocities prescribed let {abs(net):.6g} m^2/s more flow "
                    f"{'out of' if net > 0 else 'into'} the domain than "
                    f"{'into' if net > 0 else 'out of'} it, which no incompressible flow can",
                    found=f"{net:.6g} m^2/s",
                    fix="change the velocities so that as much flows in as out",
                )
            )
        given = np.concatenate(list(found.values()))
        largest = float(np.abs(given).max())
        if largest > 0 and float(np.ptp(given, axis=0).max()) <= UNIFORM * largest:
            raise CaseIssue(
                Issue(
                    "openfoam.uniform_flow",
                    f"{self.problem.physics}/boundary_conditions",
                    "the velocity prescribed is the same on the whole boundary; OpenFOAM measures "
                    "its residuals against how much the flow varies, so it cannot tell when such "
                    "a flow has converged",
                    fix="prescribe a velocity that varies along the boundary",
                )
            )
        return found

    def velocity(self, condition: VelocityBoundary, points: np.ndarray) -> np.ndarray:
        """Return the velocity a condition prescribes at ``points``, points x 3."""
        values = np.zeros((len(points), 3))
        for i, axis in enumerate(AXES):
            function = point_function(
                condition.components.get(axis, 0.0), f"{condition.pointer}/value/{axis}"
            )
            values[:, i] = [function(*p) for p in points.tolist()]
        return values

    # --- the solve --------------------------------------------------------------------------

    def solve(self, wall_time: float | None) -> list[str]:
        """Run OpenFOAM and write the result files; return their fields."""
        problem, start = self.problem, time.monotonic()
        case = self.directory / FOLDER
        write_mesh(case, self.mesh)
        write_case(
            case,
            self.boundary_velocities(),
            problem.dynamic_viscosity / problem.density,
            problem.nonlinear.relative_tolerance,
            problem.nonlinear.max_iterations,
        )
        self.timings["write_case"] = time.monotonic() - start
        self.messages.append(
            EngineMessage(
                severity="info",
                text=f"OpenFOAM {OPENFOAM_VERSION} ran on 1 process in {IMAGE}, {image_platform()}",
            )
        )
        start = time.monotonic()
        status = run_openfoam(case, wall_time)
        self.timings["solve"] = time.monotonic() - start
        self.check(case, status)
        start = time.monotonic()
        cells = len(self.mesh.triangles)
        final = last_time(case)
        if final is None:
            raise FileNotFoundError(f"simpleFoam wrote no fields in {case}")
        velocity = read_internal(final / "U", cells, 3)
        pressure = problem.density * read_internal(final / "p", cells, 1)
        if not (np.all(np.isfinite(velocity)) and np.all(np.isfinite(pressure))):
            raise CaseIssue(not_finite(problem.physics, "the solution"))
        self.write(velocity, pressure)
        self.timings["write_results"] = time.monotonic() - start
        return list(FLOW_FIELDS)

    def check(self, case: Path, status: int) -> None:
        """Read the logs: record the residuals, and stop unless the iteration converged."""
        mesh_log, log = (
            path.read_text("utf-8", errors="replace") if path.is_file() else ""
            for path in (case / "checkMesh.log", case / "simpleFoam.log")
        )
        self.messages += [
            EngineMessage(severity="warning", text=f"checkMesh: {line.strip().lstrip('* ')}")
            for line in mesh_log.splitlines()
            if line.lstrip().startswith("***")
        ]
        if not log:
            raise CaseIssue(
                Issue(
                    "openfoam.container_failed",
                    "",
                    f"the OpenFOAM container ended with status {status} and solved nothing",
                    found=str(status),
                    fix="read the engine log",
                )
            )
        done = read_iterations(log)
        by_system = {
            "velocity": [v for name, v in done.residuals.items() if name.startswith("U")],
            "pressure": [v for name, v in done.residuals.items() if name == "p"],
        }
        self.convergence = [
            ConvergenceRecord(
                iteration=done.count,
                residual=max(values) if all(map(math.isfinite, values)) else None,
                system=system,
                measure="nonlinear",
            )
            for system, values in by_system.items()
            if values
        ]
        limit = self.problem.nonlinear
        worst = max(done.residuals.values(), default=math.inf)
        if status != 0:
            message = f"simpleFoam stopped with status {status} after {done.count} iterations"
            fix = f"read {FOLDER}/simpleFoam.log in the native case"
        elif not worst <= limit.relative_tolerance:
            message = (
                f"the flow did not converge: after {done.count} iterations its largest "
                f"residual is {worst:.3g}, above {limit.relative_tolerance:g}"
            )
            fix = (
                "raise `solver.nonlinear.max_iterations`, or refine the mesh; a flow at a high "
                "Reynolds number may have no steady state"
            )
        else:
            return
        raise CaseIssue(Issue("backend.solver_failed", self.problem.physics, message, fix=fix))

    # --- the results ------------------------------------------------------------------------

    def write(self, velocity: np.ndarray, pressure: np.ndarray) -> None:
        """Write both fields at the mesh nodes, the pressure with mean 0 (ADR 0083)."""
        mesh = self.mesh
        everywhere = np.arange(len(mesh.triangles))
        touching = np.concatenate(list(mesh.owners.values()))
        inner = np.setdiff1d(everywhere, touching)
        flat = self.at_nodes(velocity[:, :2], everywhere)
        speeds = np.hstack([flat, np.zeros((len(flat), 1))])
        for condition in reversed(self.problem.conditions):  # the first in the case wins
            nodes = np.unique(mesh.boundaries[condition.tag])
            speeds[nodes] = self.velocity(condition, mesh.points[nodes])
        if len(inner) < RINGS:
            inner = everywhere
            self.messages.append(
                EngineMessage(
                    severity="warning",
                    text="the mesh has too few cells away from the boundary, so the pressure at "
                    "the nodes is fitted to those along it too, where it is less accurate",
                )
            )
        p = self.at_nodes(pressure, inner)
        p = p - float(self.areas @ p[mesh.triangles, 0].mean(axis=1)) / float(self.areas.sum())
        cells = mesh.triangles.tolist()
        types = [VTK_LAGRANGE_TRIANGLE] * len(cells)
        for field, values in zip(FLOW_FIELDS, (speeds, p), strict=True):
            write_field(self.directory, field, mesh.points, cells, types, values)

    def at_nodes(self, values: np.ndarray, use: np.ndarray) -> np.ndarray:
        """Return cell values carried to the nodes, from the cells ``use``.

        At each node, the value of the linear function that fits the cells around it best,
        by least squares weighted with the inverse of their distance.
        """
        mesh = self.mesh
        centres = mesh.points[mesh.triangles, :2].mean(axis=1)
        around: list[set[int]] = [set() for _ in mesh.points]
        for cell, corners in enumerate(mesh.triangles.tolist()):
            for node in corners:
                around[node].add(cell)
        usable = set(use.tolist())
        found = np.empty((len(mesh.points), values.shape[1]))
        for node, near in enumerate(around):
            cells = set(near)
            while True:
                chosen = np.array(sorted(cells & usable), dtype=np.int64)
                offsets = centres[chosen] - mesh.points[node, :2]
                if len(chosen) >= RINGS and _spread(offsets):
                    break
                wider = {c for k in cells for n in mesh.triangles[k].tolist() for c in around[n]}
                if wider == cells:
                    break
                cells = wider
            distances = np.linalg.norm(offsets, axis=1)
            rows = np.hstack([np.ones((len(chosen), 1)), offsets / distances.mean()])
            weights = (distances.mean() / distances)[:, None]
            fit, *_ = np.linalg.lstsq(rows * weights, values[chosen] * weights, rcond=None)
            found[node] = fit[0]
        return found


def _spread(offsets: np.ndarray) -> bool:
    """Tell whether points lie well off one line, so that they determine a linear function."""
    sizes = np.linalg.svd(offsets - offsets.mean(axis=0), compute_uv=False)
    return bool(sizes[-1] > 0.1 * sizes[0])


def _group(dimension: int, tag: int, pointer: str) -> np.ndarray:
    """Return the node tags of a physical group's elements, elements x nodes."""
    simplex = TRIANGLE if dimension == 2 else 1
    found = []
    for entity in gmsh.model.getEntitiesForPhysicalGroup(dimension, tag):
        kinds, _, nodes = gmsh.model.mesh.getElements(dimension, entity)
        for kind, listed in zip(kinds, nodes, strict=True):
            if kind != simplex:
                name = gmsh.model.mesh.getElementProperties(kind)[0]
                raise CaseIssue(
                    Issue(
                        "openfoam.unsupported_element",
                        pointer,
                        f"the mesh has elements of type {name!r}; the OpenFOAM backend solves "
                        "on straight triangles",
                        found=name,
                        fix="mesh with triangles of order 1",
                    )
                )
            found.append(np.asarray(listed, dtype=np.int64).reshape(-1, dimension + 1))
    return np.concatenate(found) if found else np.empty((0, dimension + 1), dtype=np.int64)


def three_dimensions(pointer: str) -> Issue:
    """Return the issue of a case in three dimensions."""
    return Issue(
        "openfoam.two_dimensions_only",
        pointer,
        "the OpenFOAM backend solves flow in two dimensions only",
        found="3",
        expected="2",
        fix="pose the flow in a plane",
    )


def _inside(condition: VelocityBoundary) -> Issue:
    return Issue(
        "openfoam.boundary_inside",
        f"{condition.pointer}/boundary",
        f"the boundary {condition.region!r} has facets inside the domain, not on its edge, "
        "where the OpenFOAM backend cannot prescribe a velocity",
        found=condition.region,
        fix="cut the domain along it, or choose a boundary of the domain",
    )


def point_function(value: Value, pointer: str) -> Callable[[float, float, float], float]:
    """Return a value in SI as a function of a point, at t = 0.

    It stops the run where the value is not finite; ``pointer`` names it in the case.
    """
    if isinstance(value, float):
        return lambda x, y, z: value
    tree, scale, offset = value.tree, value.scale, value.offset

    def at(x: float, y: float, z: float) -> float:
        try:
            found = scale * evaluate(tree, x=x, y=y, z=z) + offset
        except (ValueError, ArithmeticError):
            found = math.nan
        if not math.isfinite(found):
            where = f"the velocity at ({x:g}, {y:g}) m"
            raise CaseIssue(not_finite(pointer, where))
        return found

    return at


def main(argv: list[str]) -> int:
    """Run the solver on a native case; return the exit status.

    With ``--count``, read the mesh, report the unknowns and solve nothing.
    """
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--count", action="store_true")
    parser.add_argument("--wall-time", type=float)
    given = parser.parse_args(argv)
    issues: list[Issue] = []
    solver: Solver | None = None
    fields: list[str] = []
    status = 0
    try:
        solver = Solver(given.directory)
        if given.count:
            solver.boundary_velocities()  # what a run would refuse, a dry run refuses too
        else:
            fields = solver.solve(given.wall_time)
    except CaseIssue as err:
        issues.append(err.issue)
        status = CASE_ISSUE_EXIT
    except Exception:
        traceback.print_exc()
        return 1
    if fields:
        write_results(given.directory, fields)
    write_diagnostics(
        given.directory,
        issues=issues,
        convergence=solver.convergence if solver else [],
        timings=solver.timings if solver else {},
        messages=solver.messages if solver else [],
        dofs=solver.dofs if solver else {},
        counted=given.count,
    )
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
