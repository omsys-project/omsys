"""Checks after the solve: the solver converged, and the solution keeps its balance (ADR 0077).

The convergence check reads the diagnostics the backend reported: every linear solve
converged, and its true relative residual is small; or, from a segregated solver, that the
residual of the nonlinear equations is (ADR 0084). The balance check adds up what
flows into the body, the conserved quantity named by the physics' catalog entry:
energy for heat transfer, force for linear elasticity. The loads of the case are
integrated by omsys on the cells of the run's mesh; what a fixed boundary condition
supplies is the reaction the backend computed from its own system. A solution that
satisfies its discrete equations balances to round-off and the quadrature of loads
that are not polynomials, so a larger imbalance is a wrong result.

Every check ends ``passed``, ``failed`` or ``not_checked``, with the reason. A check
that fails is an error of the run; one that cannot be made is a warning.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from omsys.model.catalog import CATALOG_KEY, catalog_entries
from omsys.model.domains import domains_of
from omsys.model.errors import ErrorCode, Issue, register

from ..interfaces import SICase
from . import flow_balance
from .elements import BY_NODES
from .fields import QUADRATURE, ReaderUnavailable, evaluate_array, modules, property_at, rule, shape
from .query import FieldOf, QueryError, Read, Region, _times, fields_of, read, region_of

RESIDUAL = 1e-6
"""The largest true relative residual of a linear solve that passes, unless the case
asks an iterative solver for less (ADR 0077). The largest nonlinear residual too, unless
the case gives the nonlinear iteration a looser tolerance (ADR 0084)."""

LOOSER = 100.0
"""An iterative solve passes with a true residual up to this many times the relative
tolerance the case gives it, which bounds the preconditioned residual only."""

TOLERANCE = 1e-4
"""The largest relative imbalance that passes: the imbalance over the sum of the sizes
of the terms."""

COARSE_RULE = 1
"""The index of the rule a load given by an expression is integrated with a second
time, of degree 3, to see how much its integral depends on the rule."""

MARGIN = 10.0
"""A term's quadrature allowance is this many times the difference between its integral
with omsys's rule and with COARSE_RULE. For smooth loads on straight triangles, the
degree-2 rule an engine may use errs by 0.6 to 1 times that difference (ADR 0077)."""

ROUNDOFF = 1e-13
"""The imbalance also holds the round-off of the solve, which grows with the number of
unknowns N. It is allowed up to this times N times the body's own scale: its stiffness
times the largest value of its field, times its size in 3D, such as k max|T| for heat
in 2D. The largest measured on fixed temperatures up to 1.2 million unknowns, on both
engines, is 2.5e-16 N k max|T| (ADR 0077).

An iterative solve stops at a residual far above round-off, which the imbalance holds
too. Where the solve of the field records a larger true relative residual, the same
bound with that residual in this one's place is allowed as well, but only while it is
at most TOLERANCE of the terms. Beyond that the check cannot tell a wrong result from
the residual: a balance off by more than a direct solve's allowance but within that
bound as well is not checked, and one off by more than both fails (ADR 0080)."""

PRIMARY = {
    "heat_transfer": "temperature",
    "linear_elasticity": "displacement",
    "hyperelasticity": "displacement",
    "plasticity": "displacement",
}
"""The field each balance is computed from."""

STIFFNESS = {
    "heat_transfer": "conductivity",
    "linear_elasticity": "youngs_modulus",
    "hyperelasticity": "youngs_modulus",
    "plasticity": "youngs_modulus",
}
"""The material property that turns the field into what the balance adds up."""


@dataclass
class Term:
    """What one load, condition or the storage adds to the body."""

    term: str
    values: list[float]
    condition: str | None = None
    """JSON pointer to the load or condition in the case."""
    quadrature: float = 0.0
    """How much the integral depends on the quadrature rule (Balance.term); 0 for a
    reaction, which the backend reports."""

    def to_dict(self) -> dict[str, Any]:
        """Return the term as run.json records it."""
        return {
            "term": self.term,
            "condition": self.condition,
            "values": self.values,
            "quadrature": self.quadrature,
        }


@dataclass
class Check:
    """The outcome of one check, as run.json records it."""

    check: str
    status: str
    reason: str
    physics: str | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Return the check as run.json records it."""
        return {
            "check": self.check,
            "physics": self.physics,
            "status": self.status,
            "reason": self.reason,
            **self.details,
        }


class NotChecked(Exception):
    """The check cannot be made; the message says why."""


# --- convergence -------------------------------------------------------------------------


