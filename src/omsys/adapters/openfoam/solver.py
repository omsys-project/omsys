"""Solve a native flow case: write it for OpenFOAM, run the container, read it back (ADR 0084).

Runs in the ``openfoam`` environment, as the process ``run`` starts, outside the container:

    python -m omsys.adapters.openfoam.solver DIRECTORY [--count] [--wall-time SECONDS]
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
import traceback
from collections.abc import Callable
from functools import partial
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
from omsys.adapters.openfoam import space
from omsys.adapters.openfoam.cells import (
    around_nodes,
    counterclockwise,
    measure,
    shares,
    split,
    swap_edges,
)
from omsys.adapters.openfoam.container import IMAGE, OPENFOAM_VERSION, image_platform, run_openfoam
from omsys.adapters.openfoam.foam import (
    PRESSURE_CONDITION,
    PlaneMesh,
    last_time,
    listed_scalars,
    listed_vectors,
    patch,
    read_internal,
    read_iterations,
    write_case,
)
from omsys.adapters.openfoam.problem import (
    FLOW_FIELDS,
    FlowBoundary,
    FlowProblem,
    HeatBoundary,
    ThermalFlowProblem,
)
from omsys.adapters.openfoam.relay import PortUnavailable
from omsys.adapters.openfoam.space import SpaceMesh
from omsys.model.errors import Issue
from omsys.model.expressions import evaluate
from omsys.pipeline.interfaces import ConvergenceRecord, CouplingPart, EngineMessage

FOLDER = "openfoam"
"""The OpenFOAM case, in the native case; the container sees nothing else."""

AXES: tuple[Axis, ...] = ("x", "y", "z")
ELEMENTS = {(2, 1): {1: 2}, (2, 2): {2: 3, 3: 4}, (3, 2): {2: 3}, (3, 3): {4: 4}}
"""By the dimension of the flow and of the elements, Gmsh's types of those taken, and how many
nodes each has."""
SOLVED_ON = {2: "triangles and quadrilaterals", 3: "tetrahedra"}
VTK_LAGRANGE = {3: 69, 4: 70}
"""VTK's type of a triangle and of a quadrilateral, by the number of nodes."""
VTK_LAGRANGE_TETRAHEDRON = 71

FLAT = 1e-9
"""The largest extent of the mesh along z, over its largest extent, taken as flat."""

NET_FLOW = 1e-9
"""The largest net flow through the boundary, over the integral of the speed on it.
OpenFOAM stops on a relative imbalance of 1e-8."""

UNIFORM = 1e-9
"""The largest variation of the boundary velocity, over its size, taken as none.
OpenFOAM normalises residuals by how much the fields vary, so with none they are round-off
divided by round-off, and never small."""

RINGS = {2: 6, 3: 12}
"""By dimension, the fewest cells a value at a node is fitted to; with fewer around it, their
neighbours join."""


