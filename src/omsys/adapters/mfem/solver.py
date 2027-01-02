"""The MFEM solver process: reads the native case, solves it, writes VTKHDF results.

Run as ``python -m omsys.adapters.mfem.solver DIRECTORY`` in the ``mfem``
environment, on one process (ADR 0026). It writes into DIRECTORY the same files as
the FEniCSx solver (ADR 0057, ADR 0069, ADR 0070):

- for heat conduction, ``temperature.vtkhdf``;
- for linear elasticity, ``displacement.vtkhdf``, ``stress.vtkhdf`` and
  ``von_mises_stress.vtkhdf``, the displacement with three components and the
  stress as a 3-by-3 tensor;
- ``results.json`` and ``diagnostics.json``.

Each field is at the mesh nodes. Only steady problems: transient heat conduction is
not in this backend's manifest.
"""

from __future__ import annotations

import dataclasses
import math
import sys
import time
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import mfem.ser as mfem
import numpy as np
import scipy.sparse
import scipy.sparse.linalg

from omsys.adapters.mfem.problem import MfemProblem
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
    Axis,
    Domain,
    ElasticConstants,
    Table,
    Value,
    boundary_not_in_mesh,
    elastic_constants,
    not_finite,
    property_issue,
)
from omsys.adapters.native.translate import unheld_axes
from omsys.adapters.native.vtkhdf import write_field
from omsys.model.errors import Issue
from omsys.model.expressions import evaluate
from omsys.pipeline.interfaces import ConvergenceRecord, EngineMessage, Reaction

VTK_LAGRANGE = {mfem.Geometry.TRIANGLE: 69, mfem.Geometry.TETRAHEDRON: 71}
GEOMETRY_NAMES = {
    mfem.Geometry.POINT: "point",
    mfem.Geometry.SEGMENT: "segment",
    mfem.Geometry.TRIANGLE: "triangle",
    mfem.Geometry.SQUARE: "quadrilateral",
    mfem.Geometry.TETRAHEDRON: "tetrahedron",
    mfem.Geometry.CUBE: "hexahedron",
    mfem.Geometry.PRISM: "prism",
    mfem.Geometry.PYRAMID: "pyramid",
}
"""VTK's Lagrange cell types, as dolfinx writes them; their order-2 nodes follow the
vertices edge by edge."""
TETRAHEDRON_EDGES = [0, 1, 2, 3, 4, 7, 5, 6, 8, 9]
"""VTK's node order of an order-2 tetrahedron, in MFEM's: MFEM numbers the edges
01, 02, 03, 12, 13, 23; VTK 01, 12, 02, 03, 13, 23."""

Point = Callable[[float, float, float], float]


def point_function(value: Value, pointer: str) -> Point:
    """Return a value in SI as a function of a point, with t = 0 (steady).

    The function stops the run where the value is not finite; ``pointer`` names the
    value in the case.
    """
    if isinstance(value, float):
        constant = value
        return lambda x, y, z: constant
    tree, scale, offset = value.tree, value.scale, value.offset

    def at(x: float, y: float, z: float) -> float:
        try:
            found = scale * evaluate(tree, x=x, y=y, z=z) + offset
        except (ArithmeticError, ValueError):  # 1/0, sqrt(-1), (-1)^0.5
            found = math.nan
        if not math.isfinite(found):
            raise CaseIssue(not_finite(pointer, f"the value at ({x:g}, {y:g}, {z:g}) m"))
        return found

    return at


def scaled(function: Point, factor: float) -> Point:
    """Return ``function`` times ``factor``."""
    return lambda x, y, z: factor * function(x, y, z)


class PointCoefficient(mfem.PyCoefficient):  # type: ignore[misc]
    """A scalar coefficient evaluated at each quadrature point, from an expression tree."""

    def __init__(self, function: Point) -> None:
        """Evaluate ``function``; nothing is evaluated as code."""
        super().__init__()
        self.function = function

    def EvalValue(self, x: Any) -> float:
        """Return the value at ``x``."""
        return self.function(*_xyz(x))