def applied(record: dict[str, Any], key: str) -> dict[str, Any] | None:
    """Return a setting the backend applied, as the run records it, or None.

    The checks judge the solve that ran: a setting omsys chose (ADR 0080) is not in the
    case, and the backend's record is where it is (ADR 0077).
    """
    settings = (record.get("backend") or {}).get("settings") or {}
    found = settings.get(key)
    return found if isinstance(found, dict) else None


def convergence(si: SICase, record: dict[str, Any]) -> Check:
    """Check that every solve converged with a small residual, of the kind it reports."""
    diagnostics = record.get("diagnostics")
    if diagnostics is None:
        return Check("convergence", "not_checked", "the backend reported no diagnostics")
    bound = RESIDUAL
    linear = applied(record, "linear_solver")
    if linear is None and si.case.solver and si.case.solver.linear:  # not recorded: the case
        linear = si.case.solver.linear.model_dump(mode="json")
    if linear is not None and linear.get("method") == "iterative":
        tolerance = linear.get("relative_tolerance")
        if isinstance(tolerance, int | float) and tolerance > 0:
            bound = max(RESIDUAL, LOOSER * float(tolerance))
    bounds = {"linear": bound, "nonlinear": RESIDUAL}
    tolerance = (applied(record, "nonlinear_solver") or {}).get("relative_tolerance")
    if isinstance(tolerance, int | float):  # the residual itself is held to it
        bounds["nonlinear"] = max(RESIDUAL, float(tolerance))
    records = diagnostics.get("convergence") or []
    details: dict[str, Any] = {"bound": bound, "solves": len(records), "worst": None}
    if diagnostics.get("converged") is False:
        return Check(
            "convergence",
            "failed",
            "the backend reported a solve that did not converge",
            None,
            details,
        )
    if not records:
        return Check("convergence", "not_checked", "the backend reported no solves", None, details)
    worst = None
    for record in records:
        residual = record.get("residual")
        bound = bounds[record.get("measure", "linear")]
        if residual is None or not math.isfinite(residual):
            details.update(worst=record, bound=bound)
            return Check(
                "convergence",
                "failed",
                f"a solve of {record.get('system') or 'the system'} has no finite residual",
                None,
                details,
            )
        if worst is None or residual / bound > worst["residual"] / details["bound"]:
            worst = record
            details.update(worst=record, bound=bound)
    assert worst is not None
    bound = details["bound"]
    nonlinear = worst.get("measure") == "nonlinear"
    residual_of = "nonlinear residual" if nonlinear else "true relative residual"
    what = worst.get("system") or "the system"
    if worst["residual"] > bound:
        return Check(
            "convergence",
            "failed",
            f"the {residual_of} of {what}, {worst['residual']:.3g}, is above {bound:g}",
            None,
            details,
        )
    return Check(
        "convergence",
        "passed",
        (
            f"{len(records)} solves converged"
            if diagnostics.get("converged")
            else f"the backend does not say whether its {len(records)} solves converged"
        )
        + f"; the largest {residual_of} is {worst['residual']:.3g}, of {what}",
        None,
        details,
    )


# --- balance -----------------------------------------------------------------------------


@dataclass
class Points:
    """Quadrature points of a set of cells or facets, with what lives there."""

    x: Any
    """cells x q x 3"""
    weights: Any
    """cells x q: quadrature weight times the measure's density."""
    shapes: list[tuple[Any, Any]]
    """Per kind of cell: its nodes and its shape functions at the points, to interpolate."""
    normals: Any | None = None
    """cells x q x 3, unit and outward, for facets."""

    def interpolate(self, values: Any) -> Any:
        """Return result values (points x components) at the points: cells x q x components."""
        np, _ = modules()
        return np.concatenate(
            [np.einsum("qn,cnk->cqk", n, values[nodes]) for nodes, n in self.shapes]
        )

    def integrate(self, integrand: Any) -> list[float]:
        """Integrate values at the points: cells x q, or cells x q x components."""
        np, _ = modules()
        if integrand.ndim == 2:
            return [float(np.sum(self.weights * integrand))]
        return [float(s) for s in np.einsum("cq,cqk->k", self.weights, integrand)]