class FlowSolver:
    """What every flow problem needs: its mesh, and cell values carried to the nodes."""

    fields: tuple[str, ...]
    """The result fields it writes."""

    wall_pressure = PRESSURE_CONDITION
    """OpenFOAM's condition on the pressure where the velocity is given."""

    def __init__(self, directory: Path, problem: FlowProblem) -> None:
        """Read the problem's mesh."""
        self.directory = directory
        self.problem = problem
        self.timings: dict[str, float] = {}
        self.convergence: list[ConvergenceRecord] = []
        self.messages: list[EngineMessage] = []
        start = time.monotonic()
        self.mesh = self.read_mesh()
        self.timings["read_mesh"] = time.monotonic() - start
        self.dofs: dict[str, int] = {}
        self.pressure_level = 0.0
        """What OpenFOAM's pressure is counted from: the mean prescribed."""
        self._weights: dict[bytes, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}

    def prepare(self) -> None:
        """Work out what OpenFOAM is given; refuse what it cannot be."""
        self.velocities: dict[int, np.ndarray] = {}
        self.pressures: dict[int, np.ndarray] = {}
        net = speed = 0.0
        for condition in self.problem.conditions:
            if condition.type == "velocity":
                values, through, size = self.on_faces(
                    condition.tag, partial(velocity_at, condition)
                )
                self.velocities[condition.tag] = values
                net, speed = net + through, speed + size
            elif condition.type == "pressure":
                values = self.on_faces(condition.tag, partial(pressure_at, condition))[0]
                self.pressures[condition.tag] = values
        if self.pressures:
            values = np.concatenate(list(self.pressures.values()))
            flat = float(np.ptp(values)) == 0
            self.pressure_level = float(values[0, 0] if flat else values.mean())
        else:
            self.check_net_flow(net, speed)

    def solve(self, wall_time: float | None) -> None:
        """Run OpenFOAM and write the result files."""
        raise NotImplementedError

    def run(
        self,
        case: Path,
        application: str,
        wall_time: float | None,
        part: CouplingPart | None = None,
    ) -> tuple[int, str]:
        """Run OpenFOAM on ``case``; return its exit status and its log."""
        self.messages.append(
            EngineMessage(
                severity="info",
                text=f"OpenFOAM {OPENFOAM_VERSION} ran on 1 process in {IMAGE}, {image_platform()}",
            )
        )
        start = time.monotonic()
        try:
            status = run_openfoam(case, application, wall_time, part)
        except PortUnavailable as err:
            assert part is not None
            message = f"the solvers could not be connected: {err}"
            raise CaseIssue(
                Issue("openfoam.port_unavailable", part.pointer, message, fix="run it again")
            ) from err
        self.timings["solve"] = time.monotonic() - start
        mesh_log, log = (
            path.read_text("utf-8", errors="replace") if path.is_file() else ""
            for path in (case / "checkMesh.log", case / f"{application}.log")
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
        return status, log

    # --- the mesh ---------------------------------------------------------------------------

    def read_mesh(self) -> PlaneMesh | SpaceMesh:
        """Return the mesh of the domain, and the facets of every condition."""
        width = self.problem.dimension
        gmsh.initialize(interruptible=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.open(str(self.directory / self.problem.mesh))
            tags, coordinates, _ = gmsh.model.mesh.getNodes()
            elements = _group(width, width, self.problem.domain_tag, "/mesh")
            sides = {
                c.tag: _group(width, width - 1, c.tag, "/mesh")[width]
                for c in self.problem.conditions
            }
        finally:
            gmsh.finalize()
        used, listed = np.unique(
            np.concatenate([rows.ravel() for rows in elements.values()]), return_inverse=True
        )
        order = np.argsort(tags)
        places = order[np.searchsorted(tags, used, sorter=order)]
        points = np.asarray(coordinates, dtype=float).reshape(-1, 3)[places]
        if width == 3:
            return self.fill(points, listed.reshape(-1, 4), used, sides)
        self.check_plane(points)
        triangles = listed[: elements[3].size].reshape(-1, 3)
        quadrilaterals = listed[elements[3].size :].reshape(-1, 4)
        triangles = counterclockwise(points, triangles)
        quadrilaterals = counterclockwise(points, quadrilaterals)
        self.elements = [*triangles.tolist(), *quadrilaterals.tolist()]
        self.types = [VTK_LAGRANGE[len(row)] for row in self.elements]
        self.shares = shares(points, triangles) + shares(points, quadrilaterals)
        both = [triangles, split(points, quadrilaterals)]
        return self.connect(points, np.concatenate(both), used, sides)

    def fill(
        self,
        points: np.ndarray,
        tetrahedra: np.ndarray,
        used: np.ndarray,
        sides: dict[int, np.ndarray],
    ) -> SpaceMesh:
        """Find the facets of every condition, and build the cells around the nodes."""
        tetrahedra = space.orient(points, tetrahedra)
        self.elements = tetrahedra.tolist()
        self.types = [VTK_LAGRANGE_TETRAHEDRON] * len(tetrahedra)
        size = np.abs(space.volumes(points, tetrahedra)) / 4
        self.shares = np.bincount(tetrahedra.ravel(), np.repeat(size, 4), len(points))
        rows, other = space.facets(tetrahedra)
        inner = np.flatnonzero(other > np.arange(len(other)))
        pairs = np.stack([inner // 4, other[inner] // 4], axis=1)
        self.check_one_piece(len(tetrahedra), [(int(a), int(b)) for a, b in pairs])
        places = np.sort(rows, axis=1).tolist()
        outer = {tuple(places[f]): f for f in np.flatnonzero(other < 0).tolist()}
        found: dict[int, np.ndarray] = {}
        for condition in self.problem.conditions:
            placed = np.sort(np.searchsorted(used, sides[condition.tag]), axis=1).tolist()
            if not placed:
                raise CaseIssue(boundary_not_in_mesh(condition))
            numbers = [outer.pop(tuple(row), -1) for row in placed]
            if min(numbers) < 0:
                raise CaseIssue(_inside(condition))
            found[condition.tag] = np.array(numbers, dtype=np.int64)
        if outer:  # the core finds this before the run (ADR 0084)
            raise ValueError(f"{len(outer)} boundary facets have no condition")
        return space.around_nodes(points, tetrahedra, found)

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

    def check_one_piece(self, cells: int, pairs: list[tuple[int, int]]) -> None:
        """Refuse cells that do not all hang together: each piece has a pressure of its own.

        Two pieces that share no more than a corner, or in three dimensions an edge, are apart,
        since nothing flows through it.
        """
        neighbours: list[list[int]] = [[] for _ in range(cells)]
        for one, other in pairs:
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
        """Find the edges of every condition, and build the cells around the nodes."""
        left: dict[tuple[int, int], int] = {}
        for cell, (a, b, c) in enumerate(triangles.tolist()):
            for edge in ((a, b), (b, c), (c, a)):
                left[edge] = cell
        pairs = [
            (cell, left[b, a])
            for (a, b), cell in left.items()
            if (b, a) in left and cell < left[b, a]
        ]
        self.check_one_piece(len(triangles), pairs)
        outer = {edge: cell for edge, cell in left.items() if edge[::-1] not in left}
        sides: dict[int, list[tuple[int, int]]] = {}
        for condition in self.problem.conditions:
            placed = np.searchsorted(used, edges[condition.tag]).tolist()
            found = [e if e in outer else e[::-1] for e in map(tuple, placed)]
            if not found:
                raise CaseIssue(boundary_not_in_mesh(condition))
            if not all(e in outer for e in found):
                raise CaseIssue(_inside(condition))
            sides[condition.tag] = found
            for e in found:
                del outer[e]
        if outer:  # the core finds this before the run (ADR 0084)
            raise ValueError(f"{len(outer)} boundary edges have no condition")
        return with_cells(points, triangles, sides)

    # --- values given in the case ---------------------------------------------------------

    def on_faces(
        self, tag: int, values: Callable[[np.ndarray], np.ndarray]
    ) -> tuple[np.ndarray, float, float]:
        """Return ``values`` averaged over each face of a boundary, faces x components.

        With it come the net flow out through the boundary and the integral of the speed on
        it, when the values are velocities. The average, not the value at the centre: a
        finite volume takes what flows through a face, so a flow that is balanced stays so
        on the mesh.
        """
        places, on, shares, areas = self.mesh.rule(tag)
        given = shares[:, None] * values(places)
        found = np.stack([np.bincount(on, column, len(areas)) for column in given.T], axis=1)
        if found.shape[1] != 3:
            return found, 0.0, 0.0
        net = float(np.sum(found * areas))
        sizes = np.linalg.norm(areas, axis=1)
        return found, net, float(np.linalg.norm(found, axis=1) @ sizes)

    def middles(self, tag: int) -> np.ndarray:
        """Return the middle of each face of a boundary, faces x 3."""
        return self.on_faces(tag, lambda points: points)[0]

    def check_net_flow(self, net: float, speed: float) -> None:
        """Refuse prescribed velocities that let more into a closed domain than out of it."""
        unit = f"m^{self.problem.dimension}/s"
        if abs(net) > NET_FLOW * speed:
            raise CaseIssue(
                Issue(
                    "backend.net_boundary_flow",
                    f"{self.problem.physics}/boundary_conditions",
                    f"the velocities prescribed let {abs(net):.6g} {unit} more flow "
                    f"{'out of' if net > 0 else 'into'} the domain than "
                    f"{'into' if net > 0 else 'out of'} it, which no incompressible flow can",
                    found=f"{net:.6g} {unit}",
                    fix="change the velocities so that as much flows in as out",
                )
            )

    def check_varies(self, start: np.ndarray | None = None) -> None:
        """Refuse a flow that is the same everywhere and is not at rest.

        ``start`` is the velocity at the start of a run in time, points x 3.
        """
        parts = [*([] if start is None else [start]), *self.velocities.values()]
        if self.problem.moving:
            parts.append(np.zeros((1, 3)))  # the solid is at rest where the run starts
        given = np.concatenate(parts) if parts else np.zeros((1, 3))
        largest = float(np.abs(given).max())
        if largest == 0 or float(np.ptp(given, axis=0).max()) > UNIFORM * largest:
            return
        for condition in self.problem.conditions:  # a slip boundary the flow crosses turns it
            if condition.type != "slip":
                continue
            areas = self.mesh.rule(condition.tag)[3]
            across = np.abs(areas @ given[0])
            if float(across.max()) > UNIFORM * largest * float(np.linalg.norm(areas, axis=1).max()):
                return
        levels = list(self.pressures.values())
        if levels and float(np.ptp(np.concatenate(levels))) > 0:
            return
        where = "on the boundary" if start is None else "at the start and on the boundary"
        raise CaseIssue(
            Issue(
                "openfoam.uniform_flow",
                f"{self.problem.physics}/boundary_conditions",
                f"the velocity is the same everywhere {where}; OpenFOAM measures its residuals "
                "against how much the flow varies, so it cannot tell when such a flow has "
                "converged",
                fix="prescribe a velocity that varies, such as 0 on a wall",
            )
        )

    def flow_patches(self) -> tuple[str, str]:
        """Return OpenFOAM's conditions on the velocity and on the pressure, by patch."""
        velocity, pressure = "", ""
        for condition in self.problem.conditions:
            tag, name = condition.tag, patch(condition.tag)
            flow = f"type {self.wall_pressure};"
            if condition.type == "moving":
                velocity += f"{name}\n{{\ntype movingWallVelocity;\nvalue uniform (0 0 0);\n}}\n"
                pressure += f"{name}\n{{\n{flow}\n}}\n"
                continue
            if tag in self.velocities:
                speed = f"type fixedValue;\nvalue {listed_vectors(self.velocities[tag])};"
            elif tag in self.pressures:
                speed = "type zeroGradient;"
                level = (self.pressures[tag] - self.pressure_level) / self.problem.density
                flow = self.open_pressure(tag, level)
            else:
                speed = "type slip;"
            velocity += f"{name}\n{{\n{speed}\n}}\n"
            pressure += f"{name}\n{{\n{flow}\n}}\n"
        return velocity, pressure

    def open_pressure(self, tag: int, level: np.ndarray) -> str:
        """Return OpenFOAM's condition for a pressure over the density, faces x 1."""
        return f"type fixedValue;\nvalue {listed_scalars(level)};"

    def inner_cells(self) -> np.ndarray:
        """Return the cells the pressure at the nodes is fitted to.

        Those on a boundary with no ``pressure`` condition are left out, as the pressure is
        less accurate there (ADR 0084).
        """
        everywhere = np.arange(self.mesh.count)
        beside = [self.mesh.owners[c.tag] for c in self.problem.conditions if c.type != "pressure"]
        inner = np.setdiff1d(everywhere, np.concatenate([np.zeros(0, dtype=int), *beside]))
        if len(inner) < RINGS[self.problem.dimension]:
            self.warn_few_cells()
            return everywhere
        return inner

    def flow_at_nodes(
        self, velocity: np.ndarray, pressure: np.ndarray, inner: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        """Return the velocity and the pressure at the nodes, from the cells' values.

        Nodes on a boundary have what the case prescribes there. Without a ``pressure``
        condition the pressure has the mean 0 (ADR 0083).
        """
        mesh = self.mesh
        speeds = np.zeros((len(mesh.points), 3))
        width = self.problem.dimension
        speeds[:, :width] = self.at_nodes(velocity[:, :width], np.arange(mesh.count))
        found = self.at_nodes(pressure, inner) + self.pressure_level
        for condition in reversed(self.problem.conditions):  # the first in the case wins
            nodes = np.unique(mesh.edges[condition.tag])
            if condition.type == "velocity":
                speeds[nodes] = velocity_at(condition, mesh.points[nodes])
            elif condition.type == "pressure":
                found[nodes] = pressure_at(condition, mesh.points[nodes])
        return speeds, found if self.pressures else self.centred(found)

    def centred(self, pressure: np.ndarray) -> np.ndarray:
        """Return nodal values shifted so that their mean over the domain is 0 (ADR 0083)."""
        mean = self.shares @ pressure[:, 0] / self.shares.sum()
        return np.asarray(pressure - float(mean))

    def warn_few_cells(self) -> None:
        """Say that the pressure at the nodes is fitted to the cells along the boundary too."""
        self.messages.append(
            EngineMessage(
                severity="warning",
                text="the mesh has too few cells away from the boundary, so the pressure at "
                "the nodes is fitted to those along it too, where it is less accurate",
            )
        )

    def at_nodes(self, values: np.ndarray, use: np.ndarray) -> np.ndarray:
        """Return cell values carried to the nodes, from the cells ``use``.

        At a node whose own cell is one of them, the cell's value, carried from its centroid to
        the node along the gradient that fits the cells next to it best. At another node, the
        value of the linear function that fits the cells around it best. Both are by least
        squares weighted with the inverse of the distance.
        """
        key = use.tobytes()
        if key not in self._weights:
            self._weights[key] = self.node_weights(use)
        nodes, cells, weights = self._weights[key]
        count = len(self.mesh.points)
        columns = [
            np.bincount(nodes, weights=weights * column[cells], minlength=count)
            for column in values.T
        ]
        return np.stack(columns, axis=1)

    def node_weights(self, use: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Return what each cell's value counts at each node, as nodes, cells and weights."""
        mesh = self.mesh
        width = self.problem.dimension
        centres = mesh.centres[:, :width]
        fewest = RINGS[width]
        beside: list[set[int]] = [{cell} for cell in range(mesh.count)]
        for one, other in mesh.pairs().tolist():
            beside[one].add(other)
            beside[other].add(one)
        own: list[list[int]] = [[] for _ in mesh.points]
        for cell, node in enumerate(mesh.nodes.tolist()):
            own[node].append(cell)
        usable = set(use.tolist())
        nodes, listed, found = [], [], []
        for node, mine in enumerate(own):
            if mine[0] in usable:
                near = np.array(sorted(beside[mine[0]] & usable - {mine[0]}), dtype=np.int64)
                steps = centres[near] - centres[mine[0]]
                if len(near) >= width and _wide(steps):
                    nodes.append(np.full(len(near) + 1, node))
                    listed.append(np.append(near, mine[0]))
                    found.append(_carried(steps, mesh.points[node, :width] - centres[mine[0]]))
                    continue
            cells = set().union(*(beside[c] for c in mine))
            while True:
                chosen = np.array(sorted(cells & usable), dtype=np.int64)
                offsets = centres[chosen] - mesh.points[node, :width]
                if len(chosen) >= fewest and _spread(offsets):
                    break
                wider = set().union(*(beside[c] for c in cells))
                if wider == cells:
                    break
                cells = wider
            distances = np.linalg.norm(offsets, axis=1)
            rows = np.hstack([np.ones((len(chosen), 1)), offsets / distances.mean()])
            weights = distances.mean() / distances
            fit = np.linalg.pinv(rows * weights[:, None])[0] * weights
            nodes.append(np.full(len(chosen), node))
            listed.append(chosen)
            found.append(fit)
        return np.concatenate(nodes), np.concatenate(listed), np.concatenate(found)


class Solver(FlowSolver):
    """Steady flow, with ``simpleFoam``."""

    fields = FLOW_FIELDS
    problem: FlowProblem

    def __init__(self, directory: Path, problem: FlowProblem) -> None:
        """Read the problem's mesh."""
        super().__init__(directory, problem)
        cells = self.mesh.count
        self.dofs = {"velocity": problem.dimension * cells, "pressure": cells}

    def prepare(self) -> None:
        """Work out what OpenFOAM is given, which a dry run refuses too."""
        super().prepare()
        self.check_varies()

    # --- the solve --------------------------------------------------------------------------

    def solve(self, wall_time: float | None) -> None:
        """Run OpenFOAM and write the result files."""
        problem, start = self.problem, time.monotonic()
        self.prepare()
        case = self.directory / FOLDER
        self.mesh.write(case)
        write_case(
            case,
            *self.flow_patches(),
            problem.dynamic_viscosity / problem.density,
            problem.nonlinear.relative_tolerance,
            problem.nonlinear.max_iterations,
            flat=problem.dimension == 2,
        )
        self.timings["write_case"] = time.monotonic() - start
        self.check(*self.run(case, "simpleFoam", wall_time))
        start = time.monotonic()
        cells = self.mesh.count
        final = last_time(case)
        if final is None:
            raise FileNotFoundError(f"simpleFoam wrote no fields in {case}")
        velocity = read_internal(final / "U", cells, 3)
        pressure = problem.density * read_internal(final / "p", cells, 1)
        if not (np.all(np.isfinite(velocity)) and np.all(np.isfinite(pressure))):
            raise CaseIssue(not_finite(problem.physics, "the solution"))
        self.write(velocity, pressure)
        self.timings["write_results"] = time.monotonic() - start

    def check(self, status: int, log: str) -> None:
        """Read the log: record the residuals, and stop unless the iteration converged."""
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
        """Write both fields at the mesh nodes."""
        found = self.flow_at_nodes(velocity, pressure, self.inner_cells())
        for field, values in zip(FLOW_FIELDS, found, strict=True):
            write_field(self.directory, field, self.mesh.points, self.elements, self.types, values)


def _spread(offsets: np.ndarray) -> bool:
    """Tell whether points lie well off one line, so that they determine a linear function."""
    sizes = np.linalg.svd(offsets - offsets.mean(axis=0), compute_uv=False)
    return bool(sizes[-1] > 0.1 * sizes[0])


def _wide(steps: np.ndarray) -> bool:
    """Tell whether steps from one point determine a gradient."""
    sizes = np.linalg.svd(steps, compute_uv=False)
    return bool(sizes[-1] > 0.1 * sizes[0])


def _carried(steps: np.ndarray, to: np.ndarray) -> np.ndarray:
    """Return what the values at ``steps`` from a point, and last the point's own, count ``to``.

    The gradient is fitted by least squares, weighted with the inverse of the distance.
    """
    weights = 1 / np.linalg.norm(steps, axis=1)
    counts = to @ (np.linalg.pinv(steps * weights[:, None]) * weights)
    return np.append(counts, 1 - counts.sum())


def with_cells(
    points: np.ndarray, triangles: np.ndarray, sides: dict[int, list[tuple[int, int]]]
) -> PlaneMesh:
    """Return the mesh with its cells; ``sides`` has the boundary edges, counterclockwise."""
    built = around_nodes(points, swap_edges(points, triangles), sides)
    left = {
        (corner, cell[(i + 1) % len(cell)]): number
        for number, cell in enumerate(built.cells)
        for i, corner in enumerate(cell)
    }
    internal = [
        (a, b, cell, left[b, a])
        for (a, b), cell in left.items()
        if (b, a) in left and cell < left[b, a]
    ]
    areas, centres = measure(built.corners, built.cells)
    return PlaneMesh(
        points=points,
        triangles=triangles,
        edges={tag: np.array(edges, dtype=np.int64) for tag, edges in sides.items()},
        corners=built.corners,
        cells=built.cells,
        nodes=built.nodes,
        areas=areas,
        centres=centres,
        boundaries={tag: found[:, :2] for tag, found in built.boundaries.items()},
        owners={tag: found[:, 2] for tag, found in built.boundaries.items()},
        internal=np.array(internal, dtype=np.int64).reshape(-1, 4),
    )


def _group(flow: int, dimension: int, tag: int, pointer: str) -> dict[int, np.ndarray]:
    """Return the node tags of a physical group's elements, by how many nodes an element has.

    Each is an array, elements x nodes.
    """
    known = ELEMENTS[flow, dimension]
    found = {n: [np.empty((0, n), dtype=np.int64)] for n in known.values()}
    for entity in gmsh.model.getEntitiesForPhysicalGroup(dimension, tag):
        kinds, _, nodes = gmsh.model.mesh.getElements(dimension, entity)
        for kind, listed in zip(kinds, nodes, strict=True):
            if kind not in known:
                name = gmsh.model.mesh.getElementProperties(kind)[0]
                raise CaseIssue(
                    Issue(
                        "openfoam.unsupported_element",
                        pointer,
                        f"the mesh has elements of type {name!r}; the OpenFOAM backend solves "
                        f"on straight {SOLVED_ON[flow]}",
                        found=name,
                        fix=f"mesh with {SOLVED_ON[flow]} of order 1",
                    )
                )
            found[known[kind]].append(np.asarray(listed, dtype=np.int64).reshape(-1, known[kind]))
    return {n: np.concatenate(rows) for n, rows in found.items()}


def _inside(condition: FlowBoundary | HeatBoundary) -> Issue:
    return Issue(
        "openfoam.boundary_inside",
        f"{condition.pointer}/boundary",
        f"the boundary {condition.region!r} has facets inside the domain, not on its edge, "
        "where the OpenFOAM backend cannot prescribe anything",
        found=condition.region,
        fix="cut the domain along it, or choose a boundary of the domain",
    )


def velocity_at(condition: FlowBoundary, points: np.ndarray) -> np.ndarray:
    """Return the velocity a condition prescribes at ``points``, points x 3."""
    return vector_at(condition.components, f"{condition.pointer}/value", points, 0.0)


def pressure_at(condition: FlowBoundary, points: np.ndarray) -> np.ndarray:
    """Return the pressure a condition prescribes at ``points``, points x 1."""
    assert condition.pressure is not None
    pointer = f"{condition.pointer}/value"
    return scalar_at(condition.pressure, pointer, "the pressure", points)[:, None]


def vector_at(
    components: dict[Axis, Value], pointer: str, points: np.ndarray, t: float
) -> np.ndarray:
    """Return a vector of the case at ``points``, points x 3; components left out are 0."""
    values = np.zeros((len(points), 3))
    for i, axis in enumerate(AXES):
        given = components.get(axis, 0.0)
        values[:, i] = scalar_at(given, f"{pointer}/{axis}", "the velocity", points, t)
    return values


def scalar_at(
    value: Value, pointer: str, what: str, points: np.ndarray, t: float = 0.0
) -> np.ndarray:
    """Return a value of the case in SI at ``points`` at the time ``t``.

    It stops the run where the value is not finite; ``pointer`` names it in the case.
    """
    function = point_function(value, pointer, what, t)
    return np.array([function(*p) for p in points.tolist()], dtype=float)


def point_function(
    value: Value, pointer: str, what: str, t: float
) -> Callable[[float, float, float], float]:
    """Return a value in SI as a function of a point."""
    if isinstance(value, float):
        return lambda x, y, z: value
    tree, scale, offset = value.tree, value.scale, value.offset

    def at(x: float, y: float, z: float) -> float:
        try:
            found = scale * evaluate(tree, x=x, y=y, z=z, t=t) + offset
        except (ValueError, ArithmeticError):
            found = math.nan
        if not math.isfinite(found):
            where = f"{what} at ({x:g}, {y:g}, {z:g}) m"
            raise CaseIssue(not_finite(pointer, where))
        return found

    return at


def solver_of(directory: Path) -> FlowSolver:
    """Return the solver of the native case in ``directory``."""
    text = (directory / "problem.json").read_bytes()
    given = json.loads(text)
    from omsys.adapters.openfoam.transient import ThermalSolver, TransientSolver

    if "specific_heat" in given:
        return ThermalSolver(directory, ThermalFlowProblem.from_json(text))
    if given.get("time") is not None:
        return TransientSolver(directory, FlowProblem.from_json(text))
    return Solver(directory, FlowProblem.from_json(text))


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
    solver: FlowSolver | None = None
    fields: list[str] = []
    status = 0
    try:
        solver = solver_of(given.directory)
        if given.count:
            solver.prepare()  # what a run would refuse, a dry run refuses too
        else:
            solver.solve(given.wall_time)
            fields = list(solver.fields)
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
