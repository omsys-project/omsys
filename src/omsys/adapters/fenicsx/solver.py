"""The FEniCSx solver: reads ``problem.json``, solves, writes results (ADR 0057).

Run as ``python -m omsys.adapters.fenicsx.solver DIRECTORY``, alone or under
``mpiexec``. It writes into DIRECTORY:

- ``temperature.vtkhdf``: the temperature at the mesh nodes, one step per output time;
- ``results.json``: the result files and their fields, read by ``collect``;
- ``diagnostics.json``: convergence, timings, messages and coded issues.

Only rank 0 writes the JSON files. An exception on any rank aborts every rank, so a
failed run never waits for its wall time.
"""

from __future__ import annotations

import functools
import json
import math
import sys
import time
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import ufl
from dolfinx import fem, io
from dolfinx.fem.petsc import LinearProblem
from dolfinx.io import vtkhdf
from mpi4py import MPI

from omsys.adapters.fenicsx.problem import FenicsxProblem, LinearSolverSettings, Value
from omsys.model.errors import Issue
from omsys.model.expressions import (
    CallNode,
    ConstantNode,
    ExpressionNode,
    NegateNode,
    NumberNode,
    VariableNode,
)
from omsys.pipeline.interfaces import ConvergenceRecord, Diagnostics, EngineMessage

RESULT_FILE = "temperature.vtkhdf"
FIELD = "temperature"
CASE_ISSUE_EXIT = 3
"""Exit status when the case cannot be solved for a reason reported as a coded issue."""

_UFL_FUNCTIONS: dict[str, Callable[[Any], Any]] = {
    "sin": ufl.sin,
    "cos": ufl.cos,
    "tan": ufl.tan,
    "asin": ufl.asin,
    "acos": ufl.acos,
    "atan": ufl.atan,
    "sinh": ufl.sinh,
    "cosh": ufl.cosh,
    "tanh": ufl.tanh,
    "exp": ufl.exp,
    "log": ufl.ln,
    "sqrt": ufl.sqrt,
    "abs": abs,
}


class CaseIssue(Exception):
    """The case cannot be solved; reported with a registered code, on every rank."""

    def __init__(self, issue: Issue) -> None:
        """Carry ``issue``."""
        super().__init__(issue.message)
        self.issue = issue


def to_ufl(node: ExpressionNode, coordinates: Any, t: Any) -> Any:
    """Translate an expression tree into UFL; nothing is evaluated as code."""
    if isinstance(node, NumberNode):
        return node.value
    if isinstance(node, ConstantNode):
        return math.pi
    if isinstance(node, VariableNode):
        if node.name == "t":
            return t
        axis = "xyz".index(node.name)
        return coordinates[axis] if axis < len(coordinates) else 0.0
    if isinstance(node, NegateNode):
        return -to_ufl(node.operand, coordinates, t)
    if isinstance(node, CallNode):
        return _UFL_FUNCTIONS[node.function](to_ufl(node.argument, coordinates, t))
    left, right = to_ufl(node.left, coordinates, t), to_ufl(node.right, coordinates, t)
    if node.op == "+":
        return left + right
    if node.op == "-":
        return left - right
    if node.op == "*":
        return left * right
    if node.op == "/":
        return left / right
    return left**right