@dataclass
class Balance:
    """What a balance needs: the case, the results, and the mesh's regions."""

    directory: Path
    si: SICase
    case: dict[str, Any]
    record: dict[str, Any]
    reactions: dict[str, dict[str, Any]]
    last: Read
    cache: dict[Any, Points] = field(default_factory=dict)
    regions: dict[str, Region] = field(default_factory=dict)
    facets: dict[frozenset[int], Any] | None = None

    # values of the case

    def value(self, pointer: str, raw: Any, x: Any, t: float) -> Any:
        """Return a scalar of the case, in SI, at the points ``x``."""
        np, _ = modules()
        if raw is None:
            return np.zeros(x.shape[:-1])
        if isinstance(raw, int | float):
            return np.full(x.shape[:-1], float(raw))
        conversion = self.si.expressions.get(pointer)
        if conversion is None:
            raise NotChecked(f"the value at {pointer} is neither a number nor an expression")
        flat = x.reshape(-1, 3)
        result = conversion.scale * evaluate_array(conversion.tree, flat, t) + conversion.offset
        values = np.asarray(result, dtype=float).reshape(x.shape[:-1])
        if not np.all(np.isfinite(values)):
            raise NotChecked(f"the expression at {pointer} is not a finite number everywhere")
        return values

    def property(self, material: str, name: str, x: Any, temperature: Any) -> Any:
        """Return a material property in SI at the points ``x`` and their temperatures."""
        found = property_at(
            self.si, material, name, x.reshape(-1, 3), temperature.reshape(-1)
        ).reshape(x.shape[:-1])
        if not modules()[0].all(modules()[0].isfinite(found)):
            raise NotChecked(f"the {name} of {material!r} is not a finite number everywhere")
        return found

    # where to integrate

    def region(self, name: str) -> Region:
        """Return a region of the mesh, read once."""
        if name not in self.regions:
            self.regions[name] = region_of(self.directory, self.record, self.last, name)
        return self.regions[name]

    def points(self, name: str, normals: bool = False, index: int = QUADRATURE) -> Points:
        """Return the points of the rule of an ``index`` on a region, with outward normals."""
        key = (name, index, normals)
        if key in self.cache:
            return self.cache[key]
        np, _ = modules()
        region = self.region(name)
        d = region.dimension
        xs, ws, ns, shapes = [], [], [], []
        for nodes in region.blocks:
            if nodes.shape[0] == 0:
                continue
            at, weights = rule(d, nodes.shape[1], index)
            n, dn = shape(d, nodes.shape[1], at)
            x = self.last.points[nodes]
            jacobian = np.einsum("qnd,cnk->cqkd", dn, x)
            metric = np.einsum("cqkd,cqke->cqde", jacobian, jacobian)
            density = np.sqrt(np.abs(np.linalg.det(metric)))
            xs.append(np.einsum("qn,cnk->cqk", n, x))
            ws.append(density * weights[None, :])
            shapes.append((nodes, n))
            if normals:
                ns.append(self.outward(nodes, jacobian, d))
        if not xs:
            raise NotChecked(f"the region {name!r} has no cells in the result")
        found = Points(
            np.concatenate(xs),
            np.concatenate(ws),
            shapes,
            np.concatenate(ns) if normals else None,
        )
        self.cache[key] = found
        return found

    def outward(self, nodes: Any, jacobian: Any, d: int) -> Any:
        """Return the unit normals of facets at their quadrature points, pointing out."""
        np, _ = modules()
        if d == 1:
            tangent = jacobian[:, :, :, 0]
            normal = np.stack(
                [tangent[..., 1], -tangent[..., 0], np.zeros(tangent.shape[:-1])], axis=-1
            )
        elif d == 2:
            normal = np.cross(jacobian[:, :, :, 0], jacobian[:, :, :, 1])
        else:
            raise NotChecked("normals are taken on lines and surfaces only")
        normal = normal / np.linalg.norm(normal, axis=-1, keepdims=True)
        centres = self.owners()
        corners = nodes[:, : BY_NODES[(d, nodes.shape[1])].corners]
        middle = self.last.points[corners].mean(axis=1)
        inside = []
        for row in corners.tolist():
            owner = centres.get(frozenset(row))
            if owner is None:
                raise NotChecked("a boundary facet is not a facet of any cell of the result")
            inside.append(owner)
        away = middle - np.asarray(inside)
        sign = np.sign(np.einsum("ck,ck->c", normal.mean(axis=1), away))
        return normal * sign[:, None, None]

    def owners(self) -> dict[frozenset[int], Any]:
        """Map the corners of each facet of the mesh to the centre of a cell it bounds."""
        if self.facets is None:
            found: dict[frozenset[int], Any] = {}
            for cells in self.last.cells:
                corners = cells.nodes[:, : cells.kind.corners]
                centres = self.last.points[corners].mean(axis=1)
                for row, centre in zip(corners.tolist(), centres, strict=True):
                    for facet in cells.kind.facets:
                        found.setdefault(frozenset(row[i] for i in facet), centre)
            self.facets = found
        return self.facets

    def term(
        self,
        term: str,
        condition: str | None,
        region: str,
        integrand: Callable[[Points], Any],
        normals: bool = False,
        load: Callable[[Points], Any] | None = None,
    ) -> Term:
        """Integrate ``integrand`` over a region; give the term its quadrature allowance.

        ``load`` is the part of the integrand given by expressions, which an engine
        integrates with a rule of its own: it is integrated with omsys's rule and with
        COARSE_RULE, and MARGIN times the size of their difference is the term's
        ``quadrature``. The rest is a polynomial that every engine integrates exactly.
        """
        fine = self.points(region, normals)
        values = fine.integrate(integrand(fine))
        spread = 0.0
        if load is not None:
            coarse = self.points(region, normals, index=COARSE_RULE)
            exact = fine.integrate(load(fine))
            rough = coarse.integrate(load(coarse))
            spread = MARGIN * _norm([a - b for a, b in zip(exact, rough, strict=True)])
        return Term(term, values, condition, spread)

    def expression(self, *pointers: str) -> bool:
        """Whether any of these values of the case is an expression."""
        return any(p in self.si.expressions for p in pointers)

    def reaction(self, pointer: str, width: int) -> list[float]:
        """Return what the condition at ``pointer`` supplies, from the backend."""
        found = self.reactions.get(pointer)
        if found is None:
            raise NotChecked(f"the backend reported no reaction for the condition at {pointer}")
        values = [float(v) for v in found["values"]][:width]
        if not all(math.isfinite(v) for v in values):
            raise NotChecked(f"the reaction of the condition at {pointer} is not a finite number")
        return values + [0.0] * (width - len(values))