class VectorPointCoefficient(mfem.VectorPyCoefficient):  # type: ignore[misc]
    """A vector coefficient whose components are evaluated at each quadrature point."""

    def __init__(self, functions: list[Point]) -> None:
        """One function per component."""
        super().__init__(len(functions))
        self.functions = functions

    def EvalValue(self, x: Any) -> list[float]:
        """Return the vector at ``x``."""
        point = _xyz(x)
        return [f(*point) for f in self.functions]


class StressCoefficient(mfem.PyCoefficientBase):  # type: ignore[misc]
    """One entry of the 3-by-3 stress, or the von Mises stress, of a displacement.

    Evaluated from the displacement's gradient at each quadrature point, the same
    quantity the FEniCSx backend projects (ADR 0069).
    """

    def __init__(self, solver: Solver, u: Any, entry: tuple[int, int] | None) -> None:
        """``entry`` is the row and column, or None for the von Mises stress."""
        super().__init__(0)
        self.solver, self.u, self.entry = solver, u, entry
        dimension = solver.dimension
        self.gradient = mfem.DenseMatrix(dimension, dimension)

    def Eval(self, T: Any, ip: Any) -> float:
        """Return the entry at the integration point ``ip`` of the element ``T``."""
        key = (T.ElementNo, ip.x, ip.y, ip.z)
        sigma = self.solver.stresses.get(key)
        if sigma is None:  # computed once per point, for all ten projected quantities
            T.SetIntPoint(ip)
            self.u.GetVectorGradient(T, self.gradient)
            warmer = self.solver.warmer
            sigma = self.solver.stress(
                self.gradient.GetDataArray().copy(),
                self.solver.hooke[T.Attribute].at(T, ip),
                0.0 if warmer is None else warmer.Eval(T, ip),
            )
            self.solver.stresses[key] = sigma
        if self.entry is not None:
            return float(sigma[self.entry])
        deviator = sigma - np.trace(sigma) / 3 * np.eye(3)
        return math.sqrt(1.5 * float(np.sum(deviator * deviator)))


class Hooke:
    """The constants of Hooke's law on one domain, as coefficients and at single points."""

    def __init__(
        self, solver: Solver, constants: Callable[[float, float, float], Any], constant: bool
    ) -> None:
        """``constants`` gives them at a point; ``constant`` says they are the same at all."""
        self.solver, self.constants = solver, constants
        self.everywhere = constants(0.0, 0.0, 0.0) if constant else None
        self.varying: dict[str, Any] = {}

    def coefficient(self, name: str) -> Any:
        """Return one of the constants as a coefficient."""
        if self.everywhere is not None:
            return self.solver.constant(getattr(self.everywhere, name))
        if name not in self.varying:
            self.varying[name] = self.solver.keep_alive(
                PointCoefficient(lambda x, y, z: float(getattr(self.constants(x, y, z), name)))
            )
        return self.varying[name]

    def at(self, T: Any, ip: Any) -> ElasticConstants:
        """Return the constants at an integration point of the element ``T``."""
        if self.everywhere is not None:
            return cast("ElasticConstants", self.everywhere)
        names = [f.name for f in dataclasses.fields(ElasticConstants)]
        return ElasticConstants(**{name: self.coefficient(name).Eval(T, ip) for name in names})


def _xyz(x: Any) -> tuple[float, float, float]:
    """Return a point of a 2D or 3D mesh with three coordinates."""
    point = [float(v) for v in x] + [0.0, 0.0]
    return point[0], point[1], point[2]


STRESS_ENTRIES = tuple((i, j) for i in range(3) for j in range(3))
"""The stress entries projected, each a system on the scalar space; in 2D too (ADR 0066)."""


