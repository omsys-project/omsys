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

from omsys.pipeline.interfaces import CouplingField, CouplingPart


class Participant:
    """Exchanges fields on the interface with the other solver: of heat, or of motion (ADR 0125).

    The points are those the temperature or the displacement is known at there, each given once,
    by the rank that owns it.
    """

    def __init__(
        self,
        part: CouplingPart,
        V: fem.FunctionSpace,
        facets: np.ndarray,
        ds: Any,
        conductivity: float = 0.0,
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
        """What the other solver gives, at the interface; of a force, the traction that has the
        same effect."""
        self.width = V.dofmap.index_map_bs
        assert part.configuration is not None
        self.precice = precice.Participant(
            part.participant, str(part.configuration), self.comm.rank, self.comm.size
        )
        self.ids: dict[str, Any] = {}
        for field in (*part.takes, *part.gives):
            mesh = self.mesh_of(field)
            if mesh not in self.ids:
                axes = self.precice.get_mesh_dimensions(mesh)
                points = V.tabulate_dof_coordinates()[self.mine, :axes]
                self.ids[mesh] = self.precice.set_mesh_vertices(mesh, points)
        self.mass: PETSc.KSP | None = None

    def mesh_of(self, field: CouplingField) -> str:
        """Return what preCICE calls the points a field is exchanged at."""
        return self.part.meshes.get(field, self.part.mesh)

    def unrolled(self, blocks: np.ndarray) -> np.ndarray:
        """Return the places in an array of values of points' components."""
        return (blocks[:, None] * self.width + np.arange(self.width)).ravel()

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
        for field, name in self.part.takes.items():
            mesh = self.mesh_of(field)
            values = np.ravel(self.precice.read_data(mesh, name, self.ids[mesh], dt))
            if field == "force":
                self.spread(values)
                continue
            self.received.x.array[self.unrolled(self.mine)] = values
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
            found = self.outflow(u, residual, others) if field == "heat_flux" else u
            values = found.x.array[self.unrolled(self.mine)]
            mesh = self.mesh_of(field)
            if self.width > 1:
                values = values.reshape(-1, self.width)
            self.precice.write_data(mesh, name, self.ids[mesh], values)

    # --- the force ----------------------------------------------------------------------

    def spread(self, forces: np.ndarray) -> None:
        """Find the traction whose integral with each basis function is the force at its point.

        The body then feels exactly the forces given, and the case's balance can hold them as
        it does any other load.
        """
        index_map = self.V.dofmap.index_map
        b = la.vector(index_map, self.width, dtype=PETSc.ScalarType)
        b.array[:] = 0.0
        b.array[self.unrolled(self.mine)] = forces
        self.solve_mass(b, self.received, "the force")

    def solve_mass(self, b: Any, into: fem.Function, what: str) -> None:
        """Find the values on the interface whose integrals with the basis functions are ``b``."""
        if self.mass is None:
            count = len(b.array) // self.width
            elsewhere = np.setdiff1d(np.arange(count, dtype=np.int32), self.dofs)
            self.mass = self._mass(elsewhere)
        self.mass.solve(b.petsc_vec, into.x.petsc_vec)
        if self.mass.getConvergedReason() <= 0:
            raise RuntimeError(f"{what} on the interface could not be solved for")
        into.x.scatter_forward()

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
        self.solve_mass(b, flux, "the heat flux")
        return flux

    def _mass(self, elsewhere: np.ndarray) -> PETSc.KSP:
        """Return a solver with the interface's mass matrix, and the identity elsewhere."""
        p, q = ufl.TrialFunction(self.V), ufl.TestFunction(self.V)
        nothing = fem.Constant(self.V.mesh, PETSc.ScalarType(0))  # its entries are the diagonal
        both = ufl.inner(p, q)
        form = fem.form(both * self.ds + nothing * both * ufl.dx(domain=self.V.mesh))
        fixed = fem.dirichletbc(fem.Function(self.V), elsewhere)
        matrix = assemble_matrix(form, bcs=[fixed])
        matrix.assemble()
        solver = PETSc.KSP().create(self.comm)
        solver.setOperators(matrix)
        solver.setType("cg")
        solver.getPC().setType("jacobi")
        solver.setTolerances(rtol=1e-14, atol=0.0, max_it=1000)
        return solver
