"""The FEniCSx solver: reads ``problem.json``, solves, writes results (ADR 0057).

Run as ``python -m omsys.adapters.fenicsx.solver DIRECTORY``, alone or under
``mpiexec``. It writes into DIRECTORY:

- for heat conduction, ``temperature.vtkhdf``: the temperature at the mesh nodes, one
  step per output time;
- for linear elasticity, ``displacement.vtkhdf``, ``stress.vtkhdf`` and
  ``von_mises_stress.vtkhdf``: each field at the mesh nodes, vectors with three
  components and the stress as a 3-by-3 tensor (ADR 0069); in time ``velocity.vtkhdf``
  too, and each with one step per time step (ADR 0119);
- for a weak form, ``solution.vtkhdf`` (ADR 0129);
- ``results.json``: the result files and their fields, read by ``collect``;
- ``diagnostics.json``: convergence, timings, messages and coded issues.

Only rank 0 writes the JSON files. An exception on any rank aborts every rank, so a
failed run never waits for its wall time.
"""

from __future__ import annotations

import dataclasses
import functools
import math
import sys
import time
import traceback
from collections.abc import Callable, Iterator, Mapping, Sequence
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING, Any

import basix
import numpy as np
import ufl
from dolfinx import fem, io, la
from dolfinx.fem.petsc import LinearProblem
from dolfinx.io import vtkhdf
from mpi4py import MPI

from omsys.adapters.fenicsx.checkpoints import Checkpoints
from omsys.adapters.fenicsx.problem import FenicsxProblem, petsc_options_for
from omsys.adapters.fenicsx.symmetry import Direction, HeldProblem, Plane, directions
from omsys.adapters.fenicsx.weak import solve_weak
from omsys.adapters.native.nodal import read_nodal
from omsys.adapters.native.outputs import (
    CASE_ISSUE_EXIT,
    CaseIssue,
    write_diagnostics,
    write_results,
)
from omsys.adapters.native.problem import (
    ELASTICITY_FIELDS,
    HEAT_FIELDS,
    MOTION_FIELDS,
    PLASTIC_FIELDS,
    WEAK_FIELDS,
    AdaptiveSettings,
    Axis,
    Domain,
    ElasticConstants,
    NewtonSettings,
    Property,
    Table,
    TimeSettings,
    Value,
    boundary_not_in_mesh,
    elastic_constants,
    not_finite,
    outside_table,
    property_issue,
    start_conflict,
    step_too_short,
)
from omsys.adapters.native.translate import unheld_axes
from omsys.model.errors import Issue
from omsys.model.expressions import (
    BinaryNode,
    CallNode,
    ConstantNode,
    ExpressionNode,
    NegateNode,
    NumberNode,
    VariableNode,
    evaluate,
    variables_of,
)
from omsys.pipeline.interfaces import ConvergenceRecord, EngineMessage, Reaction, StepRecord

if TYPE_CHECKING:
    from omsys.adapters.fenicsx.participant import Participant

RECURSION_LIMIT = 10_000
"""UFL visits an expression by recursion, several calls for each level. Python's own limit
of 1000 is too low for the tallest expression omsys accepts."""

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


def to_ufl(node: ExpressionNode, coordinates: Any, t: Any, T: Any = None) -> Any:
    """Translate an expression tree into UFL; nothing is evaluated as code.

    Operations on numbers alone are computed here, in real arithmetic: UFL would take
    ``sqrt(-1)`` as a complex number. ``T`` is the temperature a material property depends
    on. Raises ValueError or ArithmeticError where one has
    no real value.
    """
    if isinstance(node, NumberNode):
        return node.value
    if isinstance(node, ConstantNode):
        return math.pi
    if isinstance(node, VariableNode):
        if node.name == "t":
            return t
        if node.name == "T":
            return T
        axis = "xyz".index(node.name)
        return coordinates[axis] if axis < len(coordinates) else 0.0
    if isinstance(node, NegateNode):
        return -to_ufl(node.operand, coordinates, t, T)
    if isinstance(node, CallNode):
        argument = to_ufl(node.argument, coordinates, t, T)
        if isinstance(argument, float):
            return evaluate(CallNode(function=node.function, argument=NumberNode(value=argument)))
        return _UFL_FUNCTIONS[node.function](argument)
    left, right = (to_ufl(n, coordinates, t, T) for n in (node.left, node.right))
    if isinstance(left, float) and isinstance(right, float):
        numbers = NumberNode(value=left), NumberNode(value=right)
        return evaluate(BinaryNode(op=node.op, left=numbers[0], right=numbers[1]))
    if node.op == "+":
        return left + right
    if node.op == "-":
        return left - right
    if node.op == "*":
        return left * right
    if node.op == "/":
        return left / right
    return left**right


SAME_START = 1e-6
"""How far the initial displacement may be from a condition, over the largest displacement."""

ALIGNED = 1e-12
"""A component of a unit normal below this is rounding: the plane is along that axis."""

STRESS_SHAPE = (3, 3)
"""The stress is projected as a 3-by-3 tensor, in 2D too (ADR 0066)."""


