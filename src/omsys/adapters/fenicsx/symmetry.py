"""Hold the displacement normal to planes at an angle to the axes (ADR 0118).

A Dirichlet condition of dolfinx fixes components along the axes. Here every condition at a node
is an equation ``c . u = g`` with a unit vector ``c``. With an orthonormal basis ``C`` of them,
``P = I - C^T C`` takes the held directions out of a displacement, and

    (P A P + s (I - P)) u = P (b - A g) + s g

has the solution of the constrained problem: exactly, with a matrix that stays symmetric and
positive definite, for any scale ``s`` above 0.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
from dolfinx import fem
from dolfinx.fem.petsc import LinearProblem, assemble_matrix, assemble_vector
from petsc4py import PETSc

from omsys.adapters.native.outputs import CaseIssue
from omsys.model.errors import Issue

PARALLEL = 1e-6
"""The sine of the angle below which two held directions at a node are one."""

AGREES = 1e-9
"""The difference between two values for one direction, over the largest, taken as none."""


@dataclass(frozen=True)
class Plane:
    """A plane of symmetry: the nodes on it, its unit normal and the condition."""

    nodes: np.ndarray
    normal: np.ndarray
    pointer: str


@dataclass(frozen=True)
class Direction:
    """A held direction at one node."""

    node: int
    along: np.ndarray
    value: float
    pointer: str


def directions(
    space: Any, bcs: list[tuple[fem.DirichletBC, str, int | None]], planes: list[Plane]
) -> list[Direction]:
    """Return orthonormal held directions at the nodes of this rank, each from one condition.

    A direction that earlier conditions hold already is left out, where their value agrees.
    """
    width = space.dofmap.index_map_bs
    owned = space.dofmap.index_map.size_local
    found: dict[int, list[Direction]] = {}
    largest = 0.0

    def hold(node: int, along: np.ndarray, value: float, pointer: str) -> None:
        here = found.setdefault(node, [])
        for other in here:
            part = float(along @ other.along)
            along, value = along - part * other.along, value - part * other.value
        length = float(np.linalg.norm(along))
        if length > PARALLEL:
            here.append(Direction(node, along / length, value / length, pointer))
        elif abs(value) > AGREES * largest:
            at = ", ".join(f"{c:g}" for c in space.tabulate_dof_coordinates()[node][:width])
            raise CaseIssue(
                Issue(
                    "backend.conflicting_supports",
                    pointer,
                    f"at ({at}) m other conditions move the body through this plane of symmetry",
                    fix="prescribe a displacement that stays in the plane where they meet",
                )
            )

    values = []
    for bc, pointer, axis in bcs:
        given = fem.Function(space)
        bc.set(given.x.array)
        dofs = bc.dof_indices()[0]
        largest = max(largest, float(np.max(np.abs(given.x.array[dofs]), initial=0.0)))
        values.append((dofs, given.x.array, pointer, axis))
    largest = float(space.mesh.comm.allreduce(largest, op=_max()))
    taken: set[int] = set()
    for dofs, given_at, pointer, axis in values:
        for dof in dofs.tolist():
            if dof < owned * width and dof not in taken:  # the first condition on it counts
                taken.add(dof)
                hold(dof // width, np.eye(width)[axis or 0], float(given_at[dof]), pointer)
    for plane in planes:
        for node in plane.nodes[plane.nodes < owned].tolist():
            hold(node, plane.normal, 0.0, plane.pointer)
    return [d for here in found.values() for d in here]


def _max() -> Any:
    from mpi4py import MPI

    return MPI.MAX


class HeldProblem(LinearProblem):  # type: ignore[misc]
    """A linear problem for a displacement held in any directions."""

    held: list[Direction]
    whole: Any = None
    """The matrix without the conditions, kept for the next time step."""

    def hold(self, held: list[Direction]) -> None:
        """Set the held directions of this rank's nodes."""
        self.held = held

    def solve(self) -> Any:
        """Assemble, take the held directions out, and solve."""
        space = self.u.function_space
        width, index_map = space.dofmap.index_map_bs, space.dofmap.index_map
        first = index_map.local_range[0]
        rows = index_map.size_local * width

        if self.whole is None:
            self.whole = self.A
        else:
            self.A.destroy()  # of the last step
        whole = self.whole
        whole.zeroEntries()
        assemble_matrix(whole, self.a)
        whole.assemble()
        rhs = self.b
        with rhs.localForm() as local:
            local.set(0.0)
        assemble_vector(rhs, self.L)
        rhs.ghostUpdate(PETSc.InsertMode.ADD, PETSc.ScatterMode.REVERSE)

        diagonal = whole.getDiagonal()
        scale = float(diagonal.sum()) / diagonal.getSize()
        blocks = np.tile(np.eye(width), (index_map.size_local, 1, 1))
        given = rhs.duplicate()
        with given.localForm() as local:
            local.set(0.0)
        for d in self.held:
            blocks[d.node] -= np.outer(d.along, d.along)
            given.array[d.node * width : (d.node + 1) * width] += d.value * d.along
        sizes = ((rows, None), (rows, None))
        taken_out = PETSc.Mat().createAIJ(sizes, nnz=(width, 0), comm=whole.comm)
        taken_out.setBlockSize(width)
        kept = taken_out.duplicate()
        for node in range(index_map.size_local):
            at = np.arange((first + node) * width, (first + node + 1) * width, dtype=np.int32)
            taken_out.setValues(at, at, blocks[node])
            kept.setValues(at, at, scale * (np.eye(width) - blocks[node]))
        taken_out.assemble()
        kept.assemble()

        held = whole.ptap(taken_out)
        held.axpy(1.0, kept, structure=PETSc.Mat.Structure.SUBSET_NONZERO_PATTERN)
        near = whole.getNearNullSpace()
        if near.handle:
            held.setNearNullSpace(near)
        moved = rhs.duplicate()
        whole.mult(given, moved)
        rhs.axpy(-1.0, moved)
        taken_out.mult(rhs, moved)
        moved.axpy(scale, given)
        moved.copy(rhs)

        self.solver.setOperators(held)
        self._A = held
        for done in (taken_out, kept, moved, diagonal):
            done.destroy()
        self.solver.solve(rhs, self.x)
        given.destroy()
        self.x.ghostUpdate(PETSc.InsertMode.INSERT, PETSc.ScatterMode.FORWARD)
        with self.x.localForm() as local:
            self.u.x.array[:] = local.array_r[: self.u.x.array.size]
        return self.u