def _together(parts: list[Term]) -> Term:
    """Return the integral over several domains as one term."""
    return Term(
        parts[0].term,
        _sum([p.values for p in parts]),
        parts[0].condition,
        math.fsum(p.quadrature for p in parts),
    )


def last_steps(b: Balance, field_of: FieldOf) -> FieldOf:
    """Return a field with its last time steps, which the results may leave out (ADR 0120)."""
    folder = (b.record.get("diagnostics") or {}).get("last_steps")
    if folder is None:
        return field_of
    return replace(field_of, file=b.directory / folder / f"{field_of.name}.vtkhdf")


def _mean(new: Term, old: Term) -> Term:
    """Return the mean of a term at the two ends of a time step."""
    return Term(
        new.term,
        [0.5 * (p + q) for p, q in zip(new.values, old.values, strict=True)],
        new.condition,
        0.5 * (new.quadrature + old.quadrature),
    )


def _sum(terms: list[list[float]]) -> list[float]:
    return [math.fsum(column) for column in zip(*terms, strict=True)]


def _norm(values: list[float]) -> float:
    return math.sqrt(math.fsum(v * v for v in values))


def heat(b: Balance, name: str, block: dict[str, Any], field_of: FieldOf) -> list[Term]:
    """Return the terms of the energy balance, in W (W/m in 2D)."""
    pointer = f"/physics/{name}"
    time = (b.case.get("solver") or {}).get("time")

    def supplies(values: Any, t: float) -> list[Term]:
        terms = []
        if block.get("source") is not None:
            at = f"{pointer}/source"

            def source(w: Points) -> Any:
                return b.value(at, block["source"], w.x, t)

            load = source if b.expression(at) else None
            terms.append(
                _together([b.term("source", at, d, source, load=load) for d in domains_of(block)])
            )
        for index, condition in enumerate(block.get("boundary_conditions") or []):
            at = f"{pointer}/boundary_conditions/{index}"
            kind = condition["type"]
            if kind == "heat_flux":

                def flux(w: Points, at: str = at, c: dict[str, Any] = condition) -> Any:
                    return b.value(f"{at}/value", c["value"], w.x, t)

                load = flux if b.expression(f"{at}/value") else None
                terms.append(b.term("heat_flux", at, condition["boundary"], flux, load=load))
            elif kind == "convection":

                def ambient(w: Points, at: str = at, c: dict[str, Any] = condition) -> Any:
                    h = b.value(f"{at}/coefficient", c["coefficient"], w.x, t)
                    return h * b.value(f"{at}/ambient", c["ambient"], w.x, t)

                def exchange(w: Points, at: str = at, c: dict[str, Any] = condition) -> Any:
                    h = b.value(f"{at}/coefficient", c["coefficient"], w.x, t)
                    return ambient(w, at, c) - h * w.interpolate(values)[:, :, 0]

                load = ambient if b.expression(f"{at}/ambient") else None
                terms.append(b.term("convection", at, condition["boundary"], exchange, load=load))
        return terms

    def fixed() -> list[Term]:
        return [
            Term(
                "fixed",
                b.reaction(f"{pointer}/boundary_conditions/{i}", 1),
                f"{pointer}/boundary_conditions/{i}",
            )
            for i, c in enumerate(block.get("boundary_conditions") or [])
            if c["type"] == "temperature"
        ] + interface()

    def interface() -> list[Term]:
        """Return what comes from the other solver of a coupled run, as the backend used it."""
        part = b.si.coupling
        if part is None or not part.takes:
            return []
        return [Term("interface", b.reaction(part.pointer, 1), part.pointer)]

    if time is None:
        return [*supplies(b.last.values, 0.0), *fixed()]

    scheme = (applied(b.record, "time") or {}).get("scheme") or time.get("scheme", "implicit_euler")
    field_of = last_steps(b, field_of)
    times = _times(field_of.file)
    if len(times) < 2:
        raise NotChecked("the result has fewer than two steps")
    t_new, t_old = times[-1], times[-2]
    dt = t_new - t_old
    old = read(field_of, t_old).values
    new = b.last.values
    if scheme == "bdf2" and len(times) >= 3:
        older = read(field_of, times[-3]).values
        rate = (3 * new - 4 * old + older) / (2 * dt)
    else:
        rate = (new - old) / dt
    if scheme == "crank_nicolson":
        terms = [
            _mean(n, o) for n, o in zip(supplies(new, t_new), supplies(old, t_old), strict=True)
        ]
    else:
        terms = supplies(new, t_new)
    # Where the specific heat depends on the temperature: that of the new time, or of the
    # middle of the step for Crank-Nicolson, as the solver states it (ADR 0110).
    at = 0.5 * (new + old) if scheme == "crank_nicolson" else new
    capacity = ("density", "specific_heat")

    stored = []
    for region, material in domains_of(block).items():

        def storage(w: Points, material: str = material) -> Any:
            found = -w.interpolate(rate)[:, :, 0]
            here = w.interpolate(at)[:, :, 0]
            for prop in capacity:
                found = found * b.property(material, prop, w.x, here)
            return found

        varies = any(b.si.property_form(material, p) != "constant" for p in capacity)
        stored.append(b.term("storage", None, region, storage, load=storage if varies else None))
    return [*terms, *fixed(), _together(stored)]