class Solver:
    """Steady heat conduction or static linear elasticity with Lagrange elements."""

    def __init__(self, directory: Path) -> None:
        """Read the native case in ``directory`` and its mesh."""
        self.directory = directory
        text = (directory / "problem.json").read_text("utf-8")
        self.problem = MfemProblem.model_validate_json(text)
        self.mesh = mfem.Mesh(str(directory / self.problem.mesh), 1, 1)
        self.dimension = self.mesh.Dimension()
        geometries = {self.mesh.GetElementGeometry(e) for e in range(self.mesh.GetNE())}
        if not geometries <= set(VTK_LAGRANGE):
            raise CaseIssue(
                Issue(
                    "mfem.unsupported_element",
                    "/mesh",
                    "the MFEM backend solves on triangles and tetrahedra only",
                    found=", ".join(
                        sorted(
                            GEOMETRY_NAMES.get(g, str(g)) for g in geometries - set(VTK_LAGRANGE)
                        )
                    ),
                )
            )
        nodes = self.mesh.GetNodes()
        self.degree = 1 if nodes is None else nodes.FESpace().GetMaxElementOrder()
        if self.degree > 2:  # MFEM's nodes and VTK's differ from order 3 on
            raise CaseIssue(
                Issue(
                    "mfem.unsupported_element",
                    "/mesh",
                    "the MFEM backend solves on elements of order 1 or 2; the mesh has order "
                    f"{self.degree}",
                    found=f"order {self.degree}",
                )
            )
        present = set(self.mesh.bdr_attributes.ToList())
        for condition in self.problem.boundary_conditions:
            if condition.tag not in present:
                raise CaseIssue(boundary_not_in_mesh(condition))
        self.collection = mfem.H1_FECollection(self.degree, self.dimension)
        self.scalar = mfem.FiniteElementSpace(self.mesh, self.collection)
        self.points = self.dof_coordinates()
        self.convergence: list[ConvergenceRecord] = []
        self.timings: dict[str, float] = {}
        self.dofs: dict[str, int] = {}
        self.reactions: list[Reaction] = []
        self.stresses: dict[tuple[int, float, float, float], np.ndarray] = {}
        self.keep: list[Any] = []  # MFEM holds pointers to these: keep them alive
        size = self.mesh.attributes.Max()
        self.domain = self.marker(size, [domain.tag for domain in self.problem.domains])
        """Every domain of the physics."""
        self.parts = [(d, self.marker(size, [d.tag])) for d in self.problem.domains]
        """Each domain, with the marker of it alone (ADR 0111)."""

    # --- mesh helpers -----------------------------------------------------------------------

    def dof_coordinates(self) -> np.ndarray:
        """Return the coordinates of the scalar space's nodes, three per node."""
        coordinates = np.zeros((self.scalar.GetNDofs(), 3))
        for axis in range(self.dimension):
            function = mfem.GridFunction(self.scalar)
            function.ProjectCoefficient(PointCoefficient(_coordinate(axis)))
            coordinates[:, axis] = function.GetDataArray()
        return coordinates

    def marker(self, size: int, tags: list[int]) -> Any:
        """Return an MFEM marker array: 1 at each of ``tags``, counted from 1."""
        marker = mfem.intArray([0] * size)
        for tag in tags:
            marker[tag - 1] = 1
        self.keep.append(marker)
        return marker

    def boundary(self, tag: int) -> Any:
        """Return the boundary marker of one physical-group tag."""
        return self.marker(self.mesh.bdr_attributes.Max(), [tag])

    def essential(self, space: Any, tag: int, component: int = -1) -> np.ndarray:
        """Return the dofs of ``space`` on the boundary ``tag``, of one component or all."""
        dofs = mfem.intArray()
        space.GetEssentialTrueDofs(self.boundary(tag), dofs, component)
        return np.array(dofs.ToList(), dtype=np.int64)

    # --- linear algebra ---------------------------------------------------------------------

    def record(self, system: str, iterations: int, residual: float, size: int) -> None:
        """Record a solve's iterations, true relative residual and unknowns (ADR 0076)."""
        self.dofs[system] = size
        self.convergence.append(
            ConvergenceRecord(
                iteration=iterations,
                residual=residual if math.isfinite(residual) else None,
                time=None,
                system=system,
            )
        )

    def solve_system(
        self,
        a: Any,
        b: Any,
        x: Any,
        fixed: list[tuple[str, int | None, np.ndarray]],
        system: str,
        width: int = 1,
    ) -> None:
        """Solve a(x, v) = b(v) with x fixed at the dofs of ``fixed``; write into ``x``.

        ``fixed`` holds each condition's pointer, axis and dofs. ``width`` is the number
        of components of the field, for the reactions.
        """
        essential = _union([dofs for _, _, dofs in fixed])
        a.Finalize(0)  # keep zeros: elimination needs a structurally symmetric matrix
        whole = _scipy(a.SpMat())  # before the fixed values are eliminated
        load = b.GetDataArray().copy()
        dofs = mfem.intArray(essential.tolist())
        A, X, B = mfem.SparseMatrix(), mfem.Vector(), mfem.Vector()
        a.FormLinearSystem(dofs, x, b, A, X, B)
        linear = self.problem.linear
        start = time.perf_counter()
        if linear.method == "direct":
            matrix = _scipy(A)
            rhs = B.GetDataArray().copy()
            solution = scipy.sparse.linalg.spsolve(matrix.tocsc(), rhs)
            X.Assign(solution)
            iterations, converged = 1, bool(np.all(np.isfinite(solution)))
            failure = "the direct solve gave non-finite values: the matrix is singular"
        else:
            cg = mfem.CGSolver()
            cg.SetRelTol(linear.relative_tolerance)
            cg.SetAbsTol(0.0)
            cg.SetMaxIter(linear.max_iterations)
            cg.SetPrintLevel(0)
            cg.SetOperator(A)
            preconditioner = {
                "jacobi": lambda: mfem.DSmoother(A),
                "ilu": lambda: mfem.BlockILU(A, 1),
                "none": lambda: None,
            }[linear.preconditioner or "jacobi"]()
            if preconditioner is not None:
                cg.SetPreconditioner(preconditioner)
            cg.Mult(B, X)
            iterations, converged = cg.GetNumIterations(), bool(cg.GetConverged())
            matrix, rhs, solution = _scipy(A), B.GetDataArray().copy(), X.GetDataArray().copy()
            failure = f"the linear solver stopped without converging after {iterations} iterations"
        self.timings["linear_solve"] = self.timings.get("linear_solve", 0.0) + (
            time.perf_counter() - start
        )
        self.record(system, max(iterations, 1), _relative(matrix, solution, rhs), matrix.shape[0])
        if not converged:
            raise CaseIssue(
                Issue(
                    "backend.solver_failed",
                    "/solver/linear",
                    failure,
                    found=str(iterations),
                )
            )
        a.RecoverFEMSolution(X, b, x)
        self.require_finite(x.GetDataArray(), self.problem.physics, "the solution")
        self.react(system, whole @ x.GetDataArray() - load, fixed, width)

    def react(
        self,
        system: str,
        residual: np.ndarray,
        fixed: list[tuple[str, int | None, np.ndarray]],
        width: int,
    ) -> None:
        """Record what each fixed condition supplies: the residual at its dofs (ADR 0077).

        Each dof counts once, for the first condition that fixes it.
        """
        taken = np.zeros(residual.shape[0], dtype=bool)
        totals: dict[str, list[float]] = {}
        for pointer, axis, dofs in fixed:
            mine = dofs[~taken[dofs]]
            taken[mine] = True
            values = totals.setdefault(pointer, [0.0] * width)
            values[axis or 0] += float(np.sum(residual[mine]))
        self.reactions += [
            Reaction(condition=pointer, system=system, time=None, values=values)
            for pointer, values in totals.items()
        ]

    def require_finite(self, values: np.ndarray, pointer: str, what: str) -> None:
        """Stop when ``values`` holds a NaN or infinite number."""
        if not np.all(np.isfinite(values)):
            raise CaseIssue(not_finite(pointer, what))

    # --- heat conduction --------------------------------------------------------------------

    def unknowns(self) -> dict[str, int]:
        """Return the unknowns of each system a solve sets up (ADR 0078).

        Every field uses the scalar space or copies of it: the displacement one per
        axis, the stress one per entry it projects.
        """
        n = int(self.scalar.GetVSize())
        if self.problem.elasticity is None:
            return {HEAT_FIELDS[0]: n}
        issue = unheld_axes(self.problem)  # refused as the solve would refuse it
        if issue is not None:
            raise CaseIssue(issue)
        return {
            ELASTICITY_FIELDS[0]: self.dimension * n,
            ELASTICITY_FIELDS[1]: len(STRESS_ENTRIES) * n,
            ELASTICITY_FIELDS[2]: n,
        }

    def solve(self) -> list[str]:
        """Solve, writing the result files; return the fields written."""
        if self.problem.elasticity is not None:
            self.solve_elasticity()
            return list(ELASTICITY_FIELDS)
        self.solve_heat()
        return list(HEAT_FIELDS)

    def solve_heat(self) -> None:
        """Solve steady heat conduction: -div(k grad T) = Q, with the case's conditions."""
        p = self.problem
        start = time.perf_counter()
        a = mfem.BilinearForm(self.scalar)
        for domain, where in self.parts:
            conductivity = self.property("heat_transfer", domain, "conductivity")
            k = self.scalar_coefficient(conductivity, f"{domain.material}/conductivity")
            a.AddDomainIntegrator(mfem.DiffusionIntegrator(k), where)
        b = mfem.LinearForm(self.scalar)
        (block,) = p.blocks
        if block.source is not None:
            source = self.scalar_coefficient(block.source, f"{p.physics}/source")
            b.AddDomainIntegrator(mfem.DomainLFIntegrator(source), self.domain)
        T = mfem.GridFunction(self.scalar)
        T.Assign(0.0)
        values = T.GetDataArray()
        fixed: list[tuple[str, int | None, np.ndarray]] = []
        for condition in p.conditions:
            if condition.type == "temperature":
                assert condition.value is not None
                dofs = self.essential(self.scalar, condition.tag)
                values[dofs] = self.temperature(condition.value, dofs, f"{condition.pointer}/value")
                fixed.append((condition.pointer, None, dofs))
            elif condition.type == "heat_flux":
                assert condition.value is not None
                b.AddBoundaryIntegrator(
                    mfem.BoundaryLFIntegrator(
                        self.scalar_coefficient(condition.value, f"{condition.pointer}/value")
                    ),
                    self.boundary(condition.tag),
                )
            else:  # convection: h (T_ambient - T) into the domain
                assert condition.coefficient is not None and condition.ambient is not None
                h = condition.coefficient
                dofs = self.essential(self.scalar, condition.tag)
                pointer = f"{condition.pointer}/ambient"
                self.temperature(condition.ambient, dofs, pointer)
                ambient = scaled(point_function(condition.ambient, pointer), h)
                a.AddBoundaryIntegrator(
                    mfem.BoundaryMassIntegrator(self.constant(h)), self.boundary(condition.tag)
                )
                b.AddBoundaryIntegrator(
                    mfem.BoundaryLFIntegrator(self.keep_alive(PointCoefficient(ambient))),
                    self.boundary(condition.tag),
                )
        a.Assemble()
        b.Assemble()
        self.solve_system(a, b, T, fixed, HEAT_FIELDS[0])
        self.timings["solve"] = time.perf_counter() - start
        self.write(HEAT_FIELDS[0], T.GetDataArray().reshape(-1, 1))

    # --- linear elasticity ------------------------------------------------------------------

    def solve_elasticity(self) -> None:
        """Solve static linear elasticity and write displacement, stress and von Mises stress.

        The same equations, material law and stress projection as the FEniCSx backend
        (ADR 0069): sigma = lambda tr(eps) I + 2 mu eps, with lambda replaced by
        2 lambda mu / (lambda + 2 mu) in plane stress, less the stress of the strain that a
        temperature causes by itself (ADR 0108).
        """
        elasticity = self.problem.elasticity
        assert elasticity is not None
        # validation requires `plane` exactly on a 2D mesh (ADR 0066)
        assert (self.dimension == 2) == (elasticity.plane is not None)
        issue = unheld_axes(self.problem)
        if issue is not None:
            raise CaseIssue(issue)
        start = time.perf_counter()
        self.warmer: Any = None
        pointer = f"{self.problem.physics}/temperature"
        if elasticity.temperature_file is not None:
            computed = read_nodal(elasticity.temperature_file, HEAT_FIELDS[0], self.points, pointer)
            above = mfem.GridFunction(self.scalar)
            above.Assign(computed - elasticity.reference_temperature)
            self.keep_alive(above)
            self.warmer = self.keep_alive(mfem.GridFunctionCoefficient(above))
        elif elasticity.temperature is not None:
            at = point_function(elasticity.temperature, pointer)
            reference = elasticity.reference_temperature
            everywhere = np.arange(self.scalar.GetNDofs())
            self.temperature(elasticity.temperature, everywhere, pointer)
            self.warmer = self.keep_alive(PointCoefficient(lambda x, y, z: at(x, y, z) - reference))
        self.plane_strain = elasticity.plane == "strain"

        space = mfem.FiniteElementSpace(
            self.mesh, self.collection, self.dimension, mfem.Ordering.byNODES
        )
        a = mfem.BilinearForm(space)
        self.hooke = {domain.tag: self.elastic(domain) for domain in self.problem.domains}
        for domain, where in self.parts:
            of = self.hooke[domain.tag]
            a.AddDomainIntegrator(
                mfem.ElasticityIntegrator(of.coefficient("in_plane"), of.coefficient("mu")), where
            )
        b = mfem.LinearForm(space)
        if elasticity.body_force:
            b.AddDomainIntegrator(
                mfem.VectorDomainLFIntegrator(
                    self.vector_coefficient(
                        elasticity.body_force, f"{self.problem.physics}/body_force"
                    )
                ),
                self.domain,
            )
        if self.warmer is not None:  # the integral of thermal * (T - T_ref) * div v
            # the integrator takes a matrix, row by row: that of a pressure is diagonal
            for domain, where in self.parts:
                push = self.keep_alive(mfem.VectorArrayCoefficient(self.dimension**2))
                factor = self.hooke[domain.tag].coefficient("thermal")
                pushing = self.keep_alive(mfem.ProductCoefficient(factor, self.warmer))
                for i in range(self.dimension**2):
                    diagonal = i % (self.dimension + 1) == 0
                    push.Set(i, pushing if diagonal else self.constant(0.0), False)
                b.AddDomainIntegrator(mfem.VectorDomainLFGradIntegrator(push), where)
        u = mfem.GridFunction(space)
        u.Assign(0.0)
        values = u.GetDataArray()
        nodes = self.scalar.GetNDofs()
        fixed: list[tuple[str, int | None, np.ndarray]] = []
        for condition in elasticity.conditions:
            if condition.type == "displacement":
                for axis, value in condition.components.items():
                    component = "xyz".index(axis)
                    dofs = self.essential(space, condition.tag, component)
                    values[dofs] = self.at_nodes(
                        value, dofs - component * nodes, f"{condition.pointer}/{axis}"
                    )
                    fixed.append((condition.pointer, component, dofs))
            elif condition.type == "traction":
                b.AddBoundaryIntegrator(
                    mfem.VectorBoundaryLFIntegrator(
                        self.vector_coefficient(condition.components, f"{condition.pointer}/value")
                    ),
                    self.boundary(condition.tag),
                )
            else:  # a pressure pushes against the outward normal: traction -p n
                assert condition.pressure is not None
                pressure = point_function(condition.pressure, f"{condition.pointer}/value")
                pushing = scaled(pressure, -1.0)
                b.AddBoundaryIntegrator(
                    mfem.VectorBoundaryFluxLFIntegrator(self.keep_alive(PointCoefficient(pushing))),
                    self.boundary(condition.tag),
                )
        a.Assemble()
        b.Assemble()
        self.solve_system(a, b, u, fixed, ELASTICITY_FIELDS[0], width=self.dimension)
        self.timings["solve"] = time.perf_counter() - start

        start = time.perf_counter()
        entries: list[tuple[int, int] | None] = list(STRESS_ENTRIES)
        stress, von_mises = self.project([StressCoefficient(self, u, e) for e in [*entries, None]])
        self.timings["stress"] = time.perf_counter() - start
        displacement = values.reshape(self.dimension, nodes).T
        self.write("displacement", np.hstack([displacement, np.zeros((nodes, 3 - self.dimension))]))
        self.write("stress", stress)
        self.write("von_mises_stress", von_mises)

    def elastic(self, domain: Domain) -> Hooke:
        """Return Hooke's law on a domain."""
        elasticity = self.problem.elasticity
        assert elasticity is not None
        parts: list[Point] = []
        constant = True
        for name in ("youngs_modulus", "poisson_ratio", "thermal_expansion"):
            given: Value = 0.0  # no thermal expansion is asked for
            if name in domain.properties:
                given = self.property("linear_elasticity", domain, name)
            constant = constant and isinstance(given, float)
            parts.append(point_function(given, f"{domain.material}/{name}"))

        def constants(x: float, y: float, z: float) -> ElasticConstants:
            E, nu, expansion = (part(x, y, z) for part in parts)
            return elastic_constants(E, nu, expansion, elasticity.plane)

        return Hooke(self, constants, constant)

    def stress(
        self, gradient: np.ndarray, constants: ElasticConstants, warmer: float = 0.0
    ) -> np.ndarray:
        """Return the 3-by-3 stress of a displacement gradient; sigma_zz as in ADR 0066.

        ``warmer`` is how far the temperature is above the reference (ADR 0108).
        """
        strain = (gradient + gradient.T) / 2
        sigma = np.zeros((3, 3))
        d = self.dimension
        direct = constants.in_plane * np.trace(strain) - constants.thermal * warmer
        sigma[:d, :d] = direct * np.eye(d) + 2 * constants.mu * strain
        if d == 2 and self.plane_strain:
            sigma[2, 2] = constants.lam * np.trace(strain) - constants.thermal_zz * warmer
        return sigma

    def project(self, coefficients: list[Any]) -> tuple[np.ndarray, np.ndarray]:
        """Project each coefficient in L2 onto the scalar space; the last is returned apart."""
        m = mfem.BilinearForm(self.scalar)
        m.AddDomainIntegrator(mfem.MassIntegrator(), self.domain)
        m.Assemble()
        m.Finalize()
        mass = _scipy(m.SpMat()).tocsc()
        factor = scipy.sparse.linalg.factorized(mass)
        columns, residuals = [], []
        for coefficient in coefficients:
            b = mfem.LinearForm(self.scalar)
            b.AddDomainIntegrator(mfem.DomainLFIntegrator(coefficient), self.domain)
            b.Assemble()
            rhs = b.GetDataArray().copy()
            columns.append(factor(rhs))
            residuals.append(_relative(mass, columns[-1], rhs))
        # One system per field, as FEniCSx solves it: the stress's components, then von Mises.
        n = mass.shape[0]
        self.record(ELASTICITY_FIELDS[1], 1, _norm_of(residuals[:-1]), n * (len(columns) - 1))
        self.record(ELASTICITY_FIELDS[2], 1, residuals[-1], n)
        projected = np.column_stack(columns)
        self.require_finite(projected, self.problem.physics, "the projected stress")
        return projected[:, :-1], projected[:, -1:]

    # --- coefficients -----------------------------------------------------------------------

    def keep_alive(self, item: Any) -> Any:
        """Return ``item``, kept alive as long as the solver: MFEM does not own it."""
        self.keep.append(item)
        return item

    def constant(self, value: float) -> Any:
        """Return a constant coefficient."""
        return self.keep_alive(mfem.ConstantCoefficient(value))

    def property(self, physics: str, domain: Domain, name: str) -> Value:
        """Return a property of a domain's material; stop where its values there are wrong."""
        given = domain.properties[name]
        assert not isinstance(given, Table), "the manifest refuses it"
        if isinstance(given, float):
            return given
        pointer = f"{domain.material}/{name}"
        elements = [e for e in range(self.mesh.GetNE()) if self.mesh.GetAttribute(e) == domain.tag]
        nodes = sorted({n for e in elements for n in self.scalar.GetElementDofs(e)})
        found = self.at_nodes(given, np.array(nodes), pointer)
        issue = property_issue(physics, name, float(found.min()), float(found.max()), pointer)
        if issue is not None:
            raise CaseIssue(issue)
        return given

    def scalar_coefficient(self, value: Value, pointer: str) -> Any:
        """Return a value in SI as a coefficient."""
        if isinstance(value, float):
            return self.constant(value)
        return self.keep_alive(PointCoefficient(point_function(value, pointer)))

    def vector_coefficient(self, components: dict[Axis, Value], pointer: str) -> Any:
        """Return a vector of the mesh's dimension from components by axis; 0 where left out."""
        axes: tuple[Axis, ...] = ("x", "y", "z")
        functions = [
            point_function(components.get(axis, 0.0), f"{pointer}/{axis}")
            for axis in axes[: self.dimension]
        ]
        return self.keep_alive(VectorPointCoefficient(functions))

    def temperature(self, value: Value, nodes: np.ndarray, pointer: str) -> np.ndarray:
        """Return a temperature at ``nodes``; refuse one below absolute zero (ADR 0057)."""
        found = self.at_nodes(value, nodes, pointer)
        lowest = float(found.min()) if found.size else math.inf
        if lowest < 0:
            raise CaseIssue(
                Issue(
                    "units.below_absolute_zero",
                    pointer,
                    f"the temperature is {lowest:g} K at a mesh node, below absolute zero",
                    found=f"{lowest:g} K",
                )
            )
        return found

    def at_nodes(self, value: Value, nodes: np.ndarray, pointer: str) -> np.ndarray:
        """Return a value at scalar-space nodes, as Lagrange interpolation needs it."""
        function = point_function(value, pointer)
        return np.array([function(*self.points[n]) for n in nodes], dtype=float)

    # --- output -----------------------------------------------------------------------------

    def write(self, field: str, values: np.ndarray) -> None:
        """Write a field at the scalar space's nodes to ``<field>.vtkhdf``, as one step."""
        cells = []
        types = []
        for e in range(self.mesh.GetNE()):
            dofs = list(self.scalar.GetElementDofs(e))
            geometry = self.mesh.GetElementGeometry(e)
            if geometry == mfem.Geometry.TETRAHEDRON and len(dofs) == 10:
                dofs = [dofs[i] for i in TETRAHEDRON_EDGES]
            cells.append(dofs)
            types.append(VTK_LAGRANGE[geometry])
        write_field(self.directory, field, self.points, cells, types, values)


