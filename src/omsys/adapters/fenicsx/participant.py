"""The FEniCSx solver's side of a coupled run, as a participant of preCICE (ADR 0092).

It calls preCICE itself: preCICE's own FEniCSx adapter gives the points of an interface more
than once, which the mapping with radial basis functions cannot take (ADR 0090).
"""

from __future__ import annotations

from typing import Any

import numpy as np
import ufl
from dolfinx import fem, la
from dolfinx.fem.petsc import assemble_matrix
from mpi4py import MPI
from petsc4py import PETSc

from omsys.pipeline.interfaces import CouplingPart


class Participant:
    """Exchanges the temperature and the heat flux on the interface with the other solver.

    The points are the degrees of freedom of the temperature there, each given once, by the
    rank that owns it.
    """

    def __init__(
        self,
        part: CouplingPart,
        V: fem.FunctionSpace,
        facets: np.ndarray,
        ds: Any,
        conductivity: float,
    ) -> None:
        """Connect nothing yet: ``start`` does, once there is a first state to give."""
        import precice

        self.part = part
        self.V = V
        self.comm: MPI.Comm = V.mesh.comm
        self.ds = ds
        self.conductivity = conductivity
        self.dofs = fem.locate_dofs_topological(V, V.mesh.topology.dim - 1, facets)
        """The degrees of freedom on the interface, those of other ranks included."""
        owned = V.dofmap.index_map.size_local
        self.mine = self.dofs[self.dofs < owned]
        self.received = fem.Function(V)
        """What the other solver gives, at the interface."""
        assert part.configuration is not None
        self.precice = precice.Participant(
            part.participant, str(part.configuration), self.comm.rank, self.comm.size
        )
        width = self.precice.get_mesh_dimensions(part.mesh)
        points = V.tabulate_dof_coordinates()[self.mine, :width]
        self.ids = self.precice.set_mesh_vertices(part.mesh, points)
        self.mass: PETSc.KSP | None = None

    # --- the exchange -------------------------------------------------------------------

    def start(self, u: fem.Function) -> None:
        """Give the initial state where preCICE asks for it, and meet the other solver."""
        if self.precice.requires_initial_data():
            self._write(u, None, np.empty(0, dtype=np.int32))
        self.precice.initialize()

    def read(self) -> None:
        """Get the other solver's latest values, those at the end of the time step."""
        # preCICE insists on being asked. The old values change only once a step is done, so
        # there is nothing to keep.
        self.precice.requires_writing_checkpoint()
        dt = self.precice.get_max_time_step_size()
        for name in self.part.takes.values():
            values = self.precice.read_data(self.part.mesh, name, self.ids, dt)
            self.received.x.array[self.mine] = values
            self.received.x.scatter_forward()

    def give(self, u: fem.Function, residual: Any, others: np.ndarray) -> bool:
        """Give the values of ``u`` to the other solver; return whether to repeat the step.

        ``residual`` is the linear forms that add up to the system's residual at ``u``, and
        ``others`` the degrees of freedom that conditions of the case fix on other boundaries.
        """
        self._write(u, residual, others)
        self.precice.advance(self.precice.get_max_time_step_size())
        return bool(self.precice.requires_reading_checkpoint())

    def finish(self) -> None:
        """Say goodbye to the other solver."""
        self.precice.finalize()

    def _write(self, u: fem.Function, residual: Any, others: np.ndarray) -> None:
        for field, name in self.part.gives.items():
            found = u if field == "temperature" else self.outflow(u, residual, others)
            values = found.x.array[self.mine]
            self.precice.write_data(self.part.mesh, name, self.ids, values)

    # --- the heat flux ------------------------------------------------------------------

    def outflow(self, u: fem.Function, residual: Any, others: np.ndarray) -> fem.Function:
        """Return the heat leaving through the interface per unit area.

        Where a temperature is fixed on the interface, the residual of the system there is the
        heat the condition supplies, tested with each basis function. The flux with the same
        integrals is found by solving with the mass matrix of the interface. It carries exactly
        the heat the block's balance holds, and is more accurate than the temperature's
        gradient, which stands in for it where there is no such residual: for the initial
        state, for an interface with no fixed temperature, and at a point that a condition on
        another boundary fixes too, whose residual holds that boundary's heat as well.
        """
        v = ufl.TestFunction(self.V)
        normal = ufl.FacetNormal(self.V.mesh)
        gradient = -self.conductivity * ufl.inner(ufl.grad(u), normal) * v * self.ds
        index_map = self.V.dofmap.index_map
        b = la.vector(index_map, 1, dtype=PETSc.ScalarType)
        fem.assemble_vector(b.array, fem.form(gradient))
        b.scatter_reverse(la.InsertMode.add)
        if residual is not None:
            r = la.vector(index_map, 1, dtype=PETSc.ScalarType)
            for form in residual:
                fem.assemble_vector(r.array, fem.form(form))
            r.scatter_reverse(la.InsertMode.add)
            where = np.setdiff1d(self.mine, others)
            b.array[where] = -r.array[where]
        elsewhere = np.ones(len(b.array), dtype=bool)
        elsewhere[self.dofs] = False
        b.array[elsewhere] = 0.0
        flux = fem.Function(self.V)
        if self.mass is None:
            self.mass = self._mass(np.flatnonzero(elsewhere).astype(np.int32))
        self.mass.solve(b.petsc_vec, flux.x.petsc_vec)
        if self.mass.getConvergedReason() <= 0:
            raise RuntimeError("the heat flux on the interface could not be solved for")
        flux.x.scatter_forward()
        return flux

    def _mass(self, elsewhere: np.ndarray) -> PETSc.KSP:
        """Return a solver with the interface's mass matrix, and the identity elsewhere."""
        p, q = ufl.TrialFunction(self.V), ufl.TestFunction(self.V)
        nothing = fem.Constant(self.V.mesh, PETSc.ScalarType(0))  # its entries are the diagonal
        form = fem.form(p * q * self.ds + nothing * p * q * ufl.dx(domain=self.V.mesh))
        fixed = fem.dirichletbc(PETSc.ScalarType(0), elsewhere, self.V)
        matrix = assemble_matrix(form, bcs=[fixed])
        matrix.assemble()
        solver = PETSc.KSP().create(self.comm)
        solver.setOperators(matrix)
        solver.setType("cg")
        solver.getPC().setType("jacobi")
        solver.setTolerances(rtol=1e-14, atol=0.0, max_it=1000)
        return solver