def elasticity(b: Balance, name: str, block: dict[str, Any], field_of: FieldOf) -> list[Term]:
    """Return the terms of the force balance, per axis, in N (N/m in 2D)."""
    np, _ = modules()
    del field_of
    pointer = f"/physics/{name}"
    width = b.last.dimension
    axes = "xyz"[:width]

    def vector(at: str, raw: dict[str, Any], t: float) -> Callable[[Points], Any]:
        def values(w: Points) -> Any:
            return np.stack(
                [b.value(f"{at}/{axis}", raw.get(axis), w.x, t) for axis in axes], axis=-1
            )

        return values

    def given(at: str) -> bool:
        return b.expression(*(f"{at}/{axis}" for axis in axes))

    def pressure(at: str, condition: dict[str, Any], t: float) -> Term:
        """Return the force of a pressure, on the deformed body where the physics follows it."""
        region = condition["boundary"]
        body = b
        if block["type"] == "hyperelasticity":
            moved = b.last.points + b.last.values[:, :3]
            b.region(region)  # found on the undeformed body
            body = replace(b, last=replace(b.last, points=moved), cache={}, facets=None)

        def push(index: int) -> Callable[[Points], Any]:
            def values(w: Points) -> Any:
                # the same points before the deformation, where the case gives the pressure
                p = b.value(f"{at}/value", condition["value"], b.points(region, True, index).x, t)
                assert w.normals is not None
                return -p[:, :, None] * w.normals[:, :, :width]

            return values

        fine = body.points(region, True)
        found, spread = fine.integrate(push(QUADRATURE)(fine)), 0.0
        if b.expression(f"{at}/value"):
            coarse = body.points(region, True, COARSE_RULE)
            rough = coarse.integrate(push(COARSE_RULE)(coarse))
            spread = MARGIN * _norm([x - y for x, y in zip(found, rough, strict=True)])
        return Term("pressure", found, at, spread)

    def loads(t: float) -> list[Term]:
        terms = []
        if block.get("body_force") is not None:
            at = f"{pointer}/body_force"
            force = vector(at, block["body_force"], t)
            load = force if given(at) else None
            terms.append(
                _together(
                    [b.term("body_force", at, d, force, load=load) for d in domains_of(block)]
                )
            )
        for index, condition in enumerate(block.get("boundary_conditions") or []):
            at = f"{pointer}/boundary_conditions/{index}"
            kind = condition["type"]
            if kind == "traction":
                traction = vector(f"{at}/value", condition["value"], t)
                load = traction if given(f"{at}/value") else None
                terms.append(b.term("traction", at, condition["boundary"], traction, load=load))
            elif kind == "pressure":
                terms.append(pressure(at, condition, t))
        return terms

    def supports() -> list[Term]:
        conditions = enumerate(block.get("boundary_conditions") or [])
        held = [f"{pointer}/boundary_conditions/{i}" for i, c in conditions if c["type"] in HELD]
        found = [Term("support", b.reaction(at, width), at) for at in held]
        part = b.si.coupling
        if part is not None and part.takes:  # the force of the flow, as the backend used it
            found.append(Term("interface", b.reaction(part.pointer, width), part.pointer))
        return found

    def in_order(terms: list[Term]) -> list[Term]:
        """Return the terms as the case lists their conditions, after the body force."""
        count = len(block.get("boundary_conditions") or [])
        places = {f"{pointer}/boundary_conditions/{i}": i for i in range(count)}
        return sorted(terms, key=lambda t: places.get(t.condition or "", -1))

    if (b.case.get("solver") or {}).get("time") is None:
        return in_order([*loads(0.0), *supports()])
    if block["type"] == "plasticity":  # in equilibrium at every step (ADR 0122)
        return in_order([*loads(b.last.time or 0.0), *supports()])

    velocity = fields_of(b.directory, b.record).get("velocity")
    if velocity is None:
        raise NotChecked("the run has no velocity result")
    scheme = (applied(b.record, "time") or {}).get("scheme")
    velocity = last_steps(b, velocity)
    times = _times(velocity.file)
    if scheme is None or len(times) < 2:
        raise NotChecked("the result has fewer than two steps, or its scheme is not recorded")
    t_new, t_old = times[-1], times[-2]
    new, old = (read(velocity, t).values for t in (t_new, t_old))
    speeding = (new - old) / (t_new - t_old)
    if scheme == "bdf2" and len(times) >= 3:
        older = read(velocity, times[-3]).values
        speeding = (3 * new - 4 * old + older) / (2 * (t_new - t_old))
    terms = loads(t_new)
    if scheme == "crank_nicolson":
        terms = [_mean(n, o) for n, o in zip(terms, loads(t_old), strict=True)]
    parts = []
    for region, material in domains_of(block).items():

        def inertia(w: Points, material: str = material) -> Any:
            density = b.property(material, "density", w.x, w.x[:, :, 0])
            return -density[:, :, None] * w.interpolate(speeding)[:, :, :width]

        varies = b.si.property_form(material, "density") != "constant"
        parts.append(b.term("inertia", None, region, inertia, load=inertia if varies else None))
    return [*in_order([*terms, *supports()]), _together(parts)]