class Solver:
    """Heat conduction with Lagrange elements, steady or with fixed time steps."""

    def __init__(self, directory: Path, comm: MPI.Comm) -> None:
        """Read the native case in ``directory`` and its mesh, on every rank of ``comm``."""
        self.directory = directory
        self.comm = comm
        self.problem = FenicsxProblem.from_json((directory / "problem.json").read_bytes())
        self.timings: dict[str, float] = {}
        self.convergence: list[ConvergenceRecord] = []
        self.messages: list[EngineMessage] = [
            EngineMessage(severity="info", text=f"ran on {comm.size} MPI ranks")
        ]

        start = time.perf_counter()
        data = io.gmsh.read_from_msh(
            str(directory / self.problem.mesh), comm, 0, gdim=self.problem.dimension
        )
        self.timings["read_mesh"] = time.perf_counter() - start
        self.mesh = data.mesh
        assert data.cell_tags is not None and data.facet_tags is not None
        self.cell_tags = data.cell_tags
        self.facet_tags = data.facet_tags
        degree = self.problem.degree or self.mesh.geometry.cmap.degree
        self.V = fem.functionspace(self.mesh, ("Lagrange", degree))
        self.x = ufl.SpatialCoordinate(self.mesh)
        self.dx = ufl.Measure("dx", domain=self.mesh, subdomain_data=self.cell_tags)(
            self.problem.domain_tag
        )
        self.ds = ufl.Measure("ds", domain=self.mesh, subdomain_data=self.facet_tags)

    # --- values ------------------------------------------------------------------------

    def value(self, value: Value | None, t: Any) -> Any:
        """Return a value in SI as UFL: a constant, or an expression with its conversion."""
        if value is None:
            return 0.0
        if isinstance(value, float):
            return value
        result = to_ufl(value.tree, self.x, t)
        if value.scale != 1.0:
            result = value.scale * result
        if value.offset != 0.0:
            result = result + value.offset
        return result

    def interpolate(
        self,
        value: Value | None,
        t: Any,
        pointer: str,
        into: fem.Function,
        where: np.ndarray | None = None,
    ) -> None:
        """Interpolate a temperature into ``into``; reject one below absolute zero.

        Only the degrees of freedom in ``where`` are checked (all when None): a
        boundary value is checked on its boundary, not where it is merely extended.
        """
        expression = self.value(value, t)
        if isinstance(expression, float):
            into.x.array[:] = expression
        else:
            into.interpolate(
                fem.Expression(expression, self.V.element.interpolation_points, comm=self.mesh.comm)
            )
        checked = into.x.array if where is None else into.x.array[where]
        local = checked.min() if checked.size else math.inf
        lowest = self.comm.allreduce(float(local), op=MPI.MIN)
        if lowest < 0:
            raise CaseIssue(
                Issue(
                    "units.below_absolute_zero",
                    pointer,
                    f"the temperature is {lowest:g} K at a mesh node, below absolute zero",
                    found=f"{lowest:g} K",
                )
            )

    # --- forms ---------------------------------------------------------------------------

    def residual(self, u: Any, v: Any, t: Any) -> Any:
        """Return the steady residual form R(u; v) at time ``t``.

        R = ∫ k ∇u·∇v - Q v dx - Σ q v ds - Σ h (T∞ - u) v ds; heat flux q is into
        the domain.
        """
        p = self.problem
        form = p.conductivity * ufl.inner(ufl.grad(u), ufl.grad(v)) * self.dx
        if p.source is not None:
            form -= self.value(p.source, t) * v * self.dx
        for condition in p.conditions:
            ds = self.ds(condition.tag)
            if condition.type == "heat_flux":
                form -= self.value(condition.value, t) * v * ds
            elif condition.type == "convection":
                assert condition.coefficient is not None
                ambient = self.value(condition.ambient, t)
                form -= condition.coefficient * (ambient - u) * v * ds
        return form

    def dirichlet(self, t: fem.Constant) -> list[tuple[fem.DirichletBC, Callable[[], None]]]:
        """Return each temperature condition with a function that updates it to ``t``."""
        tdim = self.mesh.topology.dim
        conditions: list[tuple[fem.DirichletBC, Callable[[], None]]] = []
        for i, condition in enumerate(self.problem.conditions):
            if condition.type != "temperature":
                continue
            facets = self.facet_tags.find(condition.tag)
            dofs = fem.locate_dofs_topological(self.V, tdim - 1, facets)
            target = fem.Function(self.V)
            pointer = self.problem.pointers.get(f"condition {i}", "") + "/value"

            update = functools.partial(self.interpolate, condition.value, t, pointer, target, dofs)
            update()
            conditions.append((fem.dirichletbc(target, dofs), update))
        return conditions

    def ambient_checks(self, t: fem.Constant) -> list[Callable[[], None]]:
        """Return checks that each convection ambient given by an expression stays above 0 K.

        The ambient enters the weak form directly; these checks interpolate it on its
        boundary only to look at its values.
        """
        tdim = self.mesh.topology.dim
        checks: list[Callable[[], None]] = []
        for i, condition in enumerate(self.problem.conditions):
            if condition.type != "convection" or isinstance(condition.ambient, float):
                continue
            facets = self.facet_tags.find(condition.tag)
            dofs = fem.locate_dofs_topological(self.V, tdim - 1, facets)
            pointer = self.problem.pointers.get(f"condition {i}", "") + "/ambient"
            check = functools.partial(
                self.interpolate, condition.ambient, t, pointer, fem.Function(self.V), dofs
            )
            check()
            checks.append(check)
        return checks

    # --- solve ---------------------------------------------------------------------------

    def linear_problem(
        self, form: Any, u: fem.Function, bcs: list[fem.DirichletBC]
    ) -> LinearProblem:
        """Make a linear problem with the chosen solver and its PETSc options."""
        a, L = ufl.system(form)
        return LinearProblem(
            a,
            L,
            bcs=bcs,
            u=u,
            petsc_options_prefix=f"omsys_{id(form)}_",
            petsc_options=petsc_options(self.problem.linear, self.comm.size)
            | dict(self.problem.petsc_options),
        )

    def check(self, problem: LinearProblem, t: float | None) -> None:
        """Record the linear solver's outcome; stop when it did not converge."""
        ksp = problem.solver
        reason = ksp.getConvergedReason()
        self.convergence.append(
            ConvergenceRecord(
                iteration=ksp.getIterationNumber(), residual=ksp.getResidualNorm(), time=t
            )
        )
        if reason <= 0:
            raise CaseIssue(
                Issue(
                    "backend.solver_failed",
                    "/solver/linear",
                    f"the linear solver stopped without converging (PETSc reason {reason})"
                    + (f" at t = {t:g} s" if t is not None else ""),
                    found=str(reason),
                )
            )

    def solve(self) -> None:
        """Solve, writing the result file and its time steps."""
        p = self.problem
        u, v = ufl.TrialFunction(self.V), ufl.TestFunction(self.V)
        output = self.directory / RESULT_FILE
        uh = fem.Function(self.V)
        start = time.perf_counter()
        if self.comm.rank == 0:
            output.unlink(missing_ok=True)
        self.comm.barrier()
        vtkhdf.write_mesh(str(output), self.mesh)

        if p.time is None:
            t = fem.Constant(self.mesh, 0.0)
            bcs = self.dirichlet(t)
            self.ambient_checks(t)
            problem = self.linear_problem(self.residual(u, v, t), uh, [bc for bc, _ in bcs])
            problem.solve()
            self.check(problem, None)
            self.write(output, uh, 0.0)
            self.timings["solve"] = time.perf_counter() - start
            return

        steps = round((p.time.end - p.time.start) / p.time.step)
        dt = (p.time.end - p.time.start) / steps
        assert p.density is not None and p.specific_heat is not None
        capacity = p.density * p.specific_heat
        t_new = fem.Constant(self.mesh, p.time.start)
        t_old = fem.Constant(self.mesh, p.time.start)
        u_old = fem.Function(self.V)
        u_older = fem.Function(self.V)
        self.interpolate(
            p.initial_temperature,
            t_old,
            p.pointers.get("initial_temperature", ""),
            u_old,
        )
        self.write(output, u_old, p.time.start)
        bcs = self.dirichlet(t_new)
        bc_list = [bc for bc, _ in bcs]
        updates = [update for _, update in bcs] + self.ambient_checks(t_new)

        euler = capacity * (u - u_old) / dt * v * self.dx + self.residual(u, v, t_new)
        if p.time.scheme == "crank_nicolson":
            form = (
                capacity * (u - u_old) / dt * v * self.dx
                + 0.5 * self.residual(u, v, t_new)
                + 0.5 * self.residual(u_old, v, t_old)
            )
        elif p.time.scheme == "bdf2":
            form = capacity * (3 * u - 4 * u_old + u_older) / (
                2 * dt
            ) * v * self.dx + self.residual(u, v, t_new)
        else:
            form = euler
        first = self.linear_problem(euler, uh, bc_list) if p.time.scheme == "bdf2" else None
        problem = self.linear_problem(form, uh, bc_list)

        for n in range(1, steps + 1):
            t_old.value = p.time.start + (n - 1) * dt
            t_new.value = p.time.start + n * dt
            for update in updates:
                update()
            step_problem = first if (first is not None and n == 1) else problem
            step_problem.solve()
            self.check(step_problem, float(t_new.value))
            u_older.x.array[:] = u_old.x.array
            u_old.x.array[:] = uh.x.array
            self.write(output, uh, float(t_new.value))
        self.timings["solve"] = time.perf_counter() - start
        self.messages.append(
            EngineMessage(severity="info", text=f"{steps} steps of {dt:g} s with {p.time.scheme}")
        )

    def write(self, output: Path, u: fem.Function, t: float) -> None:
        """Append the temperature at the mesh nodes, at time ``t``."""
        nodes = np.zeros(self.mesh.geometry.x.shape[0])
        nodes[self.mesh.geometry.dofmap.ravel()] = u.x.array[self.V.dofmap.list.ravel()]
        local = self.mesh.geometry.index_map().size_local
        vtkhdf.write_point_data(str(output), self.mesh, nodes[:local], t)