def _coordinate(axis: int) -> Point:
    """Return the function giving one coordinate of a point."""
    return lambda x, y, z: (x, y, z)[axis]


def _scipy(matrix: Any) -> scipy.sparse.csr_matrix:
    """Return an MFEM sparse matrix as SciPy's, copying its arrays."""
    return scipy.sparse.csr_matrix(
        (
            matrix.GetDataArray().copy(),
            matrix.GetJArray().copy(),
            matrix.GetIArray().copy(),
        ),
        shape=(matrix.Height(), matrix.Width()),
    )


def _union(arrays: list[np.ndarray]) -> np.ndarray:
    """Return the sorted, distinct dofs of ``arrays``."""
    return np.unique(np.concatenate(arrays)) if arrays else np.zeros(0, dtype=np.int64)


def main(argv: list[str]) -> int:
    """Run the solver on the native case in ``argv[0]``; return the exit status.

    With ``--count``, set up each system, report its unknowns and solve nothing.
    """
    directory = Path(argv[0])
    counting = "--count" in argv[1:]
    issues: list[Issue] = []
    solver: Solver | None = None
    fields: list[str] = []
    status = 0
    try:
        solver = Solver(directory)
        if counting:
            solver.dofs = solver.unknowns()
        else:
            fields = solver.solve()
    except CaseIssue as err:
        issues.append(err.issue)
        status = CASE_ISSUE_EXIT
    except Exception:
        traceback.print_exc()
        return 1
    if status == 0 and not counting:
        write_results(directory, fields)
    write_diagnostics(
        directory,
        issues=issues,
        convergence=solver.convergence if solver else [],
        timings=solver.timings if solver else {},
        messages=[EngineMessage(severity="info", text="ran on 1 process")] if solver else [],
        dofs=solver.dofs if solver else {},
        reactions=solver.reactions if solver else [],
        counted=counting,
    )
    return status


def _relative(matrix: Any, solution: np.ndarray, rhs: np.ndarray) -> float:
    """Return ``‖b - A x‖ / ‖b‖``, or ``‖b - A x‖`` when ``b`` is zero (ADR 0076)."""
    with np.errstate(all="ignore"):
        rest = float(np.linalg.norm(rhs - matrix @ solution))
    scale = float(np.linalg.norm(rhs))
    return rest / scale if scale > 0 else rest


def _norm_of(relatives: list[float]) -> float:
    """Return the largest of several relative residuals: the worst column of a system."""
    return max(relatives) if relatives else 0.0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