HELD = ("displacement", "symmetry")
"""The conditions whose force on the body the backend reports."""


BALANCES: dict[str, Callable[[Balance, str, dict[str, Any], FieldOf], list[Term]]] = {
    "heat_transfer": heat,
    "linear_elasticity": elasticity,
    "hyperelasticity": elasticity,
    "plasticity": elasticity,
}


FLOWS = ("incompressible_flow", "thermal_flow")
"""The entries whose balances follow from the results alone (ADR 0114)."""


def flow_balances(
    directory: Path,
    si: SICase,
    record: dict[str, Any],
    name: str,
    block: dict[str, Any],
    case: dict[str, Any],
) -> list[Check]:
    """Check what a flow block conserves, each quantity on its own (ADR 0114)."""
    entry = catalog_entries()[block["type"]][CATALOG_KEY]
    laws = {law["name"]: law for law in entry["balances"]}
    try:
        fields = fields_of(directory, record)
        if "velocity" not in fields:
            raise NotChecked("the run has no velocity result")
        last = read(fields["velocity"], None)
        found = flow_balance.flow(
            Balance(directory, si, case, record, {}, last), name, block, fields
        )
    except NotChecked as err:
        return [Check("balance", "not_checked", str(err), name)]
    except (QueryError, ReaderUnavailable) as err:
        return [Check("balance", "not_checked", err.issue.message, name)]
    checks = []
    for law in found:
        quantity, terms, scale = law.quantity, law.terms, law.scale
        unit = laws[quantity]["unit"] + ("/m" if last.dimension == 2 else "")
        details: dict[str, Any] = {
            "quantity": quantity,
            "unit": unit,
            "tolerance": flow_balance.TOLERANCE,
        }
        broken = [t.term for t in terms if not all(math.isfinite(v) for v in t.values)]
        if broken:
            reason = f"the {quantity} balance has terms that are not finite numbers: "
            checks.append(Check("balance", "failed", reason + ", ".join(broken), name, details))
            continue
        imbalance = _sum([t.values for t in terms])
        size = _norm(imbalance)
        relative = size / scale if scale > 0 else 0.0
        allowed = flow_balance.TOLERANCE * scale + law.roundoff
        details |= {
            "time": last.time if (case.get("solver") or {}).get("time") else None,
            "terms": [t.to_dict() for t in terms],
            "imbalance": imbalance,
            "scale": scale,
            "relative": relative,
            "roundoff": law.roundoff,
            "residual": 0.0,
            "allowed": allowed,
            "mesh_error": law.mesh,
        }
        status = "passed"
        if size > allowed:
            status = "failed" if size > allowed + law.mesh else "not_checked"
            reason = (
                f"the {quantity} balance of the results is off by {size:.3g} {unit}, "
                f"{relative:.3g} of its terms; at most {allowed:.3g} passes, and the mesh may "
                f"account for {law.mesh:.3g} more: "
            ) + (
                "the results do not solve this case, or the time step is far too long"
                if status == "failed"
                else "it is too coarse to tell whether the results are right; refine it"
            )
        else:
            reason = (
                f"the {quantity} balance of the results closes: the imbalance is {size:.3g} "
                f"{unit}, {relative:.3g} of its terms; up to {allowed:.3g} passes"
            )
        checks.append(Check("balance", status, reason, name, details))
    return checks