def petsc_options(linear: LinearSolverSettings, ranks: int) -> dict[str, Any]:
    """Return the PETSc options for the linear solver settings (ADR 0057)."""
    if linear.method == "direct":
        return {
            "ksp_type": "preonly",
            "pc_type": "lu",
            "pc_factor_mat_solver_type": "mumps",
        }
    options: dict[str, Any] = {
        "ksp_type": "cg",
        "ksp_rtol": linear.relative_tolerance,
        "ksp_max_it": linear.max_iterations,
    }
    preconditioner = linear.preconditioner or "amg"
    if preconditioner == "amg":
        options |= {"pc_type": "hypre", "pc_hypre_type": "boomeramg"}
    elif preconditioner == "ilu":
        options |= (
            {"pc_type": "ilu"} if ranks == 1 else {"pc_type": "bjacobi", "sub_pc_type": "ilu"}
        )
    else:
        options["pc_type"] = preconditioner
    return options


def rename_field(output: Path) -> None:
    """Name the written field ``temperature`` (dolfinx names point data ``u``)."""
    import h5py

    with h5py.File(output, "r+") as file:
        root = file["VTKHDF"]
        root["PointData"].move("u", FIELD)
        root["Steps"]["PointDataOffsets"].move("u", FIELD)


def main(argv: list[str]) -> int:
    """Run the solver on the native case in ``argv[0]``; return the exit status."""
    directory = Path(argv[0])
    comm = MPI.COMM_WORLD
    issues: list[Issue] = []
    solver: Solver | None = None
    status = 0
    try:
        solver = Solver(directory, comm)
        solver.solve()
    except CaseIssue as err:
        issues.append(err.issue)
        status = CASE_ISSUE_EXIT
    except Exception:
        traceback.print_exc()
        sys.stdout.flush()
        sys.stderr.flush()
        if comm.size > 1:
            comm.Abort(1)
        return 1
    comm.barrier()
    if comm.rank == 0:
        if status == 0:
            rename_field(directory / RESULT_FILE)
            (directory / "results.json").write_text(
                json.dumps(
                    {
                        "files": [
                            {
                                "path": RESULT_FILE,
                                "format": "vtkhdf",
                                "fields": [{"name": FIELD, "location": "point"}],
                            }
                        ]
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
        diagnostics = Diagnostics(
            converged=status == 0,
            convergence=solver.convergence if solver else [],
            timings=solver.timings if solver else {},
            messages=(solver.messages if solver else [])
            + [EngineMessage(severity="error", text=i.message) for i in issues],
            issues=issues,
        )
        (directory / "diagnostics.json").write_text(diagnostics.to_json(), encoding="utf-8")
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
