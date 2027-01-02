"""Solves a weak form of the user's own, for one scalar unknown at rest (ADR 0129).

The integrands come as text and become a tree, and the tree becomes UFL; nothing of them is
run as code.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import ufl
from dolfinx import fem
from dolfinx.io import vtkhdf

from omsys.adapters.native.outputs import CaseIssue
from omsys.adapters.native.problem import WEAK_FIELDS, not_finite
from omsys.model.errors import Issue
from omsys.model.weak_forms import NORMAL, TEST, UNKNOWN, FormNode, parse_integrand

if TYPE_CHECKING:
    from omsys.adapters.fenicsx.solver import Solver

SINGULAR = 1e-6
"""The relative residual a direct solve may leave. One of a system with a solution leaves about
1e-12; a system without one, or with many, leaves much more, or no finite numbers."""


def to_form(
    node: FormNode, names: dict[str, Any], functions: dict[str, Callable[[Any], Any]]
) -> Any:
    """Translate a checked integrand into UFL.

    Operations on numbers alone are computed here. Raises ValueError or ArithmeticError where
    one has no real value.
    """
    if node.op == "number":
        return node.value
    if node.op == "name":
        return names[node.name]
    parts = [to_form(part, names, functions) for part in node.parts]
    if node.op == "negate":
        return -parts[0]
    if node.op == "grad":
        return ufl.grad(parts[0])
    if node.op == "dot":
        return ufl.dot(*parts)
    if node.op == "vector":
        return ufl.as_vector(parts)
    if node.op in functions:
        (argument,) = parts
        if isinstance(argument, float):
            return float(abs(argument) if node.op == "abs" else getattr(math, node.op)(argument))
        return functions[node.op](argument)
    left, right = parts
    if node.op == "*" and 0.0 in [p for p in parts if isinstance(p, float)]:
        # dolfinx would make no entries for it, and could not tell why there are none
        return ufl.zero(*(p.ufl_shape for p in parts if not isinstance(p, float)))
    if node.op == "^":
        power = left**right
        if isinstance(power, complex):
            raise ValueError("a power without a real value")
        return power
    return {
        "+": lambda: left + right,
        "-": lambda: left - right,
        "*": lambda: left * right,
        "/": lambda: left / right,
    }[node.op]()


def form_of(solver: Solver, u: Any, v: Any, functions: dict[str, Callable[[Any], Any]]) -> Any:
    """Return the sum of the integrals, with ``u`` the unknown and ``v`` the test function."""
    weak = solver.problem.weak
    assert weak is not None
    x = [solver.x[i] if i < solver.problem.dimension else 0.0 for i in range(3)]
    names = {**weak.coefficients, "pi": math.pi, **dict(zip("xyz", x, strict=True))}
    names |= {UNKNOWN: u, TEST: v, NORMAL: ufl.FacetNormal(solver.mesh)}
    total: Any = None
    for integral in weak.integrals:
        node = parse_integrand(
            integral.integrand, list(weak.coefficients), boundary=integral.boundary
        )
        try:
            integrand = to_form(node, names, functions)
        except (ArithmeticError, ValueError):
            raise CaseIssue(not_finite(f"{integral.pointer}/integrand", "the integrand")) from None
        if isinstance(integrand, float | ufl.constantvalue.Zero):
            continue
        part = integrand * (solver.ds(integral.tag) if integral.boundary else solver.dx)
        total = part if total is None else total + part
    return total


def solve_weak(solver: Solver, functions: dict[str, Callable[[Any], Any]]) -> None:
    """Solve the form and write the unknown; Newton's iteration where it is not linear."""
    problem = solver.problem
    weak = problem.weak
    assert weak is not None
    (field,) = WEAK_FIELDS
    start = time.perf_counter()
    output = solver.directory / f"{field}.vtkhdf"
    vtkhdf.write_mesh(str(output), solver.mesh)
    u, v = ufl.TrialFunction(solver.V), ufl.TestFunction(solver.V)
    uh = fem.Function(solver.V)
    bcs = _conditions(solver)
    if problem.nonlinear is None:
        form = form_of(solver, u, v, functions)
        if form is None or len(form.arguments()) < 2:
            raise CaseIssue(_not_one(solver, "every term with `u` is zero"))
        linear = solver.linear_problem(form, uh, bcs)
        linear.solve()
        direct = problem.linear.method == "direct"
        if direct and linear.solver.getConvergedReason() <= 0:
            raise CaseIssue(_not_one(solver, "the direct solver could not solve it"))
        solver.check(linear, field, None)
        _one_solution(solver)
    else:
        if weak.initial_guess is not None:
            _set(solver, weak.initial_guess, f"{problem.physics}/initial_guess", uh)
        form = form_of(solver, uh, v, functions)
        if form is None or ufl.algorithms.expand_derivatives(ufl.derivative(form, uh, u)).empty():
            raise CaseIssue(_not_one(solver, "every term with `u` is zero"))
        newton = solver.newton(form, uh, bcs)
        newton.solve()
        solver.check(newton, field, None)
    solver.write(output, uh, 0.0)
    solver.timings["solve"] = time.perf_counter() - start


def _set(solver: Solver, value: Any, pointer: str, into: fem.Function) -> None:
    """Interpolate a value of the unknown, which may be of any sign."""
    expression = solver.value(value, solver.zero, pointer)
    if isinstance(expression, float):
        into.x.array[:] = expression
        return
    points = solver.V.element.interpolation_points
    into.interpolate(fem.Expression(expression, points, comm=solver.mesh.comm))


def _conditions(solver: Solver) -> list[fem.DirichletBC]:
    """Return the prescribed values of the unknown."""
    weak = solver.problem.weak
    assert weak is not None
    found = []
    for condition in weak.conditions:
        facets = solver.facet_tags.find(condition.tag)
        dofs = fem.locate_dofs_topological(solver.V, solver.mesh.topology.dim - 1, facets)
        target = fem.Function(solver.V)
        pointer = f"{condition.pointer}/value"
        _set(solver, condition.value, pointer, target)
        solver.require_finite(target.x.array[dofs], pointer, "the value at a mesh node")
        bc = fem.dirichletbc(target, dofs)
        solver.fixed[id(bc)] = (bc, condition.pointer, None)
        found.append(bc)
    return found


def _one_solution(solver: Solver) -> None:
    """Stop where a direct solve did not solve its system: the form has no single solution."""
    left = solver.convergence[-1].residual
    if solver.problem.linear.method == "direct" and (left is None or left > SINGULAR):
        size = f"{left if left is not None else math.nan:.3g}"
        raise CaseIssue(_not_one(solver, f"a direct solve left a relative residual of {size}"))


def _not_one(solver: Solver, why: str) -> Issue:
    return Issue(
        "backend.not_well_posed",
        f"{solver.problem.physics}/integrals",
        f"the system of the weak form has no single solution: {why}",
        fix="check that the integrals and the conditions determine `u`, and that every integrand "
        "is a finite number everywhere",
    )