class Solver:
    """Heat conduction, steady or with fixed time steps, or linear elasticity, at rest or in time.

    Lagrange elements of the mesh's geometric order; vector ones for the displacement.
    """

    def __init__(self, directory: Path, comm: MPI.Comm) -> None:
        """Read the native case in ``directory`` and its mesh, on every rank of ``comm``."""
        self.directory = directory
        self.comm = comm
        self.problem = FenicsxProblem.from_json((directory / "problem.json").read_bytes())
        self.timings: dict[str, float] = {}
        self.convergence: list[ConvergenceRecord] = []
        self.dofs: dict[str, int] = {}
        self.reactions: dict[tuple[str, str], Reaction] = {}
        self.fixed: dict[int, tuple[fem.DirichletBC, str, int | None]] = {}
        """Each Dirichlet condition's case pointer and fixed axis, by ``id``."""
        self.steps: list[StepRecord] = []
        """The steps of a run that adapts them."""
        self.last_steps: list[str] = []
        """The fields whose last steps are written apart from the results."""
        self.systems: dict[int, tuple[Any, Any, list[fem.DirichletBC]]] = {}
        """Each linear problem's forms and conditions, by ``id``."""
        ranks = "1 MPI rank" if comm.size == 1 else f"{comm.size} MPI ranks"
        self.messages: list[EngineMessage] = [
            EngineMessage(severity="info", text=f"ran on {ranks}")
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
        self.link: Participant | None = None
        """The other solver, in a coupled run (ADR 0092)."""
        for condition in self.problem.boundary_conditions:
            facets = self.facet_tags.find(condition.tag).size
            if comm.allreduce(int(facets), op=MPI.SUM) == 0:
                raise CaseIssue(boundary_not_in_mesh(condition))
        # The degree of the mesh's geometry, so the nodes of the result file are the
        # degrees of freedom (see ``write``).
        self.degree = self.mesh.geometry.cmap.degree
        shape = (self.problem.dimension,) if self.problem.elasticity is not None else ()
        self.V = fem.functionspace(self.mesh, ("Lagrange", self.degree, shape))
        self.x = ufl.SpatialCoordinate(self.mesh)
        self.zero = fem.Constant(self.mesh, np.float64(0.0))
        dx = ufl.Measure("dx", domain=self.mesh, subdomain_data=self.cell_tags)
        self.over = dx
        """Over the domains with the tags it is called with."""
        self.dx = dx(tuple(domain.tag for domain in self.problem.domains))
        """Over every domain of the physics."""
        self.parts = [(domain, dx(domain.tag)) for domain in self.problem.domains]
        """Each domain, with the measure of it alone (ADR 0111)."""
        self.materials: list[tuple[ElasticConstants, Any]] = []
        """The elastic constants on each domain, with the measure of it."""
        self.ds = ufl.Measure("ds", domain=self.mesh, subdomain_data=self.facet_tags)

    # --- values ------------------------------------------------------------------------

    def value(self, value: Value | None, t: Any, pointer: str, T: Any = None) -> Any:
        """Return a value in SI as UFL: a constant, or an expression with its conversion.

        ``pointer`` names the value in the case, to refuse one that is not finite whatever
        the point, such as ``1/0``.
        """
        if value is None:
            return 0.0
        if isinstance(value, float):
            return value
        try:
            result = to_ufl(value.tree, self.x, t, T)
            if value.scale != 1.0:
                result = value.scale * result
            if value.offset != 0.0:
                result = result + value.offset
            if not isinstance(result, float) and not ufl.domain.extract_domains(result):
                # Nothing of the mesh is left in it, such as in "300 + 0*x". dolfinx
                # interpolates only what belongs to a mesh, and this is a number.
                result = evaluate(value.tree) * value.scale + value.offset
        except (ArithmeticError, ValueError):  # UFL raises ValueError for 1/(0*x)
            raise CaseIssue(not_finite(pointer, "the expression")) from None
        if isinstance(result, float) and not math.isfinite(result):
            raise CaseIssue(not_finite(pointer, "the expression"))
        return result

    def property(self, domain: Domain, name: str, T: Any = None) -> Any:
        """Return a property of a domain's material in SI as UFL, at the temperature ``T``."""
        given = domain.properties[name]  # validation requires it
        if not isinstance(given, Table):
            return self.value(given, self.zero, f"{domain.material}/{name}", T)
        # A sum of the lines, each times 1 on its own range and 0 elsewhere: UFL cannot
        # split a form with a trial function inside a conditional, as the Jacobian would have.
        rows = list(zip(given.temperatures, given.values, strict=True))
        found: Any = ufl.conditional(ufl.lt(T, rows[0][0]), rows[0][1], 0.0)
        for (low, before), (high, after) in pairwise(rows):
            inside = ufl.And(ufl.ge(T, low), ufl.lt(T, high))
            line = before + (after - before) / (high - low) * (T - low)
            found += ufl.conditional(inside, 1.0, 0.0) * line
        return found + ufl.conditional(ufl.ge(T, rows[-1][0]), rows[-1][1], 0.0)

    def storage(self, at: Any, change: Any, v: Any) -> Any:
        """Return the heat stored per second, with the specific heat at the temperature ``at``."""
        return sum(
            self.property(domain, "density")
            * self.property(domain, "specific_heat", at)
            * change
            * v
            * dx
            for domain, dx in self.parts
        )

    def check_properties(self, names: Sequence[str], T: fem.Function | None = None) -> None:
        """Stop where a property that varies has a value on the mesh the catalog refuses.

        Each is taken on its own domain. With the solution ``T``, those that depend on it are
        checked, and that every table covers it; without it, the others.
        """
        physics = "heat_transfer" if self.problem.elasticity is None else self.solid()
        space = self.V if self.problem.elasticity is None else self.V.sub(0).collapse()[0]
        for domain, name in [(d, n) for d in self.problem.domains for n in names]:
            given, pointer = domain.properties[name], f"{domain.material}/{name}"
            if isinstance(given, float) or depends_on_temperature(given) != (T is not None):
                continue
            cells = self.cell_tags.find(domain.tag)
            dofs = np.unique(space.dofmap.list[cells])
            if isinstance(given, Table):
                assert T is not None
                lowest, highest = self.extremes(T.x.array[dofs])
                first, last = given.temperatures[0], given.temperatures[-1]
                # a solution held at the last row's temperature is off it by round-off
                slack = 1e-9 * last
                if lowest < first - slack or highest > last + slack:
                    raise CaseIssue(outside_table(given, name, lowest, highest, pointer))
                continue
            expression = self.property(domain, name, T)
            if isinstance(expression, float):
                lowest = highest = expression
            else:
                values = fem.Function(space)
                points = space.element.interpolation_points
                found = fem.Expression(expression, points, comm=self.mesh.comm)
                values.interpolate(found, cells0=cells)
                self.require_finite(values.x.array[dofs], pointer, f"the {name} at a mesh node")
                lowest, highest = self.extremes(values.x.array[dofs])
            issue = property_issue(physics, name, lowest, highest, pointer)
            if issue is not None:
                raise CaseIssue(issue)

    def extremes(self, values: np.ndarray) -> tuple[float, float]:
        """Return the lowest and the highest of the values on every rank."""
        low = float(values.min()) if values.size else math.inf
        high = float(values.max()) if values.size else -math.inf
        return (
            float(self.comm.allreduce(low, op=MPI.MIN)),
            float(self.comm.allreduce(high, op=MPI.MAX)),
        )

    def interpolate(
        self,
        value: Value | None,
        t: Any,
        pointer: str,
        into: fem.Function,
        where: np.ndarray | None = None,
        cells: np.ndarray | None = None,
    ) -> None:
        """Interpolate a temperature into ``into``; reject a non-finite one or one below 0 K.

        Only the degrees of freedom in ``where`` are checked (all when None): a
        boundary value is checked on its boundary, not where it is merely extended.
        Only on ``cells``, when given, is the expression evaluated at all.
        """
        expression = self.value(value, t, pointer)
        if isinstance(expression, float):
            into.x.array[:] = expression
        else:
            into.interpolate(
                fem.Expression(
                    expression, self.V.element.interpolation_points, comm=self.mesh.comm
                ),
                cells0=cells,
            )
        checked = into.x.array if where is None else into.x.array[where]
        self.require_finite(checked, pointer, "the temperature at a mesh node")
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

    def require_finite(self, values: np.ndarray, pointer: str, what: str) -> None:
        """Stop, on every rank, when ``values`` holds a NaN or infinite number on any."""
        finite = bool(np.all(np.isfinite(values)))
        if not self.comm.allreduce(finite, op=MPI.LAND):
            raise CaseIssue(not_finite(pointer, what))

    # --- forms ---------------------------------------------------------------------------

    def residual(self, u: Any, v: Any, t: Any, at: Any = None) -> Any:
        """Return the steady residual form R(u; v) at time ``t``.

        R = ∫ k ∇u·∇v - Q v dx - Σ q v ds - Σ h (T∞ - u) v ds; heat flux q is into
        the domain. The conductivity is that at the temperature ``at``, ``u`` by default.
        """
        p = self.problem
        at = u if at is None else at
        form = sum(
            self.property(domain, "conductivity", at) * ufl.inner(ufl.grad(u), ufl.grad(v)) * dx
            for domain, dx in self.parts
        )
        for block in p.blocks:
            if block.source is not None:
                source = self.value(block.source, t, f"{block.physics}/source")
                form -= source * v * self.over(tuple(block.tags))
        for condition in p.conditions:
            ds = self.ds(condition.tag)
            if condition.type == "heat_flux":
                form -= self.value(condition.value, t, f"{condition.pointer}/value") * v * ds
            elif condition.type == "convection":
                assert condition.coefficient is not None
                ambient = self.value(condition.ambient, t, f"{condition.pointer}/ambient")
                form -= condition.coefficient * (ambient - u) * v * ds
        if self.link is not None and "heat_flux" in self.link.part.takes:
            form -= self.link.received * v * self.link.ds
        return form

    def dirichlet(self, t: fem.Constant) -> list[tuple[fem.DirichletBC, Callable[[], None]]]:
        """Return each temperature condition with a function that updates it to ``t``."""
        tdim = self.mesh.topology.dim
        conditions: list[tuple[fem.DirichletBC, Callable[[], None]]] = []
        if self.link is not None and "temperature" in self.link.part.takes:
            # First, so that at a point they share a condition of the case comes after it
            # and wins.
            bc = fem.dirichletbc(self.link.received, self.link.dofs)
            self.fixed[id(bc)] = (bc, self.link.part.pointer, None)
            conditions.append((bc, lambda: None))
        for condition in self.problem.conditions:
            if condition.type != "temperature":
                continue
            facets = self.facet_tags.find(condition.tag)
            dofs = fem.locate_dofs_topological(self.V, tdim - 1, facets)
            target = fem.Function(self.V)
            pointer = condition.pointer + "/value"

            update = functools.partial(self.interpolate, condition.value, t, pointer, target, dofs)
            update()
            bc = fem.dirichletbc(target, dofs)
            self.fixed[id(bc)] = (bc, condition.pointer, None)
            conditions.append((bc, update))
        return conditions

    def ambient_checks(self, t: fem.Constant) -> list[Callable[[], None]]:
        """Return checks that each convection ambient given by an expression stays above 0 K.

        The ambient enters the weak form directly; these checks interpolate it on its
        boundary only to look at its values.
        """
        tdim = self.mesh.topology.dim
        checks: list[Callable[[], None]] = []
        for condition in self.problem.conditions:
            if condition.type != "convection" or isinstance(condition.ambient, float):
                continue
            facets = self.facet_tags.find(condition.tag)
            dofs = fem.locate_dofs_topological(self.V, tdim - 1, facets)
            pointer = condition.pointer + "/ambient"
            check = functools.partial(
                self.interpolate, condition.ambient, t, pointer, fem.Function(self.V), dofs
            )
            check()
            checks.append(check)
        return checks

    # --- solve ---------------------------------------------------------------------------

    def linear_problem(
        self,
        form: Any,
        u: fem.Function,
        bcs: list[fem.DirichletBC],
        options: dict[str, Any] | None = None,
        held: bool = False,
    ) -> LinearProblem:
        """Make a linear problem with the chosen solver and its PETSc options.

        ``options`` replaces the case's solver options, for auxiliary solves. ``held`` asks for
        one that can hold any direction at a node (ADR 0118).
        """
        a, L = ufl.system(form)
        if L.empty():  # no source and no flux: dolfinx needs a right-hand side all the same
            space = u.function_space
            zero = fem.Constant(self.mesh, np.zeros(space.value_shape, dtype=np.float64))
            v = ufl.TestFunction(space)
            L = (ufl.inner(zero, v) if space.value_shape else zero * v) * ufl.dx(domain=self.mesh)
        problem = (HeldProblem if held else LinearProblem)(
            a,
            L,
            bcs=bcs,
            u=u,
            petsc_options_prefix=f"omsys_{id(form)}_",
            petsc_options=(
                petsc_options_for(self.problem, self.comm.size) if options is None else options
            ),
        )
        self.systems[id(problem)] = (a, L, list(bcs))
        return problem

    def newton(self, form: Any, u: fem.Function, bcs: list[fem.DirichletBC]) -> Newton:
        """Make Newton's iteration for ``form`` = 0, from the first guess ``u`` holds.

        For another module of the solver: this one runs as ``__main__``, so a class imported from
        it there would be a second one.
        """
        assert self.problem.nonlinear is not None
        return Newton(self, form, u, bcs, self.problem.nonlinear)

    def react(self, problem: LinearProblem | Newton, system: str, t: float | None) -> None:
        """Record what each Dirichlet condition supplies: the residual at its dofs (ADR 0077).

        The residual ``a(u, φ) - L(φ)`` is assembled without the conditions, so at a
        fixed dof it is what the condition supplies; elsewhere it is about 0. Each owned
        dof counts once, for the first condition that fixes it, and ranks add up.
        """
        if isinstance(problem, Newton):
            parts, bcs = [problem.form], problem.bcs
        else:
            a, L, bcs = self.systems[id(problem)]
            parts = [-L, ufl.action(a, problem.u)]
        if self.link is not None and {"heat_flux", "force"} & set(self.link.part.takes):
            given = self.link.received
            parts_of = given if given.ufl_shape else [given]
            supplied = [fem.assemble_scalar(fem.form(g * self.link.ds)) for g in parts_of]
            pointer = self.link.part.pointer
            self.reactions[(system, pointer)] = Reaction(
                condition=pointer,
                system=system,
                time=t,
                values=[float(self.comm.allreduce(s, op=MPI.SUM)) for s in supplied],
            )
        held: list[Direction] | None = None
        if isinstance(problem, HeldProblem):
            held, bcs = problem.held, []
        elif isinstance(problem, Newton) and problem.raised is not None:
            held, bcs = problem.raised.held, []
        elif not bcs:
            return
        u = problem.u
        residual = la.vector(
            u.function_space.dofmap.index_map, u.function_space.dofmap.index_map_bs
        )
        # Apart, as they were solved: in one form both would be integrated with the higher of
        # their two degrees, which on cells with a nonlinear map gives another ``a``.
        for part in parts:
            fem.assemble_vector(residual.array, fem.form(part))
        residual.scatter_reverse(la.InsertMode.add)
        space = u.function_space
        width = space.dofmap.index_map_bs
        owned = space.dofmap.index_map.size_local * width
        taken = np.zeros(owned, dtype=bool)
        totals: dict[str, list[float]] = {}
        for bc in bcs:
            _, pointer, axis = self.fixed[id(bc)]
            dofs, ghosts = bc.dof_indices()
            mine = dofs[:ghosts]
            mine = mine[mine < owned]
            mine = mine[~taken[mine]]
            taken[mine] = True
            values = totals.setdefault(pointer, [0.0] * width)
            values[axis or 0] += float(np.sum(residual.array[mine]))
        if held is not None:
            assert self.problem.elasticity is not None
            totals = {
                c.pointer: [0.0] * width
                for c in self.problem.elasticity.conditions
                if c.type in ("displacement", "symmetry")
            }
        for d in held or []:
            part = float(d.along @ residual.array[d.node * width : (d.node + 1) * width])
            values = totals[d.pointer]
            for k, c in enumerate(d.along.tolist()):
                values[k] += part * c
        for pointer, values in totals.items():
            summed = [float(self.comm.allreduce(v, op=MPI.SUM)) for v in values]
            self.reactions[(system, pointer)] = Reaction(
                condition=pointer, system=system, time=t, values=summed
            )

    def record(self, problem: LinearProblem, system: str, t: float | None) -> int:
        """Record a solve's iterations and true relative residual (ADR 0076).

        PETSc's own residual norm is 0 for a direct solve and the preconditioned norm
        for conjugate gradients, so the residual ``b - A x`` is computed here. Return
        PETSc's converged reason.
        """
        ksp = problem.solver
        a, b = problem.A, problem.b
        r = b.duplicate()
        a.mult(problem.x, r)
        r.aypx(-1.0, b)  # r = b - A x
        rhs, rest = float(b.norm()), float(r.norm())
        residual = rest / rhs if rhs > 0 else rest
        r.destroy()
        self.dofs[system] = int(a.getSize()[0])
        self.convergence.append(
            ConvergenceRecord(
                iteration=max(ksp.getIterationNumber(), 1),
                residual=residual if math.isfinite(residual) else None,
                time=t,
                system=system,
            )
        )
        return int(ksp.getConvergedReason())

    def check(
        self, problem: LinearProblem | Newton, system: str, t: float | None, last: bool = True
    ) -> None:
        """Record the linear solver's outcome; stop when it did not converge to finite values.

        PETSc calls a direct solve converged whatever it gives, NaN included. The
        reactions are recorded for the ``last`` solve of a system.
        """
        at = f" at t = {t:g} s" if t is not None else ""
        if isinstance(problem, Newton):
            self.dofs[system] = problem.unknowns
            self.convergence.append(
                ConvergenceRecord(
                    iteration=problem.iterations,
                    residual=problem.residual if math.isfinite(problem.residual) else None,
                    time=t,
                    system=system,
                    measure="nonlinear",
                )
            )
            reason = 1  # a linear solve that stops short shows in the residual
            if not problem.converged:
                raise CaseIssue(
                    Issue(
                        "backend.solver_failed",
                        "/solver/nonlinear",
                        f"Newton's iteration did not converge within {problem.iterations} "
                        f"iteration(s){at}: the relative residual is {problem.residual:.3g}",
                        found=f"{problem.residual:.3g}",
                        fix="raise `solver.nonlinear.max_iterations`, give an `initial_guess`, or "
                        "check the signs of the integrals"
                        if self.problem.weak is not None
                        else "raise `solver.nonlinear.max_iterations`, shorten the time step, or "
                        "check how the properties vary with the temperature",
                    )
                )
        else:
            reason = self.record(problem, system, t)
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
        self.require_finite(problem.u.x.array, self.problem.physics, f"the solution{at}")
        if last:
            self.react(problem, system, t)

    def unknowns(self) -> dict[str, int]:
        """Return the unknowns of each system a solve sets up, over all ranks (ADR 0078).

        The spaces are those the solve uses: the primary field's, and for elasticity
        the projections' onto Lagrange elements of the mesh order.
        """

        def size(space: Any) -> int:
            return int(space.dofmap.index_map.size_global * space.dofmap.index_map_bs)

        if self.problem.weak is not None:
            return {WEAK_FIELDS[0]: size(self.V)}
        if self.problem.elasticity is None:
            return {HEAT_FIELDS[0]: size(self.V)}
        self.check_held()  # refused as the solve would refuse it, before any value is read
        elasticity = self.problem.elasticity
        plastic = elasticity is not None and elasticity.model == "von_mises"
        scalar = size(fem.functionspace(self.mesh, ("Lagrange", self.degree)))
        return ({PLASTIC_FIELDS[3]: scalar} if plastic else {}) | {
            ELASTICITY_FIELDS[0]: size(self.V),
            ELASTICITY_FIELDS[1]: size(
                fem.functionspace(self.mesh, ("Lagrange", self.degree, STRESS_SHAPE))
            ),
            ELASTICITY_FIELDS[2]: size(fem.functionspace(self.mesh, ("Lagrange", self.degree))),
        }

    def solve(self) -> list[str]:
        """Solve, writing the result files; return the fields written."""
        if self.problem.weak is not None:
            solve_weak(self, _UFL_FUNCTIONS)
            return list(WEAK_FIELDS)
        if self.problem.elasticity is not None:
            self.solve_elasticity()
            if self.problem.elasticity.model == "von_mises":
                return list(PLASTIC_FIELDS)
            return list(ELASTICITY_FIELDS if self.problem.time is None else MOTION_FIELDS)
        self.solve_heat()
        return list(HEAT_FIELDS)

    def solve_heat(self) -> None:
        """Solve heat conduction, writing the temperature and its time steps."""
        p = self.problem
        u, v = ufl.TrialFunction(self.V), ufl.TestFunction(self.V)
        (field,) = HEAT_FIELDS
        output = self.directory / f"{field}.vtkhdf"
        uh = fem.Function(self.V)
        start = time.perf_counter()
        vtkhdf.write_mesh(str(output), self.mesh)

        if p.time is None:
            t = fem.Constant(self.mesh, 0.0)
            bcs = self.dirichlet(t)
            self.ambient_checks(t)
            self.check_properties(["conductivity"])
            bc_list = [bc for bc, _ in bcs]
            steady: LinearProblem | Newton
            if p.nonlinear is None:
                steady = self.linear_problem(self.residual(u, v, t), uh, bc_list)
            else:
                self.first_guess(u, v, t, uh, bc_list)
                steady = Newton(self, self.residual(uh, v, t), uh, bc_list, p.nonlinear)
            steady.solve()
            self.check(steady, field, None)
            self.check_properties(["conductivity"], uh)
            self.write(output, uh, 0.0)
            self.timings["solve"] = time.perf_counter() - start
            return

        dt = fem.Constant(self.mesh, np.float64(p.time.step))
        varying = ["conductivity", "density", "specific_heat"]
        self.check_properties(varying)
        # A nonlinear problem is stated in the solution itself, a linear one in a trial function.
        new = u if p.nonlinear is None else uh
        t_new = fem.Constant(self.mesh, p.time.start)
        t_old = fem.Constant(self.mesh, p.time.start)
        u_old = fem.Function(self.V)
        u_older = fem.Function(self.V)
        self.start_temperature(t_old, u_old)
        self.link = self.meet()
        bcs = self.dirichlet(t_new)
        bc_list = [bc for bc, _ in bcs]
        updates = [update for _, update in bcs] + self.ambient_checks(t_new)

        euler = self.storage(new, (new - u_old) / dt, v) + self.residual(new, v, t_new)
        if p.time.scheme == "crank_nicolson":
            form = (
                self.storage(0.5 * (new + u_old), (new - u_old) / dt, v)
                + 0.5 * self.residual(new, v, t_new)
                + 0.5 * self.residual(u_old, v, t_old)
            )
        elif p.time.scheme == "bdf2":
            change = (3 * new - 4 * u_old + u_older) / (2 * dt)
            form = self.storage(new, change, v) + self.residual(new, v, t_new)
        else:
            form = euler
        uh.x.array[:] = u_old.x.array

        def make(stated: Any) -> LinearProblem | Newton:
            if p.nonlinear is None:
                return self.linear_problem(stated, uh, bc_list)
            return Newton(self, stated, uh, bc_list, p.nonlinear)

        first = make(euler) if p.time.scheme == "bdf2" else None
        problem = make(form)
        if self.link is not None:
            self.link.start(u_old)

        kept = LastSteps(self, field, uh)
        now = p.time.start
        checkpoints = Checkpoints(self, {"temperature": u_old, "temperature_before": u_older})
        if checkpoints.resumed is not None:
            now = checkpoints.resumed
            checkpoints.resume()
            uh.x.array[:] = u_old.x.array
            kept.keep(now - p.time.step, u_older.x.array.copy())
        kept.keep(now)
        self.write(output, u_old, now)

        def advance(before: float, after: float, last: bool, starting: bool = False) -> None:
            """Solve from ``u_old`` at the time ``before`` for ``uh`` at the time ``after``."""
            dt.value, t_old.value, t_new.value = after - before, before, after
            for update in updates:
                update()
            step_problem = first if first is not None and starting else problem
            self.step(step_problem, field, after, last=last)
            self.check_properties(varying, uh)

        if p.time.adaptive is not None:
            taken = self.adapt(p.time, p.time.adaptive, uh, u_old, advance, kept, output)
        else:
            taken = f"{fixed_steps(p.time)} steps of {p.time.step:g} s"
            for before, after, due, last in every_step(p.time):
                advance(before, after, last, starting=before == p.time.start)
                u_older.x.array[:] = u_old.x.array
                u_old.x.array[:] = uh.x.array
                kept.keep(after)
                if due:
                    self.write(output, uh, after)
                checkpoints.keep(after)
        if self.link is not None:
            self.link.finish()
        kept.write()
        self.timings["solve"] = time.perf_counter() - start
        self.messages.append(EngineMessage(severity="info", text=f"{taken} with {p.time.scheme}"))

    def start_temperature(self, t: fem.Constant, into: fem.Function) -> None:
        """Interpolate each block's initial temperature, on its own cells.

        At a node two blocks share, one system has one temperature: the mean of theirs.
        """
        blocks = self.problem.blocks
        if len(blocks) == 1:
            pointer = f"{blocks[0].physics}/initial_temperature"
            self.interpolate(blocks[0].initial_temperature, t, pointer, into)
            return
        total, holders = np.zeros_like(into.x.array), np.zeros_like(into.x.array)
        found = []
        for block in blocks:
            cells = np.unique(np.concatenate([self.cell_tags.find(tag) for tag in block.tags]))
            dofs = np.unique(self.V.dofmap.list[cells])
            pointer = f"{block.physics}/initial_temperature"
            whole, own, marks = (fem.Function(self.V) for _ in range(3))
            self.interpolate(block.initial_temperature, t, pointer, whole, dofs, cells)
            own.x.array[dofs], marks.x.array[dofs] = whole.x.array[dofs], 1.0
            for function in (own, marks):  # a rank need not have a cell of each block at a node
                function.x.scatter_reverse(la.InsertMode.add)
                function.x.scatter_forward()
            here = marks.x.array > 0
            total[here] += own.x.array[here] / marks.x.array[here]
            holders[here] += 1
            found.append((here, np.divide(own.x.array, marks.x.array, where=here, out=total * 0)))
        into.x.array[:] = total / holders
        shared = found[0][0] & found[1][0]
        _, apart = self.extremes(np.abs(found[0][1] - found[1][1])[shared])
        if apart > 1e-9 * self.extremes(into.x.array)[1]:
            self.messages.append(
                EngineMessage(
                    severity="warning",
                    text=f"the two blocks start up to {apart:g} K apart where they meet; the nodes "
                    "there start at the mean",
                )
            )

    def adapt(
        self,
        settings: TimeSettings,
        limits: AdaptiveSettings,
        uh: fem.Function,
        u_old: fem.Function,
        advance: Callable[[float, float, bool], None],
        kept: LastSteps,
        output: Path,
    ) -> str:
        """Take steps whose error stays below the tolerance; return how many, in words (ADR 0120).

        Each step is taken whole and in two halves. For a scheme of order p, the halves' error is
        their difference from the whole over 2^p - 1, and the halves are kept.
        """
        order = 2 if settings.scheme == "crank_nicolson" else 1
        written = settings.written or [settings.start, settings.end]
        stops = written[1:]
        now, step = settings.start, settings.step
        shortest = math.inf
        while stops:
            left = stops[0] - now
            arrives = step >= left * (1 - 1e-9)
            # No sliver of a step is left before the time to stop at.
            shorter = left / 2 if 2 * step > left else step
            after = stops[0] if arrives else now + shorter
            length, last = after - now, arrives and len(stops) == 1
            began, solves = u_old.x.array.copy(), len(self.convergence)
            advance(now, after, False)
            whole = uh.x.array.copy()
            u_old.x.array[:] = began
            middle = now + length / 2
            advance(now, middle, False)
            half = uh.x.array.copy()
            u_old.x.array[:] = half
            advance(middle, after, last)
            error = self.extremes(np.abs(uh.x.array - whole))[1] / (2**order - 1)
            accepted = error <= limits.tolerance
            self.steps.append(StepRecord(time=after, step=length, error=error, accepted=accepted))
            factor = 5.0
            if error > 0:
                ratio = limits.tolerance / error
                factor = min(5.0, max(0.2, 0.9 * ratio ** (1 / (order + 1))))
            if not accepted:
                u_old.x.array[:] = began
                del self.convergence[solves:]
                if length <= limits.min_step * (1 + 1e-9):
                    raise CaseIssue(step_too_short(now, length, error, limits))
                step = max(length * factor, limits.min_step)
                continue
            shortest = min(shortest, length)
            u_old.x.array[:] = uh.x.array
            kept.keep(middle, half)
            kept.keep(after)
            if settings.written is None or arrives:
                self.write(output, uh, after)
            # A step cut short to stop at a time says nothing against the one before it.
            step = min(max(length * factor, step if arrives else 0.0), limits.max_step)
            step = max(step, limits.min_step)
            now = after
            if arrives:
                stops.pop(0)
        good = sum(s.accepted for s in self.steps)
        return f"{good} steps, the shortest of {shortest:g} s, and {len(self.steps) - good} retaken"

    def meet(self) -> Participant | None:
        """Return the link to the other solver of a coupled run, if this is one."""
        part = self.problem.coupling
        if part is None:
            return None
        from omsys.adapters.fenicsx.participant import Participant

        assert self.problem.interface_tag is not None
        facets = self.facet_tags.find(self.problem.interface_tag)
        ds = self.ds(self.problem.interface_tag)
        if self.problem.elasticity is not None:
            return Participant(part, self.V, facets, ds)
        (domain,) = self.problem.domains  # validation refuses several in a coupled run
        return Participant(part, self.V, facets, ds, self.property(domain, "conductivity"))

    def first_guess(
        self, u: Any, v: Any, t: Any, uh: fem.Function, bcs: list[fem.DirichletBC]
    ) -> None:
        """Start a steady nonlinear solve from the linear one with the properties held still.

        They are taken at the mean of the temperatures the conditions give, which a solution
        without a source lies among.
        """
        found = []
        for bc in bcs:
            dofs, _ = bc.dof_indices()
            bc.set(uh.x.array)
            found += list(self.extremes(uh.x.array[dofs]))
        for condition in self.problem.conditions:
            if condition.type == "convection":
                ambient = fem.Function(self.V)
                facets = self.facet_tags.find(condition.tag)
                dofs = fem.locate_dofs_topological(self.V, self.mesh.topology.dim - 1, facets)
                self.interpolate(
                    condition.ambient, t, f"{condition.pointer}/ambient", ambient, dofs
                )
                found += list(self.extremes(ambient.x.array[dofs]))
        mean = fem.Constant(self.mesh, np.float64((min(found) + max(found)) / 2))
        guess = self.linear_problem(self.residual(u, v, t, at=mean), uh, bcs)
        guess.solve()
        what = f"the first guess, with the properties at {float(mean.value):g} K,"
        self.require_finite(uh.x.array, self.problem.physics, what)

    def step(self, problem: LinearProblem | Newton, field: str, t: float, last: bool) -> None:
        """Solve one time step; in a coupled run, again until the two solvers agree."""
        if isinstance(problem, Newton):
            problem.solve()
            self.check(problem, field, t, last=last)
            return
        solves = len(self.convergence)
        while True:
            self.hear(t)
            problem.solve()
            self.check(problem, field, t, last=last)
            if self.link is None or not self.link.give(problem.u, *self.held(problem)):
                return
            del self.convergence[solves:]  # only the solve that stands is recorded

    def hear(self, t: float) -> None:
        """Take what the other solver of a coupled run gave last."""
        if self.link is None:
            return
        self.link.read()
        self.require_finite(
            self.link.received.x.array,
            self.link.part.pointer,
            f"what the other solver gave at t = {t:g} s",
        )

    def held(self, problem: LinearProblem) -> tuple[Any, np.ndarray]:
        """Return the residual that holds the heat through the interface, and where it does not.

        None when no temperature is fixed on the interface; otherwise the forms that add up to
        the residual, kept apart as in ``react``, and the degrees of freedom that conditions on
        other boundaries fix.
        """
        a, L, bcs = self.systems[id(problem)]
        tag = self.problem.interface_tag
        on = {c.pointer for c in self.problem.conditions if c.tag == tag}
        assert self.link is not None
        on.add(self.link.part.pointer)
        pointers = [self.fixed[id(bc)][1] for bc in bcs]
        if not on & set(pointers):
            return None, np.empty(0, dtype=np.int32)
        others = [bc.dof_indices()[0] for bc, p in zip(bcs, pointers, strict=True) if p not in on]
        fixed = np.unique(np.concatenate(others)) if others else np.empty(0, dtype=np.int32)
        return (-L, ufl.action(a, problem.u)), fixed

    # --- linear elasticity ------------------------------------------------------------------

    def vector(self, components: Mapping[Axis, Value], pointer: str, t: Any) -> Any:
        """Return a vector of the mesh's dimension from components by axis; 0 where left out."""
        axes: tuple[Axis, ...] = ("x", "y", "z")[: self.problem.dimension]
        return ufl.as_vector(
            [
                self.value(components[a], t, f"{pointer}/{a}") if a in components else self.zero
                for a in axes
            ]
        )

    def displacement_conditions(
        self, t: Any, rate: bool = False
    ) -> list[tuple[fem.DirichletBC, Callable[[], None]]]:
        """Return a Dirichlet condition for each displacement component prescribed.

        Each comes with a function that updates it to ``t``. With ``rate``, they prescribe the
        velocity instead: the derivative of the displacement with the time.
        """
        assert self.problem.elasticity is not None
        tdim = self.mesh.topology.dim
        found: list[tuple[fem.DirichletBC, Callable[[], None]]] = []
        for condition in self.problem.elasticity.conditions:
            if condition.type != "displacement":
                continue
            facets = self.facet_tags.find(condition.tag)
            for axis, value in condition.components.items():
                sub = self.V.sub("xyz".index(axis))
                at = ufl.variable(t) if rate else t
                expression = self.value(value, at, f"{condition.pointer}/{axis}")
                if rate:
                    moves = not isinstance(value, float) and "t" in variables_of(value.tree)
                    still = not moves or isinstance(expression, float)
                    # dolfinx interpolates only what belongs to a mesh, and this may be a number
                    expression = 0.0 if still else ufl.diff(expression, at) + self.zero
                if isinstance(expression, float):  # a constant, or one that folds to one
                    dofs = fem.locate_dofs_topological(sub, tdim - 1, facets)
                    bc = fem.dirichletbc(np.float64(expression), dofs, sub)
                    found.append((bc, lambda: None))
                else:
                    collapsed, _ = sub.collapse()
                    target = fem.Function(collapsed)
                    given = fem.Expression(
                        expression, collapsed.element.interpolation_points, comm=self.mesh.comm
                    )
                    target.interpolate(given)
                    dofs = fem.locate_dofs_topological((sub, collapsed), tdim - 1, facets)
                    bc = fem.dirichletbc(target, dofs, sub)
                    found.append((bc, functools.partial(target.interpolate, given)))
                self.fixed[id(bc)] = (bc, condition.pointer, "xyz".index(axis))
        return found

    def planes(self) -> list[Plane]:
        """Return the planes of symmetry with their normals (ADR 0118)."""
        assert self.problem.elasticity is not None
        found = []
        width, tdim = self.problem.dimension, self.mesh.topology.dim
        for condition in self.problem.elasticity.conditions:
            if condition.type != "symmetry":
                continue
            facets = self.facet_tags.find(condition.tag)
            nodes = fem.locate_dofs_topological(self.V, tdim - 1, facets)
            x = self.V.tabulate_dof_coordinates()[nodes][:, :width]
            # The direction the nodes spread least in; the core has checked that they lie flat.
            total = self.comm.allreduce(np.append(x.sum(axis=0), len(x)), op=MPI.SUM)
            apart = x - total[:-1] / total[-1]
            spread = self.comm.allreduce(apart.T @ apart, op=MPI.SUM)
            normal = np.linalg.eigh(spread)[1][:, 0]
            normal[np.abs(normal) < ALIGNED] = 0.0
            found.append(Plane(nodes, normal / np.linalg.norm(normal), condition.pointer))
        return found

    def solve_elasticity(self) -> None:
        """Solve linear elasticity, at rest or in time, and write its fields.

        sigma = lambda tr(eps) I + 2 mu eps; in plane stress lambda is replaced by
        2 lambda mu / (lambda + 2 mu) (ADR 0066). A temperature takes away the stress of the
        strain it causes by itself (ADR 0108).
        """
        elasticity = self.problem.elasticity
        assert elasticity is not None
        # validation requires `plane` exactly on a 2D mesh (ADR 0066)
        assert (self.problem.dimension == 2) == (elasticity.plane is not None)
        self.check_held()
        names = ["youngs_modulus", "poisson_ratio"]
        if elasticity.temperature is not None or elasticity.temperature_file is not None:
            names.append("thermal_expansion")
        if elasticity.model == "von_mises":
            self.check_properties([*names, "yield_strength", "hardening_modulus"])
        else:
            self.check_properties(names if self.problem.time is None else [*names, "density"])
        self.materials = []
        for domain, dx in self.parts:
            E, nu, *rest = (self.property(domain, name) for name in names)
            expansion = rest[0] if rest else 0.0
            self.materials.append((elastic_constants(E, nu, expansion, elasticity.plane), dx))
        if elasticity.model == "von_mises":
            self.solve_yielding()
            return
        if self.problem.time is not None:
            self.solve_motion(self.problem.time)
            return
        if elasticity.model == "neo_hookean":
            self.solve_large_deformation()
            return

        start = time.perf_counter()
        u, v = ufl.TrialFunction(self.V), ufl.TestFunction(self.V)
        warmer, _ = self.warmer(self.zero)
        uh = fem.Function(self.V)
        bcs, planes = [bc for bc, _ in self.displacement_conditions(self.zero)], self.planes()
        problem = self.elastic_problem(self.forces(u, v, self.zero, warmer), uh, bcs, planes)
        problem.solve()
        self.check(problem, ELASTICITY_FIELDS[0], None)
        self.timings["solve"] = time.perf_counter() - start

        self.write_rest(uh, warmer)

    def write_rest(self, uh: fem.Function, warmer: Any) -> None:
        """Compute the stresses of a body at rest, and write its fields."""
        start = time.perf_counter()
        stresses = self.stresses(uh, warmer)
        for project in stresses.values():
            project(None)
        self.timings["stress"] = time.perf_counter() - start
        for name, field in [
            (ELASTICITY_FIELDS[0], uh),
            *((n, p.into) for n, p in stresses.items()),
        ]:
            output = self.directory / f"{name}.vtkhdf"
            vtkhdf.write_mesh(str(output), self.mesh)
            self.write(output, field, 0.0)

    def solid(self) -> str:
        """Return the catalog entry of the elastic body."""
        assert self.problem.elasticity is not None
        return {
            "linear": "linear_elasticity",
            "neo_hookean": "hyperelasticity",
            "von_mises": "plasticity",
        }[self.problem.elasticity.model]

    def solve_large_deformation(self) -> None:
        """Solve a hyperelastic body at rest, raising the load from zero (ADR 0121).

        Newton's iteration is tried with the whole load. Where it does not converge, the load
        and the prescribed displacements are raised in parts, each from the last solution.
        """
        settings = self.problem.nonlinear
        assert settings is not None
        start = time.perf_counter()
        share = fem.Constant(self.mesh, np.float64(1.0))
        uh, v = fem.Function(self.V), ufl.TestFunction(self.V)
        bcs, planes = [bc for bc, _ in self.displacement_conditions(self.zero)], self.planes()
        fixed = [self.fixed[id(bc)] for bc in bcs]
        held = directions(self.V, fixed, planes)
        raised = Raised(held, share, self.volume_ratio(uh))
        newton = Newton(self, self.large_forces(uh, v, share), uh, bcs, settings, raised)
        done, part, parts, smallest = 0.0, 1.0, 0, 2.0**-12
        while done < 1:
            share.value = min(done + part, 1.0)
            before = uh.x.array.copy()
            newton.solve()
            if newton.converged:
                self.check(newton, ELASTICITY_FIELDS[0], None, last=share.value == 1)
                done, parts, part = float(share.value), parts + 1, 2 * part
                raised.done = done
                continue
            uh.x.array[:] = before
            part = (float(share.value) - done) / 2
            if part < smallest:
                raise CaseIssue(
                    Issue(
                        "backend.solver_failed",
                        self.problem.physics,
                        f"no equilibrium was found beyond {done:.3g} of the load: the body may "
                        "give way or buckle there, or its elements turn inside out",
                        fix="lower the load or refine the mesh; near a load where the body "
                        "buckles, prescribe a displacement instead of a force",
                    )
                )
        self.timings["solve"] = time.perf_counter() - start
        text = "the load was applied at once" if parts == 1 else f"the load was raised in {parts}"
        self.messages.append(
            EngineMessage(severity="info", text=text if parts == 1 else f"{text} parts")
        )
        self.write_rest(uh, None)

    def gradient(self, u: Any) -> Any:
        """Return the deformation gradient F = I + grad u."""
        return ufl.Identity(self.problem.dimension) + ufl.grad(u)

    def volume_ratio(self, u: fem.Function) -> Callable[[], float]:
        """Return a function that finds the smallest det F at the points of integration."""
        cell = self.mesh.basix_cell()
        points, _ = basix.make_quadrature(cell, 2 * self.degree)
        ratio = fem.Expression(ufl.det(self.gradient(u)), points, comm=self.mesh.comm)
        cells = np.arange(
            self.mesh.topology.index_map(self.mesh.topology.dim).size_local, dtype=np.int32
        )

        def smallest() -> float:
            found = ratio.eval(self.mesh, cells)
            least = float(np.min(found, initial=np.inf))
            least = -math.inf if math.isnan(least) else least
            return float(self.comm.allreduce(least, op=MPI.MIN))

        return smallest

    def large_forces(self, u: fem.Function, v: Any, share: Any) -> Any:
        """Return the residual of a hyperelastic body under a ``share`` of its loads."""
        elasticity = self.problem.elasticity
        assert elasticity is not None
        F = self.gradient(u)
        volume, turned = ufl.det(F), ufl.inv(F).T
        form = sum(
            ufl.inner(of.mu * (F - turned) + of.lam * ufl.ln(volume) * turned, ufl.grad(v)) * dx
            for of, dx in self.materials
        )
        if elasticity.body_force:
            pointer = f"{self.problem.physics}/body_force"
            force = self.vector(elasticity.body_force, pointer, self.zero)
            form -= share * ufl.inner(force, v) * self.dx
        normal = ufl.FacetNormal(self.mesh)
        for condition in elasticity.conditions:
            ds, pointer = self.ds(condition.tag), f"{condition.pointer}/value"
            if condition.type == "traction":
                traction = self.vector(condition.components, pointer, self.zero)
                form -= share * ufl.inner(traction, v) * ds
            elif condition.type == "pressure":
                pressure = self.value(condition.pressure, self.zero, pointer)
                form += share * pressure * volume * ufl.inner(turned * normal, v) * ds
        return form

    def cauchy(self, u: Any, of: ElasticConstants, warm: Any) -> Any:
        """Return the stress of a displacement as a 3-by-3 tensor."""
        elasticity = self.problem.elasticity
        assert elasticity is not None
        if elasticity.model == "neo_hookean":
            F = self.gradient(u)
            volume = ufl.det(F)
            identity = ufl.Identity(self.problem.dimension)
            outward = of.lam * ufl.ln(volume) / volume
            sigma = of.mu / volume * (F * F.T - identity) + outward * identity
            szz = outward  # in plane strain the thickness stays
        else:
            sigma = self.in_plane(u, of) - of.thermal * warm * ufl.Identity(self.problem.dimension)
            # The out-of-plane stress: 0 in plane stress, lambda tr(eps) in plane strain.
            szz = 0.0
            if elasticity.plane == "strain":
                szz = of.lam * ufl.tr(self.strain(u)) - of.thermal_zz * warm
        if self.problem.dimension == 3:
            return sigma
        return ufl.as_tensor(
            [
                [sigma[0, 0], sigma[0, 1], 0.0],
                [sigma[1, 0], sigma[1, 1], 0.0],
                [0.0, 0.0, szz],
            ]
        )

    def solve_motion(self, settings: TimeSettings) -> None:
        """Solve linear elasticity in time with fixed steps (ADR 0119).

        The displacement u and the velocity v follow du/dt = v and rho dv/dt = F(u), both by the
        one scheme. The new velocity is ``slope * u + before``, which leaves u to solve for.
        """
        elasticity = self.problem.elasticity
        assert elasticity is not None
        start = time.perf_counter()
        pointer = self.problem.physics
        dt = settings.step
        t_new = fem.Constant(self.mesh, np.float64(settings.start))
        t_old = fem.Constant(self.mesh, np.float64(settings.start))
        u, w = ufl.TrialFunction(self.V), ufl.TestFunction(self.V)
        uh, vh, u_old, v_old, u_older, v_older = (fem.Function(self.V) for _ in range(6))

        conditions, planes = self.displacement_conditions(t_new), self.planes()
        bcs = [bc for bc, _ in conditions]
        for name, into in (("initial_displacement", uh), ("initial_velocity", vh)):
            given = self.vector(getattr(elasticity, name), f"{pointer}/{name}", t_new)
            points = self.V.element.interpolation_points
            into.interpolate(fem.Expression(given, points, comm=self.mesh.comm))
            self.require_finite(into.x.array, f"{pointer}/{name}", f"the {name} at a mesh node")
        self.check_start(uh, directions(self.V, [self.fixed[id(bc)] for bc in bcs], planes))
        rates = [bc for bc, _ in self.displacement_conditions(t_new, rate=True)]
        width = self.problem.dimension
        for held in directions(self.V, [self.fixed[id(bc)] for bc in rates], planes):
            at = slice(held.node * width, (held.node + 1) * width)
            here = vh.x.array[at]
            vh.x.array[at] = here + (held.value - float(held.along @ here)) * held.along
        vh.x.scatter_forward()

        warm_new, check_new = self.warmer(t_new)
        warm_old, _ = self.warmer(t_old)
        self.link = self.meet()
        if self.link is not None and "displacement" in self.link.part.gives:
            self.check_interface_start(uh, self.link)

        def motion(scheme: str) -> tuple[Any, Any]:
            """Return the equation of one step, and the new velocity but for its u."""
            slope, before = 1 / dt, -u_old / dt
            speeding = (slope * u + before - v_old) / dt
            forces = self.forces(u, w, t_new, warm_new)
            if scheme == "crank_nicolson":
                slope, before = 2 / dt, -2 * u_old / dt - v_old
                speeding = (slope * u + before - v_old) / dt
                forces = 0.5 * forces + 0.5 * self.forces(u_old, w, t_old, warm_old)
            elif scheme == "bdf2":
                slope, before = 1.5 / dt, (-4 * u_old + u_older) / (2 * dt)
                speeding = (3 * (slope * u + before) - 4 * v_old + v_older) / (2 * dt)
            inertia = sum(
                self.property(domain, "density") * ufl.inner(speeding, w) * dx
                for domain, dx in self.parts
            )
            points = self.V.element.interpolation_points
            return inertia + forces, fem.Expression(
                slope * uh + before, points, comm=self.mesh.comm
            )

        scheme = str(settings.scheme)
        form, velocity = motion(scheme)
        problem = self.elastic_problem(form, uh, bcs, planes)
        first, first_velocity = problem, velocity
        if scheme == "bdf2":  # which needs two steps behind it
            form, first_velocity = motion("implicit_euler")
            first = self.elastic_problem(form, uh, bcs, planes)

        stresses = self.stresses(uh, warm_new)
        written = {"displacement": uh, "velocity": vh, **{n: p.into for n, p in stresses.items()}}
        for name in written:
            vtkhdf.write_mesh(str(self.directory / f"{name}.vtkhdf"), self.mesh)

        def output() -> None:
            began = time.perf_counter()
            for project in stresses.values():
                project(float(t_new.value))
            for name, field in written.items():
                self.write(self.directory / f"{name}.vtkhdf", field, float(t_new.value))
            self.timings["stress"] = self.timings.get("stress", 0.0) + time.perf_counter() - began

        kept = [LastSteps(self, "displacement", uh), LastSteps(self, "velocity", vh)]
        now = settings.start
        checkpoints = Checkpoints(
            self,
            {
                "displacement": uh,
                "displacement_before": u_old,
                "velocity": vh,
                "velocity_before": v_old,
            },
        )
        if checkpoints.resumed is not None:
            now = checkpoints.resumed
            checkpoints.resume()
            t_new.value = now
            for field, older in zip(kept, (u_old, v_old), strict=True):
                field.keep(now - dt, older.x.array.copy())
        for field in kept:
            field.keep(now)
        output()
        if self.link is not None:
            self.link.start(uh)
        for before, after, due, last in every_step(settings):
            for older, old, new in ((u_older, u_old, uh), (v_older, v_old, vh)):
                older.x.array[:] = old.x.array
                old.x.array[:] = new.x.array
            t_old.value, t_new.value = before, after
            for _, update in conditions:
                update()
            check_new()
            step = first if before == settings.start else problem
            if isinstance(step, HeldProblem):
                step.hold(directions(self.V, [self.fixed[id(bc)] for bc in bcs], planes))
            solves = len(self.convergence)
            while True:
                self.hear(after)
                step.solve()
                # The matrix is the same at every step, and so is its factorisation.
                step.solver.getPC().setReusePreconditioner(True)
                self.check(step, "displacement", after, last=last)
                if self.link is None or not self.link.give(uh, None, np.empty(0, np.int32)):
                    break
                del self.convergence[solves:]  # only the solve that stands is recorded
            vh.interpolate(first_velocity if step is first else velocity)
            vh.x.scatter_forward()
            for field in kept:
                field.keep(after)
            if due:
                output()
            checkpoints.keep(after)
        if self.link is not None:
            self.link.finish()
        for field in kept:
            field.write()
        self.timings["solve"] = time.perf_counter() - start - self.timings["stress"]
        self.messages.append(
            EngineMessage(
                severity="info", text=f"{fixed_steps(settings)} steps of {dt:g} s with {scheme}"
            )
        )

    def solve_yielding(self) -> None:
        """Solve a body that yields, one equilibrium for each step of its loads (ADR 0122).

        The plastic strain is kept at the points of integration. In each step the stress is
        returned to the yield surface along the deviator, which is exact for the implicit Euler
        step of this model.
        """
        settings, newton_settings = self.problem.time, self.problem.nonlinear
        assert settings is not None and newton_settings is not None
        start = time.perf_counter()
        t_new = fem.Constant(self.mesh, np.float64(settings.start))
        uh, w = fem.Function(self.V), ufl.TestFunction(self.V)
        rule = {"quadrature_degree": max(1, 2 * (self.degree - 1)), "quadrature_scheme": "default"}
        cell = self.mesh.basix_cell()
        points, _ = basix.make_quadrature(cell, rule["quadrature_degree"])

        def history(shape: tuple[int, ...]) -> fem.Function:
            element = basix.ufl.quadrature_element(
                cell, shape, points=points, weights=basix.make_quadrature(cell, degree)[1]
            )
            return fem.Function(fem.functionspace(self.mesh, element))

        degree = rule["quadrature_degree"]
        gathered, flowed = history(()), history((3, 3))

        def returned(domain: Domain, of: ElasticConstants) -> tuple[Any, Any, Any]:
            """Return the stress at the end of the step, and the growth of both strains."""
            strain = self.strain_3d(uh)
            deviator = 2 * of.mu * (ufl.dev(strain) - flowed)
            # The smallest normal number keeps the derivative finite where there is no stress.
            size = ufl.sqrt(1.5 * ufl.inner(deviator, deviator) + 1e-300)
            hardening = self.property(domain, "hardening_modulus")
            limit = self.property(domain, "yield_strength") + hardening * gathered
            over = size - limit
            # A point left on the yield surface by the last step is over it by rounding only. Were
            # that taken for yielding, a step that unloads would start with the softer tangent.
            yields = ufl.conditional(ufl.gt(over, 1e-10 * limit), 1.0, 0.0)
            growth = yields * over / (3 * of.mu + hardening)
            flow = 1.5 * growth / size * deviator
            volume = (of.lam + 2 * of.mu / 3) * ufl.tr(strain) * ufl.Identity(3)
            return volume + deviator - 2 * of.mu * flow, growth, flow

        parts = [
            (returned(domain, of), dx.reconstruct(metadata=rule))
            for (domain, _), (of, dx) in zip(self.parts, self.materials, strict=True)
        ]
        residual = sum(ufl.inner(s, self.strain_3d(w)) * dx for (s, _, _), dx in parts)
        residual -= self.loads(w, t_new)

        conditions, planes = self.displacement_conditions(t_new), self.planes()
        bcs = [bc for bc, _ in conditions]
        raised = Raised([], fem.Constant(self.mesh, np.float64(1.0)))
        newton = Newton(self, residual, uh, bcs, newton_settings, raised)
        updates = [
            (into, self.at_points(into, points, [found[i] for found, _ in parts]))
            for i, into in ((1, gathered), (2, flowed))
        ]
        # The history is that of the end of the step by the time the stress is projected.
        elastic = [
            (s - 2 * of.mu * flowed, dx)
            for (of, _), (_, dx) in zip(self.materials, parts, strict=True)
            for s in [
                2 * of.mu * self.strain_3d(uh)
                + of.lam * ufl.tr(self.strain_3d(uh)) * ufl.Identity(3)
            ]
        ]
        sizes = [(ufl.sqrt(1.5 * ufl.inner(ufl.dev(s), ufl.dev(s))), dx) for s, dx in elastic]
        strains = [(gathered, dx) for _, dx in elastic]
        projections = {
            PLASTIC_FIELDS[1]: Projection(self, elastic, STRESS_SHAPE, PLASTIC_FIELDS[1]),
            PLASTIC_FIELDS[2]: Projection(self, sizes, (), PLASTIC_FIELDS[2]),
            PLASTIC_FIELDS[3]: Projection(self, strains, (), PLASTIC_FIELDS[3]),
        }
        written = {"displacement": uh, **{n: p.into for n, p in projections.items()}}
        for name in written:
            vtkhdf.write_mesh(str(self.directory / f"{name}.vtkhdf"), self.mesh)

        def output() -> None:
            began = time.perf_counter()
            for project in projections.values():
                project(float(t_new.value))
            for name, field in written.items():
                self.write(self.directory / f"{name}.vtkhdf", field, float(t_new.value))
            self.timings["stress"] = self.timings.get("stress", 0.0) + time.perf_counter() - began

        output()
        width, steps = self.problem.dimension, fixed_steps(settings)
        for _, after, due, last in every_step(settings):
            t_new.value = after
            for _, update in conditions:
                update()
            raised.held = [
                dataclasses.replace(d, value=d.value - float(d.along @ uh.x.array[at]))
                for d in directions(self.V, [self.fixed[id(bc)] for bc in bcs], planes)
                for at in [slice(d.node * width, (d.node + 1) * width)]
            ]
            newton.solve()
            if not newton.converged:
                raise CaseIssue(
                    Issue(
                        "backend.solver_failed",
                        self.problem.physics,
                        f"no equilibrium was found at {after:g} s: the body may not be able to "
                        "carry the load, or the step is too long",
                        fix="lower the load, take shorter steps, or prescribe a displacement "
                        "instead of a force",
                    )
                )
            self.check(newton, PLASTIC_FIELDS[0], after, last=last)
            found = [evaluate() for _, evaluate in updates]
            for (into, _), grown in zip(updates, found, strict=True):
                into.x.array[:] += grown
            if due:
                output()
        self.timings["solve"] = time.perf_counter() - start - self.timings["stress"]
        self.messages.append(
            EngineMessage(severity="info", text=f"{steps} steps of the loads, each in equilibrium")
        )

    def at_points(
        self, into: fem.Function, points: np.ndarray, per_domain: list[Any]
    ) -> Callable[[], np.ndarray]:
        """Return a function that evaluates what each domain gives at the integration points."""
        topology = self.mesh.topology
        local = topology.index_map(topology.dim)
        count = local.size_local + local.num_ghosts
        cells = [self.cell_tags.find(domain.tag) for domain, _ in self.parts]
        given = [fem.Expression(e, points, comm=self.mesh.comm) for e in per_domain]
        shape = (count, len(points), into.function_space.dofmap.index_map_bs)

        def evaluate() -> np.ndarray:
            found = np.zeros(shape)
            for expression, on in zip(given, cells, strict=True):
                found[on] = expression.eval(self.mesh, on).reshape(-1, *shape[1:])
            values = np.zeros_like(into.x.array).reshape(-1, shape[2])
            values[into.function_space.dofmap.list.ravel()] = found.reshape(-1, shape[2])
            return values.ravel()

        return evaluate

    def strain_3d(self, u: Any) -> Any:
        """Return the small strain as a 3-by-3 tensor, without strain across a 2D mesh."""
        e = self.strain(u)
        if self.problem.dimension == 3:
            return e
        return ufl.as_tensor([[e[0, 0], e[0, 1], 0.0], [e[1, 0], e[1, 1], 0.0], [0.0, 0.0, 0.0]])

    def check_start(self, u: fem.Function, held: list[Direction]) -> None:
        """Refuse a start at which a condition does not hold: the body would jump at once."""
        width = self.problem.dimension
        values = [float(d.along @ u.x.array[d.node * width : (d.node + 1) * width]) for d in held]
        largest = max([abs(d.value) for d in held], default=0.0)
        largest = max(largest, float(np.max(np.abs(u.x.array), initial=0.0)))
        largest = float(self.comm.allreduce(largest, op=MPI.MAX))
        apart = [
            (abs(v - d.value), d.pointer)
            for v, d in zip(values, held, strict=True)
            if abs(v - d.value) > SAME_START * largest
        ]
        found = [a for a in self.comm.allgather(max(apart, default=None)) if a is not None]
        if found:
            far, pointer = max(found)
            raise CaseIssue(start_conflict(pointer, far))

    def check_interface_start(self, u: fem.Function, link: Participant) -> None:
        """Refuse a body that moves a flow and is displaced there at the start (ADR 0125).

        The flow starts on the mesh as the case draws it, so its boundary would jump.
        """
        found = np.abs(u.x.array[link.unrolled(link.mine)])
        largest = float(self.comm.allreduce(np.max(found, initial=0.0), op=MPI.MAX))
        size = float(np.ptp(self.mesh.geometry.x, axis=0).max())
        if largest > SAME_START * self.comm.allreduce(size, op=MPI.MAX):
            raise CaseIssue(start_conflict(link.part.pointer, largest))

    def elastic_problem(
        self, form: Any, u: fem.Function, bcs: list[fem.DirichletBC], planes: list[Plane]
    ) -> LinearProblem:
        """Make the linear problem for a displacement, with its conditions."""
        problem = self.linear_problem(form, u, [] if planes else bcs, held=bool(planes))
        if isinstance(problem, HeldProblem):
            problem.hold(directions(self.V, [self.fixed[id(bc)] for bc in bcs], planes))
        if petsc_options_for(self.problem, self.comm.size).get("pc_type") == "gamg":
            problem.A.setNearNullSpace(self.rigid_body_modes())
        return problem

    def warmer(self, t: Any) -> tuple[Any, Callable[[], None]]:
        """Return how far the body is above its reference temperature, as UFL at ``t``.

        With it comes a check of the temperature at the mesh nodes, which has been run once.
        """
        elasticity = self.problem.elasticity
        assert elasticity is not None
        pointer = f"{self.problem.physics}/temperature"
        if elasticity.temperature_file is not None:
            warmer = fem.Function(self.V.sub(0).collapse()[0])
            nodes = warmer.function_space.tabulate_dof_coordinates()
            computed = read_nodal(elasticity.temperature_file, HEAT_FIELDS[0], nodes, pointer)
            warmer.x.array[:] = computed - elasticity.reference_temperature
            return warmer, lambda: None
        if elasticity.temperature is None:
            return None, lambda: None
        nodal = fem.Function(self.V.sub(0).collapse()[0])
        check = functools.partial(self.interpolate, elasticity.temperature, t, pointer, nodal)
        check()
        given = self.value(elasticity.temperature, t, pointer)
        return given - elasticity.reference_temperature, check

    def strain(self, u: Any) -> Any:
        """Return the small strain of a displacement."""
        return ufl.sym(ufl.grad(u))

    def in_plane(self, u: Any, of: ElasticConstants) -> Any:
        """Return the stress of a displacement in the mesh's own directions, without heat."""
        identity = ufl.Identity(self.problem.dimension)
        return of.in_plane * ufl.tr(self.strain(u)) * identity + 2 * of.mu * self.strain(u)

    def forces(self, u: Any, v: Any, t: Any, warmer: Any) -> Any:
        """Return the form of the stress less the loads at ``t``, which is 0 at rest."""
        elasticity = self.problem.elasticity
        assert elasticity is not None
        form = sum(
            ufl.inner(self.in_plane(u, of), self.strain(v)) * dx for of, dx in self.materials
        )
        if warmer is not None:
            form -= sum(of.thermal * warmer * ufl.div(v) * dx for of, dx in self.materials)
        return form - self.loads(v, t)

    def loads(self, v: Any, t: Any) -> Any:
        """Return the form of the loads at ``t`` on the undeformed body."""
        elasticity = self.problem.elasticity
        assert elasticity is not None
        form = ufl.inner(ufl.as_vector([self.zero] * self.problem.dimension), v) * self.dx
        if elasticity.body_force:
            force = self.vector(elasticity.body_force, f"{self.problem.physics}/body_force", t)
            form += ufl.inner(force, v) * self.dx
        n = ufl.FacetNormal(self.mesh)
        for condition in elasticity.conditions:
            ds = self.ds(condition.tag)
            if condition.type == "traction":
                traction = self.vector(condition.components, f"{condition.pointer}/value", t)
                form += ufl.inner(traction, v) * ds
            elif condition.type == "pressure":
                pressure = self.value(condition.pressure, t, f"{condition.pointer}/value")
                form -= pressure * ufl.inner(n, v) * ds
        if self.link is not None and "force" in self.link.part.takes:
            form += ufl.inner(self.link.received, v) * self.link.ds
        return form

    def stresses(self, u: fem.Function, warmer: Any) -> dict[str, Projection]:
        """Return the projections that compute the stress and the von Mises stress of ``u``.

        They are onto Lagrange elements of the mesh order, to have values at the mesh nodes.
        """
        elasticity = self.problem.elasticity
        assert elasticity is not None
        warm = 0.0 if warmer is None else warmer
        stresses, von_mises = [], []
        for of, dx in self.materials:
            sigma = self.cauchy(u, of, warm)
            deviator = sigma - ufl.tr(sigma) / 3 * ufl.Identity(3)
            stresses.append((sigma, dx))
            von_mises.append((ufl.sqrt(1.5 * ufl.inner(deviator, deviator)), dx))
        return {
            ELASTICITY_FIELDS[1]: Projection(self, stresses, STRESS_SHAPE, ELASTICITY_FIELDS[1]),
            ELASTICITY_FIELDS[2]: Projection(self, von_mises, (), ELASTICITY_FIELDS[2]),
        }

    def check_held(self) -> None:
        """Refuse a case whose displacement conditions leave an axis of the mesh free.

        The backend checks this before the run when the geometry fixes the dimension;
        a mesh file or a ``.geo`` geometry is checked here, once the mesh is read.
        """
        issue = unheld_axes(self.problem)
        if issue is not None:
            raise CaseIssue(issue)

    def rigid_body_modes(self) -> Any:
        """Return the rigid-body motions as a PETSc null space, which multigrid needs."""
        from dolfinx import la
        from petsc4py import PETSc

        dimension = self.problem.dimension
        index_map = self.V.dofmap.index_map
        count = 3 if dimension == 2 else 6
        modes = [la.vector(index_map, dimension, dtype=PETSc.ScalarType) for _ in range(count)]
        arrays = [mode.array for mode in modes]
        x = self.V.tabulate_dof_coordinates()[: index_map.size_local]
        node = np.arange(index_map.size_local)
        for i in range(dimension):  # translations
            arrays[i][node * dimension + i] = 1.0
        # rotations: about z in 2D; about x, y and z in 3D
        rotations = [(0, 1)] if dimension == 2 else [(0, 1), (1, 2), (2, 0)]
        for k, (a, b) in enumerate(rotations, start=dimension):
            arrays[k][node * dimension + a] = -x[:, b]
            arrays[k][node * dimension + b] = x[:, a]
        la.orthonormalize(modes)
        return PETSc.NullSpace().create(vectors=[mode.petsc_vec for mode in modes])

    # --- output ------------------------------------------------------------------------------

    def write(self, output: Path, u: fem.Function, t: float) -> None:
        """Append a field at the mesh nodes, at time ``t``; vectors get three components."""
        space = u.function_space
        size = space.dofmap.index_map_bs
        values = u.x.array.reshape(-1, size)
        nodes = np.zeros((self.mesh.geometry.x.shape[0], size))
        nodes[self.mesh.geometry.dofmap.ravel()] = values[space.dofmap.list.ravel()]
        if space.value_shape == (2,):  # a 2D vector: z = 0, as VTK expects three
            nodes = np.hstack([nodes, np.zeros((nodes.shape[0], 1))])
        local = self.mesh.geometry.index_map().size_local
        vtkhdf.write_point_data(str(output), self.mesh, nodes[:local].ravel(), t)


def rename_field(output: Path, field: str) -> None:
    """Name the written field after the file (dolfinx names point data ``u``)."""
    import h5py

    with h5py.File(output, "r+") as file:
        root = file["VTKHDF"]
        data = root["PointData"]
        data.move("u", field)
        for kind, name in list(data.attrs.items()):  # "Vectors": "u", and the like
            if name in (b"u", "u"):
                data.attrs.create(kind, np.bytes_(field))
        root["Steps"]["PointDataOffsets"].move("u", field)


LAST_STEPS = "last_steps"
"""The folder in the native case for the last time steps, each by itself."""


class LastSteps:
    """Keeps a field at the last three times, for the checks after the solve (ADR 0120).

    They need the last time steps, which the results leave out when the case chooses its
    output times or lets the steps adapt.
    """

    def __init__(self, solver: Solver, name: str, field: fem.Function) -> None:
        """Keep ``field``, which is called ``name`` in the results."""
        self.solver, self.name, self.field = solver, name, field
        settings = solver.problem.time
        assert settings is not None
        self.needed = (
            settings.written is not None
            or settings.adaptive is not None
            or settings.resume is not None  # the steps before are in another run's results
        )
        self.kept: list[tuple[float, np.ndarray]] = []

    def keep(self, t: float, values: np.ndarray | None = None) -> None:
        """Keep the field as it is now, or ``values`` of it, at the time ``t``."""
        if self.needed:
            values = self.field.x.array.copy() if values is None else values
            self.kept = [*self.kept[-2:], (t, values)]

    def write(self) -> None:
        """Write what is kept beside the results."""
        if not self.needed:
            return
        folder = self.solver.directory / LAST_STEPS
        if self.solver.comm.rank == 0:
            folder.mkdir(exist_ok=True)
        self.solver.comm.barrier()
        output = folder / f"{self.name}.vtkhdf"
        vtkhdf.write_mesh(str(output), self.solver.mesh)
        past = fem.Function(self.field.function_space)
        for t, values in self.kept:
            past.x.array[:] = values
            self.solver.write(output, past, t)
        self.solver.last_steps.append(self.name)


def fixed_steps(settings: TimeSettings) -> int:
    """Return the number of steps of one length to take, which validation has found to be whole."""
    since = settings.start if settings.resume is None else settings.resume
    return round((settings.end - since) / settings.step)


def every_step(settings: TimeSettings) -> Iterator[tuple[float, float, bool, bool]]:
    """Yield where each fixed step starts and ends, whether it is written, and if it is the last.

    A run that continues another takes the steps after it, each as if none had been left out.
    """
    steps = round((settings.end - settings.start) / settings.step)
    dt = (settings.end - settings.start) / steps
    written = None
    if settings.written is not None:
        written = {round((t - settings.start) / dt) for t in settings.written}
    for n in range(steps - fixed_steps(settings) + 1, steps + 1):
        before, after = settings.start + (n - 1) * dt, settings.start + n * dt
        yield before, after, written is None or n in written, n == steps


class Projection:
    """The L2 projection of a stress onto Lagrange elements of the mesh order."""

    def __init__(
        self, solver: Solver, parts: list[tuple[Any, Any]], shape: tuple[int, ...], system: str
    ) -> None:
        """Set it up; ``parts`` has the expression on each domain, with that domain's measure."""
        self.solver, self.system = solver, system
        space = fem.functionspace(solver.mesh, ("Lagrange", solver.degree, shape))
        p, q = ufl.TrialFunction(space), ufl.TestFunction(space)
        self.into = fem.Function(space)
        direct = {"ksp_type": "preonly", "pc_type": "lu", "pc_factor_mat_solver_type": "mumps"}
        form = ufl.inner(p, q) * solver.dx - sum(ufl.inner(e, q) * dx for e, dx in parts)
        self.problem = solver.linear_problem(form, self.into, [], options=direct)

    def __call__(self, t: float | None) -> None:
        """Project, at the time ``t`` of a run in time, into ``into``."""
        solver = self.solver
        self.problem.solve()
        self.problem.solver.getPC().setReusePreconditioner(True)  # the matrix stays the same
        reason = solver.record(self.problem, self.system, t)
        if reason <= 0:
            raise CaseIssue(
                Issue(
                    "backend.solver_failed",
                    solver.problem.physics,
                    f"projecting the stress to the mesh nodes failed (PETSc reason {reason})",
                    found=str(reason),
                )
            )
        solver.require_finite(self.into.x.array, solver.problem.physics, "the projected stress")


@dataclasses.dataclass
class Raised:
    """What holds a body that deforms much (ADR 0121) or yields (ADR 0122), and its load."""

    held: list[Direction]
    """The directions held, with the whole prescribed displacements."""
    share: fem.Constant
    """The share of the load to apply now."""
    volume_ratio: Callable[[], float] | None = None
    """Finds the smallest det F, which an element turned inside out makes negative."""
    done: float = 0.0
    """The share that the body is in equilibrium with."""


class Newton:
    """Newton's iteration for a residual stated in the solution itself (ADR 0110)."""

    def __init__(
        self,
        solver: Solver,
        form: Any,
        u: fem.Function,
        bcs: list[fem.DirichletBC],
        settings: NewtonSettings,
        raised: Raised | None = None,
    ) -> None:
        """Solve ``form`` = 0 for ``u``, which holds the first guess and then the solution.

        ``raised`` is for a load applied in parts; it then says what is held, not ``bcs``.
        """
        self.form, self.u, self.bcs, self.settings = form, u, bcs, settings
        self.raised = raised
        self.iterations, self.residual, self.converged = 0, math.inf, False
        space = u.function_space
        self.unknowns = int(space.dofmap.index_map.size_global * space.dofmap.index_map_bs)
        self.change = fem.Function(space)
        jacobian = ufl.derivative(form, u, ufl.TrialFunction(space))
        still = []
        for bc in bcs if raised is None else []:
            _, _, axis = solver.fixed[id(bc)]
            into = space if axis is None else space.sub(axis)
            still.append(fem.dirichletbc(np.float64(0.0), bc.dof_indices()[0], into))
        self.linear = solver.linear_problem(
            jacobian + form, self.change, still, held=raised is not None
        )
        vector = solver.problem.elasticity is not None
        if vector and petsc_options_for(solver.problem, solver.comm.size).get("pc_type") == "gamg":
            self.linear.A.setNearNullSpace(solver.rigid_body_modes())

    def solve(self) -> None:
        """Iterate from ``u`` until the residual is small against the linearised system's b.

        With J the Jacobian, r the residual and du the change, J (u + du) = J u - r; the
        measure is ‖r‖ / ‖J u - r‖, which for a linear problem is that of ADR 0076.
        """
        u, settings, raised = self.u, self.settings, self.raised
        if raised is None:
            for bc in self.bcs:
                bc.set(u.x.array)
            u.x.scatter_forward()
        self.converged = False
        for n in range(1, settings.max_iterations + 1):
            self.iterations = n
            moving = 0.0
            if raised is not None:  # the first change moves what is held, and the body with it
                moving = float(raised.share.value) - raised.done if n == 1 else 0.0
                assert isinstance(self.linear, HeldProblem)
                self.linear.hold(
                    [dataclasses.replace(d, value=moving * d.value) for d in raised.held]
                )
            self.linear.solve()  # b is -r, and 0 where the unknown is fixed
            rest, whole = self.linear.b.duplicate(), self.linear.b.duplicate()
            self.linear.A.mult(u.x.petsc_vec, whole)
            whole.axpy(1.0, self.linear.b)
            self.linear.b.copy(rest)
            absolute, scale = float(rest.norm()), float(whole.norm())
            rest.destroy()
            whole.destroy()
            self.residual = absolute / scale if scale > 0 else absolute
            if not math.isfinite(self.residual + float(self.linear.x.norm())):
                return  # there is no next state to solve from
            whole_step = self.step(moving != 0)
            if whole_step is None:
                return
            small = (
                self.residual <= settings.relative_tolerance
                or absolute <= settings.absolute_tolerance
            )
            if small and whole_step and not moving:  # else the residual is not of this state
                self.converged = True
                return

    def step(self, moving: bool) -> bool | None:
        """Add the change, or a part of it; return whether it was whole, or None if it cannot be.

        A change that would turn an element inside out is halved. One that is ``moving`` what
        is held is taken whole or not at all.
        """
        u, before = self.u, self.u.x.array.copy()
        part = 1.0
        while part >= (1.0 if moving else 2.0**-6):
            u.x.array[:] = before + part * self.change.x.array
            ratio = None if self.raised is None else self.raised.volume_ratio
            if ratio is None or ratio() > 0:
                return part == 1.0
            part /= 2
        u.x.array[:] = before
        return None


def depends_on_temperature(given: Property) -> bool:
    """Return whether a material property varies with the temperature."""
    if isinstance(given, Table):
        return True
    return not isinstance(given, float) and "T" in variables_of(given.tree)


def main(argv: list[str]) -> int:
    """Run the solver on the native case in ``argv[0]``; return the exit status.

    With ``--count``, set up each system, report its unknowns and solve nothing.
    """
    sys.setrecursionlimit(RECURSION_LIMIT)
    directory = Path(argv[0])
    counting = "--count" in argv[1:]
    comm = MPI.COMM_WORLD
    issues: list[Issue] = []
    solver: Solver | None = None
    status = 0
    try:
        solver = Solver(directory, comm)
        if counting:
            solver.dofs = solver.unknowns()
            fields = []
        else:
            fields = solver.solve()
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
        if status == 0 and not counting:
            assert solver is not None
            for field in fields:
                rename_field(directory / f"{field}.vtkhdf", field)
            for field in solver.last_steps:
                rename_field(directory / LAST_STEPS / f"{field}.vtkhdf", field)
            write_results(directory, fields)
        write_diagnostics(
            directory,
            issues=issues,
            convergence=solver.convergence if solver else [],
            timings=solver.timings if solver else {},
            messages=solver.messages if solver else [],
            dofs=solver.dofs if solver else {},
            reactions=list(solver.reactions.values()) if solver else [],
            steps=solver.steps if solver else [],
            last_steps=LAST_STEPS if solver and solver.last_steps else None,
            counted=counting,
        )
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