def balance(
    directory: Path,
    si: SICase,
    record: dict[str, Any],
    blocks: dict[str, dict[str, Any]],
    case: dict[str, Any],
) -> Check:
    """Check the balance of one physics block, or of those solved as one system (ADR 0124)."""
    name = next(iter(blocks)) if len(blocks) == 1 else None
    kind = next(iter(blocks.values()))["type"]
    entry = catalog_entries().get(kind, {}).get(CATALOG_KEY, {})
    law = entry.get("balance")
    if law is None or kind not in BALANCES:
        why = (
            "omsys does not know what an equation of the user's own conserves"
            if kind == "weak_form"
            else f"omsys has no balance for {kind}"
        )
        return Check("balance", "not_checked", why, name)
    unit = law["unit"]
    details: dict[str, Any] = {"quantity": law["name"], "unit": unit, "tolerance": TOLERANCE}
    if sum(1 for b in case["physics"].values() if b["type"] == kind) > len(blocks):
        return Check(
            "balance",
            "not_checked",
            f"the case has more than one {kind} block, and their results share a field",
            name,
            details,
        )
    try:
        fields = fields_of(directory, record)
        if PRIMARY[kind] not in fields:
            raise NotChecked(f"the run has no {PRIMARY[kind]} result")
        field_of = fields[PRIMARY[kind]]
        last = read(field_of, None)
        reactions = {
            r["condition"]: r for r in (record.get("diagnostics") or {}).get("reactions") or []
        }
        b = Balance(directory, si, case, record, reactions, last)
        terms = [t for n, block in blocks.items() for t in BALANCES[kind](b, n, block, field_of)]
        domains = {d: m for block in blocks.values() for d, m in domains_of(block).items()}
        roundoff, residual, left = _roundoff(b, last, domains, kind, record)
    except NotChecked as err:
        return Check("balance", "not_checked", str(err), name, details)
    except (QueryError, ReaderUnavailable) as err:
        return Check("balance", "not_checked", err.issue.message, name, details)
    if last.dimension == 2:
        details["unit"] = f"{unit}/m"
    width = 1 if kind == "heat_transfer" else last.dimension
    if not terms:
        terms = [Term("none", [0.0] * width)]
    broken = [t.term for t in terms if not all(math.isfinite(v) for v in t.values)]
    if broken:  # run.json holds numbers only, so the terms are left out
        return Check(
            "balance",
            "failed",
            f"the {law['name']} balance has terms that are not finite numbers: "
            + ", ".join(broken),
            name,
            details,
        )
    imbalance = _sum([t.values for t in terms])
    scale = math.fsum(_norm(t.values) for t in terms)
    size = _norm(imbalance)
    relative = size / scale if scale > 0 else 0.0  # the imbalance is at most the scale
    allowed = TOLERANCE * scale + math.fsum(t.quadrature for t in terms) + roundoff
    judged = residual <= TOLERANCE * scale  # else the residual would hide a wrong result
    if judged:
        allowed += residual
    details |= {
        "time": last.time if (case.get("solver") or {}).get("time") else None,
        "terms": [t.to_dict() for t in terms],
        "imbalance": imbalance,
        "scale": scale,
        "relative": relative,
        "roundoff": roundoff,
        "residual": residual,
        "allowed": allowed,
    }
    if allowed < size <= allowed + residual and not judged:
        return Check(
            "balance",
            "not_checked",
            f"the {law['name']} balance is off by {size:.3g} {details['unit']}, more than "
            f"{allowed:.3g} for a direct solve, and the linear solve left a true relative "
            f"residual of {left:.3g}, which may account for up to {residual:.3g}: more than "
            f"{TOLERANCE:g} of its terms, so the check cannot tell a wrong result from the "
            "residual; solve directly, or ask for a smaller relative_tolerance",
            name,
            details,
        )
    if size > allowed:
        return Check(
            "balance",
            "failed",
            f"the {law['name']} balance is off by {size:.3g} {details['unit']}, "
            f"{relative:.3g} of its terms; at most {allowed:.3g} passes",
            name,
            details,
        )
    return Check(
        "balance",
        "passed",
        f"the {law['name']} balance closes: the imbalance is {size:.3g} {details['unit']}, "
        f"{relative:.3g} of its terms; up to {allowed:.3g} passes",
        name,
        details,
    )


