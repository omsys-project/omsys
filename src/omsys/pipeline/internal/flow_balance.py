"""What a flow must balance: mass, momentum and, where it carries heat, energy (ADR 0114).

Every term is computed from the results and the case alone. Nothing comes from the engine
that made the results, so a wrong result does not pass because its engine agrees with itself.
The stress and the heat flow on a boundary follow from the slopes of the results in the cells
beside it, which are less accurate than the results: the balance closes to within the error
of the mesh, and TOLERANCE is wide for that reason.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from omsys.model.domains import domains_of

from .fields import QUADRATURE, modules, rule, shape
from .query import FieldOf, _times, read

if TYPE_CHECKING:
    from .checks import Balance, Points, Term

TOLERANCE = 0.05
"""The largest imbalance of a flow that passes, over the sum of the sizes of its terms
(ADR 0114)."""

ROUNDOFF = 1e-12
"""The imbalance allowed for round-off, over the largest size its terms could have."""


@dataclass
class Law:
    """What is conserved, its terms, what they are measured against, and the round-off."""

    quantity: str
    terms: list[Term]
    scale: float
    roundoff: float
    mesh: float = 0.0
    """How much of the imbalance the mesh may account for."""


@dataclass
class Weighed:
    """The terms of an equation, integrated with a weight over the domain."""

    sums: dict[str, list[float]]
    scale: float
    """The integral of the sizes of the terms, which do not cancel in it."""
    mesh: float
    """The same integral of what the mesh may have wrong in them."""

    @property
    def size(self) -> float:
        """Return the size of the sum of the terms."""
        return math.hypot(*(math.fsum(column) for column in zip(*self.sums.values(), strict=True)))

    def terms(self) -> list[Term]:
        """Return the terms as the run records them."""
        from .checks import Term

        return [Term(term, values) for term, values in self.sums.items()]


class _Flow:
    """The values of one flow block, and what crosses its boundaries."""

    def __init__(
        self, b: Balance, name: str, block: dict[str, Any], fields: dict[str, FieldOf]
    ) -> None:
        np, _ = modules()
        self.b, self.block, self.fields = b, block, fields
        self.pointer = f"/physics/{name}"
        self.moving = "mesh_displacement" in fields
        self.time = (b.case.get("solver") or {}).get("time")
        self.now = float(b.last.time) if self.time else 0.0
        self.width = b.last.dimension
        self.velocity = self.newest("velocity")
        self.conditions = list(enumerate(block.get("boundary_conditions") or []))
        ((self.domain, material),) = domains_of(block).items()
        at = np.zeros((1, 1, 3))
        self.properties = {
            p: float(b.property(material, p, at, np.zeros((1, 1)))[0, 0])
            for p in b.case["materials"][material]
            if b.si.property_form(material, p) == "constant"
        }
        if self.moving:  # the laws hold where the fluid is, not where the case draws it
            for region in (self.domain, *(c["boundary"] for _, c in self.sides())):
                b.region(region)  # found on the mesh as drawn
            points = b.last.points + self.newest("mesh_displacement")[:, :3]
            self.b = replace(b, last=replace(b.last, points=points), cache={}, facets=None)

    def newest(self, field: str) -> Any:
        from .checks import NotChecked

        if field not in self.fields:
            raise NotChecked(f"the run has no {field} result")
        return read(self.fields[field], None).values

    def sides(self) -> list[tuple[str, dict[str, Any]]]:
        """Return the conditions on the flow: every boundary has one.

        The boundary that a solid moves has that of the coupling.
        """
        kinds = ("velocity", "slip", "pressure")
        found = [
            (f"{self.pointer}/boundary_conditions/{i}", c)
            for i, c in self.conditions
            if c["type"] in kinds
        ]
        part = self.b.si.coupling
        if self.moving and part is not None:
            found.append((part.pointer, {"type": "moving", "boundary": part.interface}))
        return found

    def speed(self, at: str, condition: dict[str, Any]) -> Callable[[Points], Any]:
        """Return the velocity on a boundary: what the case prescribes, or the result."""
        np, _ = modules()
        if condition["type"] != "velocity":
            return lambda w: w.interpolate(self.velocity)[:, :, : self.width]
        given = condition["value"]
        return lambda w: np.stack(
            [
                self.b.value(f"{at}/value/{axis}", given.get(axis), w.x, self.now)
                for axis in "xyz"[: self.width]
            ],
            axis=-1,
        )

    def through(
        self, at: str, condition: dict[str, Any], density: float
    ) -> Callable[[Points], Any]:
        """Return the mass that flows in across a boundary, per area and time."""
        np, _ = modules()
        speed = self.speed(at, condition)

        def inflow(w: Points) -> Any:
            assert w.normals is not None
            normals = w.normals[:, :, : self.width]
            return -density * np.einsum("cqk,cqk->cq", speed(w), normals)

        return inflow

    def weights(self) -> list[Any]:
        """Return the weights, by node: all are 0 on the boundary, and at most 1 in size.

        The first grows with the distance from the boundary, along the edges of the mesh.
        The others are it times a coordinate from the middle, one per axis: what is as much
        too large on one side as it is too small on the other cancels in the first alone.
        """
        from .checks import NotChecked

        np, _ = modules()
        points = self.b.last.points[:, : self.width]
        seen: dict[frozenset[int], list[int]] = {}
        pairs = []
        for cells in self.b.last.cells:
            for row in cells.nodes[:, : cells.kind.corners].tolist():
                for facet in cells.kind.facets:
                    seen.setdefault(frozenset(row[i] for i in facet), []).append(1)
            count = cells.nodes.shape[1]
            pairs += [cells.nodes[:, [m, n]] for m in range(count) for n in range(count) if m != n]
        outer = np.unique([n for facet, cells in seen.items() if len(cells) == 1 for n in facet])
        ends = np.concatenate(pairs)
        lengths = np.linalg.norm(points[ends[:, 0]] - points[ends[:, 1]], axis=1)
        distance = np.full(len(points), np.inf)
        distance[outer] = 0.0
        while True:
            nearer = distance.copy()
            np.minimum.at(nearer, ends[:, 1], distance[ends[:, 0]] + lengths)
            if np.array_equal(nearer, distance):
                break
            distance = nearer
        largest = float(distance.max())
        if not 0 < largest < np.inf:
            raise NotChecked("the mesh has no node inside the domain to weigh the equations with")
        first = distance / largest
        centred = points - (points.min(axis=0) + points.max(axis=0)) / 2
        centred = centred / (np.abs(centred).max() or 1.0)
        return [first, *(first * centred[:, k] for k in range(self.width))]

    def inside(self) -> Iterator[tuple[Any, Any, Any, Any]]:
        """Yield, for each kind of cell, its nodes and the rule to integrate with.

        With them come the shape functions, points x nodes, their gradients, cells x points
        x nodes x axes, and the weights of the points, cells x points.
        """
        np, _ = modules()
        for cells in self.b.last.cells:
            nodes = cells.nodes
            if not len(nodes):
                continue
            at, weights = rule(self.width, nodes.shape[1], QUADRATURE)
            n, dn = shape(self.width, nodes.shape[1], at)
            x = self.b.last.points[nodes][:, :, : self.width]
            jacobian = np.einsum("qnd,cnk->cqkd", dn, x)
            slopes = np.einsum("qnd,cqdk->cqnk", dn, np.linalg.inv(jacobian))
            yield nodes, n, slopes, np.abs(np.linalg.det(jacobian)) * weights[None, :]

    def smoothed(self, values: Any) -> Any:
        """Return the gradient of a result at the nodes, the mean of that in the cells around.

        Nodes x components x axes. Its difference from the gradient in a cell says how large
        the error of that gradient is (Zienkiewicz and Zhu, 1987).
        """
        np, _ = modules()
        total = np.zeros((len(values), values.shape[1], self.width))
        share = np.zeros(len(values))
        for nodes, _, slopes, measure in self.inside():
            slope = np.einsum("cqni,cnk,cq->cki", slopes, values[nodes], measure)
            size = measure.sum(axis=1)
            for column in nodes.T:
                np.add.at(total, column, slope)
                np.add.at(share, column, size)
        return total / share[:, None, None]

    def weighted(
        self, parts: Callable[[Any, Any, Any, Any, Any], tuple[dict[str, Any], Any]]
    ) -> Weighed:
        """Integrate the parts of an equation with each weight; return the worst.

        ``parts`` takes a kind of cell's nodes, shape functions and gradients, and the
        weight and its gradient at the points, and returns the integrand of each term, cells
        x points x components, and of the error the mesh may have left in them.
        """
        np, _ = modules()
        kinds = list(self.inside())
        worst: Weighed | None = None
        for weight in self.weights():
            sums: dict[str, Any] = {}
            scale = mesh = 0.0
            for nodes, n, slopes, measure in kinds:
                here = np.einsum("qn,cn->cq", n, weight[nodes])
                steep = np.einsum("cqnk,cn->cqk", slopes, weight[nodes])
                found, error = parts(nodes, n, slopes, here, steep)
                mesh += float(np.sum(measure * np.linalg.norm(error, axis=-1)))
                for term, values in found.items():
                    sums[term] = sums.get(term, 0.0) + np.einsum("cq,cqk->k", measure, values)
                    scale += float(np.sum(measure * np.linalg.norm(values, axis=-1)))
            size = float(np.linalg.norm(sum(sums.values())))
            if worst is None or size * worst.scale > worst.size * scale:
                listed = {t: [float(v) for v in values] for t, values in sums.items()}
                worst = Weighed(listed, scale, mesh)
        assert worst is not None
        return worst

    def rate(self, field: str) -> Any:
        """Return the time derivative of a result at the last step, by the scheme's formula."""
        from .checks import NotChecked, applied

        assert self.time is not None
        times = _times(self.fields[field].file)
        if len(times) < 2:
            raise NotChecked(f"the {field} result has fewer than two steps")
        new, old = self.newest(field), read(self.fields[field], times[-2]).values
        step = times[-1] - times[-2]
        scheme = (applied(self.b.record, "time") or {}).get("scheme") or self.time.get("scheme")
        if scheme == "bdf2" and len(times) >= 3:
            older = read(self.fields[field], times[-3]).values
            return (3 * new - 4 * old + older) / (2 * step)
        return (new - old) / step

    def around(self) -> float:
        """Return the size of the whole boundary."""
        np, _ = modules()
        return float(
            sum(np.sum(self.b.points(c["boundary"], True).weights) for _, c in self.sides())
        )

    def mean(self, values: Any) -> float:
        """Return the mean of a scalar result over the domain."""
        np, _ = modules()
        points = self.b.points(self.domain)
        return float(points.integrate(points.interpolate(values))[0] / np.sum(points.weights))

    # --- the three laws -------------------------------------------------------------------

    def mass(self) -> Law:
        """Return what flows in through each boundary."""
        np, _ = modules()
        density = self.properties["density"]
        terms = []
        crossing = along = 0.0
        for at, c in self.sides():
            inflow = self.through(at, c, density)
            terms.append(self.b.term("inflow", at, c["boundary"], inflow, normals=True))
            if c["type"] == "slip":
                w = self.b.points(c["boundary"], True)
                speed = np.linalg.norm(w.interpolate(self.velocity), axis=2)
                along += density * float(np.sum(w.weights * speed))
            else:
                crossing += math.hypot(*terms[-1].values)
        fastest = float(np.max(np.linalg.norm(self.velocity, axis=1)))
        roundoff = ROUNDOFF * density * fastest * self.around()
        # With nothing but slip to flow past, what crosses is error alone, and no measure of
        # itself: it is held against what flows along.
        scale = math.fsum(math.hypot(*t.values) for t in terms) if crossing > roundoff else along
        return Law("mass", terms, scale, roundoff)

    def momentum(self) -> Law:
        """Return the terms of the momentum equation, weighted over the domain."""
        np, _ = modules()
        density, viscosity = self.properties["density"], self.properties["dynamic_viscosity"]
        speed = self.velocity[:, : self.width]
        smooth = self.smoothed(speed)
        pressure = self.newest("pressure")[:, 0]
        pressure = pressure - self.mean(pressure[:, None])  # a level of it pushes nowhere
        rate = self.rate("velocity")[:, : self.width] if self.time else None
        carrier = self.rate("mesh_displacement")[:, : self.width] if self.moving else None
        gravity = self.block.get("gravity")
        if gravity is not None:
            pull = np.array([gravity.get(a) or 0.0 for a in "xyz"[: self.width]])
            warm = self.newest("temperature")[:, 0] - self.block["reference_temperature"]
            lift = -density * self.properties["volumetric_expansion"]

        def parts(
            nodes: Any, n: Any, slopes: Any, here: Any, steep: Any
        ) -> tuple[dict[str, Any], Any]:
            u = np.einsum("qn,cnk->cqk", n, speed[nodes])
            slope = np.einsum("cqni,cnk->cqki", slopes, speed[nodes])
            along = np.einsum("cqk,cqk->cq", u, steep)[:, :, None]
            found = {
                "pressure": np.einsum("qn,cn->cq", n, pressure[nodes])[:, :, None] * steep,
                "viscous": -viscosity * np.einsum("cqki,cqi->cqk", slope, steep),
                "carried": density * u * along,
            }
            if gravity is not None:
                above = np.einsum("qn,cn->cq", n, warm[nodes])
                found["buoyancy"] = lift * (above * here)[:, :, None] * pull
            if rate is not None:
                change = np.einsum("qn,cnk->cqk", n, rate[nodes])
                if carrier is not None:  # the rate at a node is that of a place that moves
                    speeding = np.einsum("qn,cnk->cqk", n, carrier[nodes])
                    change = change - np.einsum("cqki,cqi->cqk", slope, speeding)
                found["storage"] = -density * change * here[:, :, None]
            error = np.einsum("qn,cnki->cqki", n, smooth[nodes]) - slope
            return found, viscosity * np.einsum("cqki,cqi->cqk", error, steep)

        found = self.weighted(parts)
        fastest = float(np.max(np.linalg.norm(speed, axis=1)))
        largest = fastest * (density * fastest + viscosity / self.size()) + float(np.ptp(pressure))
        roundoff = ROUNDOFF * largest * self.around()
        return Law("momentum", found.terms(), found.scale, roundoff, found.mesh)

    def energy(self) -> Law:
        """Return the terms of the heat equation, weighted over the domain."""
        np, _ = modules()
        temperature = self.newest("temperature")[:, 0]
        above = temperature - self.mean(temperature[:, None])  # a level of it goes nowhere
        smooth = self.smoothed(above[:, None])[:, 0]
        conductivity = self.properties["conductivity"]
        capacity = self.properties["density"] * self.properties["specific_heat"]
        rate = self.rate("temperature")[:, 0] if self.time else None

        def parts(
            nodes: Any, n: Any, slopes: Any, here: Any, steep: Any
        ) -> tuple[dict[str, Any], Any]:
            u = np.einsum("qn,cnk->cqk", n, self.velocity[nodes][:, :, : self.width])
            slope = np.einsum("cqni,cn->cqi", slopes, above[nodes])
            heat = np.einsum("qn,cn->cq", n, above[nodes])
            found = {
                "conducted": -conductivity * np.einsum("cqi,cqi->cq", slope, steep),
                "carried": capacity * heat * np.einsum("cqk,cqk->cq", u, steep),
            }
            if rate is not None:
                found["storage"] = -capacity * np.einsum("qn,cn->cq", n, rate[nodes]) * here
            error = np.einsum("qn,cni->cqi", n, smooth[nodes]) - slope
            left = conductivity * np.einsum("cqi,cqi->cq", error, steep)
            return {term: values[:, :, None] for term, values in found.items()}, left[:, :, None]

        found = self.weighted(parts)
        fastest = float(np.max(np.linalg.norm(self.velocity, axis=1)))
        largest = float(np.max(np.abs(temperature))) * (
            capacity * fastest + conductivity / self.size()
        )
        roundoff = ROUNDOFF * largest * self.around()
        return Law("energy", found.terms(), found.scale, roundoff, found.mesh)

    def size(self) -> float:
        """Return the size of the domain."""
        np, _ = modules()
        return float(np.linalg.norm(np.ptp(self.b.last.points, axis=0)))


def flow(b: Balance, name: str, block: dict[str, Any], fields: dict[str, FieldOf]) -> list[Law]:
    """Return the balances of a flow block, in the order of its catalog entry."""
    found = _Flow(b, name, block, fields)
    laws = [found.mass(), found.momentum()]
    return [*laws, found.energy()] if block["type"] == "thermal_flow" else laws