def _roundoff(
    b: Balance, last: Read, domains: dict[str, str], kind: str, record: dict[str, Any]
) -> tuple[float, float, float]:
    """Return the round-off and the residual the imbalance may hold, and that residual.

    Both are bounds of ROUNDOFF's form; the second is zero for a solve whose true
    relative residual is at most ROUNDOFF.
    """
    np, _ = modules()
    if kind not in STIFFNESS:
        return 0.0, 0.0, 0.0
    # the largest on the mesh, where it varies
    largest_of = []
    for region, material in domains.items():
        nodes: Any = slice(None)
        if len(domains) > 1:
            nodes = np.unique(np.concatenate([c.ravel() for c in b.region(region).blocks]))
        here = last.values[nodes, 0] if kind == "heat_transfer" else None
        found = property_at(b.si, material, STIFFNESS[kind], last.points[nodes], here)
        largest_of.append(float(np.max(found)))
    stiffness = max(largest_of)
    diagnostics = record.get("diagnostics") or {}
    dofs = (diagnostics.get("dofs") or {}).get(PRIMARY[kind])
    unknowns = dofs if isinstance(dofs, int) and dofs > 0 else last.values.size
    size = float(np.linalg.norm(np.ptp(last.points, axis=0)))
    largest = float(np.max(np.linalg.norm(last.values, axis=1))) if last.values.size else 0.0
    residuals = [
        r["residual"]
        for r in diagnostics.get("convergence") or []
        if r.get("system") == PRIMARY[kind] and isinstance(r.get("residual"), int | float)
    ]
    body = unknowns * float(stiffness) * largest * size ** (last.dimension - 2)
    left = float(max([ROUNDOFF, *residuals]))  # the convergence check bounds it
    return ROUNDOFF * body, (left * body if left > ROUNDOFF else 0.0), left


# --- all of them ---------------------------------------------------------------------------


def post_solve(
    directory: Path, si: SICase, record: dict[str, Any]
) -> tuple[list[dict[str, Any]], list[Issue]]:
    """Run every check on a solved run; return what run.json records, and the issues.

    ``record`` holds at least the run's ``mesh``, ``results``, ``diagnostics`` and
    ``backend``, whose settings say how the solve ran.
    """
    case = si.model_dump(mode="json")["case"]
    checks = [convergence(si, record)]
    blocks = dict(sorted((case.get("physics") or {}).items()))
    if si.monolithic:
        checks.append(balance(directory, si, record, blocks, case))
        blocks = {}
    for name, block in blocks.items():
        if block["type"] in FLOWS:
            checks += flow_balances(directory, si, record, name, block, case)
        else:
            checks.append(balance(directory, si, record, {name: block}, case))
    issues = []
    for check in checks:
        pointer = f"/physics/{check.physics}" if check.physics else ""
        if check.status == "failed":
            code = "check.not_converged" if check.check == "convergence" else "check.balance_failed"
            issues.append(Issue(code, pointer, check.reason))
        elif check.status == "not_checked":
            issues.append(
                Issue("check.not_checked", pointer, f"no {check.check} check: {check.reason}")
            )
    return [c.to_dict() for c in checks], issues


register(
    ErrorCode(
        "check.not_converged",
        "error",
        "A linear solve did not converge, or its true residual is too large to trust.",
        "Use the direct solver, a stronger preconditioner, a tighter tolerance or more "
        "iterations; check that the case fixes the body so the system is not singular.",
    ),
    ErrorCode(
        "check.balance_failed",
        "error",
        "What flows into the body does not add up: the result does not satisfy its equations.",
        "Check the convergence of the run and the loads and conditions of the case, and in a "
        "flow the time step. If they are right, the backend's result is wrong: report it with "
        "the run directory.",
    ),
    ErrorCode(
        "check.not_checked",
        "warning",
        "A check after the solve could not be made; the reason says why.",
        "Nothing is known to be wrong with the result. Read the reason: a coarse mesh is to be "
        "refined, and results that could not be read need the verify extra.",
    ),
)
