"""Measure a result field against an exact solution (ADR 0062).

Reads the VTKHDF result files backends write and integrates the error over the cells.
It needs numpy and h5py, the ``verify`` extra; only this module imports them.

Both measures apply to the field **as written**. The L2 norm reads values at the mesh
nodes, interpolated within each cell by its own shape functions, of order 1 or 2; the
nodal error reads the values at the nodes of any cells. Any other layout is refused
with ``verify.unsupported_result`` rather than measured wrongly.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from omsys.model.errors import Issue
from omsys.model.expressions import (
    BinaryNode,
    CallNode,
    ConstantNode,
    ExpressionNode,
    NegateNode,
    NumberNode,
    VariableNode,
)
from omsys.model.generated import plain
from omsys.model.generated.omsys_v0_1 import PropertyTable
from omsys.model.pointers import escape

from ..interfaces import SICase
from .elements import BY_NODES, BY_VTK, READ, Kind

if TYPE_CHECKING:
    import numpy as np

QUADRATURE = 3
"""Grundmann-Moeller rule index s: exact for polynomials of degree 2s + 1 = 7."""


class ReaderUnavailable(Exception):
    """numpy or h5py is not installed."""

    def __init__(self, issue: Issue) -> None:
        """Carry ``issue``."""
        super().__init__(issue.message)
        self.issue = issue


class UnsupportedResult(Exception):
    """The result file cannot be measured correctly."""

    def __init__(self, issue: Issue) -> None:
        """Carry ``issue``."""
        super().__init__(issue.message)
        self.issue = issue


@dataclass(frozen=True)
class Measurement:
    """The error of one result field against an exact solution."""

    error: float
    """The L2 norm of the difference, in the field's SI unit times m^(dimension/2), or the
    largest nodal difference, in the field's SI unit."""
    dimension: int
    cells: int
    nodes: int
    time: float
    """Time of the measured step."""


def modules() -> tuple[Any, Any]:
    """Import numpy and h5py, or raise :class:`ReaderUnavailable`."""
    try:
        import h5py
        import numpy
    except ImportError as err:
        raise ReaderUnavailable(
            Issue(
                "verify.reader_unavailable",
                "",
                f"measuring results needs numpy and h5py: {err}",
                fix="install omsys with its verify extra: pip install 'omsys[verify]'",
            )
        ) from err
    return numpy, h5py


def _compositions(total: int, parts: int) -> Iterator[tuple[int, ...]]:
    if parts == 1:
        yield (total,)
        return
    for first in range(total + 1):
        for rest in _compositions(total - first, parts - 1):
            yield (first, *rest)


@cache
def quadrature(dimension: int, s: int = QUADRATURE) -> tuple[Any, Any]:
    """Return the Grundmann-Moeller rule of index ``s`` on the reference simplex.

    Points are barycentric coordinates, one row each; weights sum to the reference
    simplex's measure, 1/dimension!. The rule is exact for polynomials of degree 2s + 1
    (Grundmann and Moeller, SIAM J. Numer. Anal. 15(2), 1978).
    """
    np, _ = modules()
    n, d = dimension, 2 * s + 1
    points: list[list[float]] = []
    weights: list[float] = []
    for i in range(s + 1):
        weight = (
            (-1) ** i
            * 2.0 ** (-2 * s)
            * (d + n - 2 * i) ** d
            / (math.factorial(i) * math.factorial(d + n - i))
        )
        for beta in _compositions(s - i, n + 1):
            points.append([(2 * b + 1) / (d + n - 2 * i) for b in beta])
            weights.append(weight)
    return np.array(points), np.array(weights)


@cache
def rule(dimension: int, nodes: int, s: int = QUADRATURE) -> tuple[Any, Any]:
    """Return the points and weights of a rule on a kind of cell, as ``shape`` takes them.

    On a simplex it is the Grundmann-Moeller rule of index ``s``. On a quadrilateral or
    hexahedron it is Gauss's rule with ``s + 1`` points along each axis, exact for the same
    degree, 2s + 1, in each coordinate.
    """
    if BY_NODES[(dimension, nodes)].simplex:
        return quadrature(dimension, s)
    np, _ = modules()
    points, weights = np.polynomial.legendre.leggauss(s + 1)
    along = np.meshgrid(*[(points + 1) / 2] * dimension, indexing="ij")
    each = np.meshgrid(*[weights / 2] * dimension, indexing="ij")
    return np.stack([a.ravel() for a in along], axis=1), np.prod(each, axis=0).ravel()


def shape(dimension: int, nodes: int, at: Any) -> tuple[Any, Any]:
    """Return the shape functions of a kind of cell and their derivatives at points.

    ``at`` has a row per point: on a simplex its ``dimension + 1`` barycentric coordinates,
    on a quadrilateral or hexahedron its coordinates from 0 to 1. The derivatives, points x
    nodes x dimension, are with respect to the latter, or to ``λ1 … λd`` with
    ``λ0 = 1 - Σ λk``.
    """
    kind = BY_NODES[(dimension, nodes)]
    return _simplex(kind, at) if kind.simplex else _box(kind, at)


def _simplex(kind: Kind, bary: Any) -> tuple[Any, Any]:
    np, _ = modules()
    q = bary.shape[0]
    n = np.zeros((q, kind.nodes))
    dl = np.zeros((q, kind.nodes, kind.corners))  # with respect to each λ
    for i in range(kind.corners):
        if kind.middles:
            n[:, i] = bary[:, i] * (2 * bary[:, i] - 1)
            dl[:, i, i] = 4 * bary[:, i] - 1
        else:
            n[:, i] = bary[:, i]
            dl[:, i, i] = 1.0
    for k, (a, b) in enumerate(kind.middles):
        n[:, kind.corners + k] = 4 * bary[:, a] * bary[:, b]
        dl[:, kind.corners + k, a] = 4 * bary[:, b]
        dl[:, kind.corners + k, b] = 4 * bary[:, a]
    return n, dl[:, :, 1:] - dl[:, :, :1]


def _box(kind: Kind, xi: Any) -> tuple[Any, Any]:
    """Products of the line's shape functions along each axis."""
    np, _ = modules()
    if kind.middles:  # of the nodes at 0, 1/2 and 1
        along = {
            0.0: ((1 - xi) * (1 - 2 * xi), 4 * xi - 3),
            0.5: (4 * xi * (1 - xi), 4 - 8 * xi),
            1.0: (xi * (2 * xi - 1), 4 * xi - 1),
        }
    else:
        along = {0.0: (1 - xi, -np.ones_like(xi)), 1.0: (xi, np.ones_like(xi))}
    corners = np.array(kind.places, dtype=float)
    places = [*corners, *(corners[list(between)].mean(axis=0) for between in kind.middles)]
    n = np.ones((xi.shape[0], kind.nodes))
    dn = np.ones((xi.shape[0], kind.nodes, kind.dimension))
    for i, place in enumerate(places):
        for axis, where in enumerate(place.tolist()):
            value, slope = along[where]
            n[:, i] *= value[:, axis]
            for towards in range(kind.dimension):
                dn[:, i, towards] *= (slope if towards == axis else value)[:, axis]
    return n, dn


_UFUNCS = {"abs": "fabs", "asin": "arcsin", "acos": "arccos", "atan": "arctan"}


def property_at(
    si: SICase, material: str, name: str, points: np.ndarray, temperature: Any = None
) -> np.ndarray:
    """Return a material property in SI at the points, whatever it depends on (ADR 0110).

    ``temperature`` is that at the points, in kelvins; one that depends on it needs it.
    """
    numpy, _ = modules()
    given = plain((si.case.materials or {})[material])[name]
    given = plain(given)
    shape = (points.shape[0],)
    if isinstance(given, int | float):
        return cast("np.ndarray", numpy.full(shape, float(given)))
    if isinstance(given, PropertyTable):
        rows = numpy.array([[float(plain(cell)) for cell in row.root] for row in given.table])
        return cast("np.ndarray", numpy.interp(temperature, rows[:, 0], rows[:, 1]))
    conversion = si.expressions[f"/materials/{escape(material)}/{escape(name)}"]
    found = evaluate_array(conversion.tree, points, temperature=temperature)
    return cast("np.ndarray", conversion.scale * found + conversion.offset)


def evaluate_array(
    node: ExpressionNode, points: np.ndarray, t: float = 0.0, temperature: Any = None
) -> np.ndarray:
    """Evaluate an expression tree at many points at once (rows of x, y, z)."""
    numpy, _ = modules()
    values = {"x": points[:, 0], "y": points[:, 1], "z": points[:, 2], "t": t, "T": temperature}

    def walk(n: ExpressionNode) -> Any:
        if isinstance(n, NumberNode):
            return n.value
        if isinstance(n, VariableNode):
            return values[n.name]
        if isinstance(n, ConstantNode):
            return math.pi
        if isinstance(n, NegateNode):
            return -walk(n.operand)
        if isinstance(n, CallNode):
            return getattr(numpy, _UFUNCS.get(n.function, n.function))(walk(n.argument))
        assert isinstance(n, BinaryNode)
        left, right = walk(n.left), walk(n.right)
        if n.op == "+":
            return left + right
        if n.op == "-":
            return left - right
        if n.op == "*":
            return left * right
        if n.op == "/":
            return left / right
        return numpy.power(left, right)

    shape = (points.shape[0],)
    with numpy.errstate(all="ignore"):  # the caller refuses what is not finite
        result = walk(node)
    return cast("np.ndarray", numpy.broadcast_to(numpy.asarray(result, dtype=float), shape))


ONE_PIECE = (
    "measure a result in one piece, with the field at every node of each step; "
    f"the L2 norm also needs {READ}"
)


def _unsupported(
    path: Path, why: str, fix: str = ONE_PIECE, code: str = "verify.unsupported_result"
) -> UnsupportedResult:
    verb = "queried" if code.startswith("query.") else "measured"
    return UnsupportedResult(Issue(code, "", f"{path.name} cannot be {verb}: {why}", fix=fix))


@dataclass
class _Field:
    """One step of a point field, read from a VTKHDF result file."""

    points: Any
    connectivity: Any
    offsets: Any
    types: Any
    values: Any
    """One row per point, one column per component."""
    time: float


def read_field(
    path: Path, field: str, time: float | None, code: str = "verify.unsupported_result"
) -> _Field:
    """Read ``field`` at the step at ``time``, or at the last step when it is None.

    A file that cannot be read as one piece is refused with ``code``.
    """
    np, h5py = modules()
    try:
        with h5py.File(path, "r") as file:
            root = file["VTKHDF"]
            if root.attrs.get("Type") not in (b"UnstructuredGrid", "UnstructuredGrid"):
                raise _unsupported(path, "it is not an unstructured grid", code=code)
            steps = root["Steps"]
            times = steps["Values"][:]
            if time is None:
                step = len(times) - 1
            else:
                close = np.flatnonzero(np.isclose(times, time, rtol=1e-9, atol=1e-12))
                if len(close) == 0:
                    written = ", ".join(f"{t:g}" for t in times)
                    raise _unsupported(
                        path, f"it has no step at t = {time:g} s (it has {written})", code=code
                    )
                step = int(close[0])
            if len(root["NumberOfPoints"]) != 1 or int(steps["NumberOfParts"][step]) != 1:
                raise _unsupported(path, "it is written in more than one piece", code=code)
            if int(steps["PointOffsets"][step]) != 0 or int(steps["CellOffsets"][step]) != 0:
                raise _unsupported(path, "its mesh changes between steps", code=code)
            if field not in root["PointData"]:
                raise _unsupported(path, f"it has no point field named {field!r}", code=code)
            points = root["Points"][:]
            start = int(steps["PointDataOffsets"][field][step])
            values = root["PointData"][field][start : start + points.shape[0]]
            if len(values) != points.shape[0]:
                raise _unsupported(
                    path, f"{field!r} does not have a value at every node", code=code
                )
            read = _Field(
                points=points,
                connectivity=root["Connectivity"][:],
                offsets=root["Offsets"][:],
                types=root["Types"][:],
                values=values.reshape(points.shape[0], -1),
                time=float(times[step]),
            )
    except OSError as err:
        raise _unsupported(path, f"it is not a readable HDF5 file ({err})", code=code) from err
    except KeyError as err:
        raise _unsupported(path, f"it lacks the VTKHDF entry {err}", code=code) from err
    except (IndexError, ValueError) as err:
        raise _unsupported(path, f"its VTKHDF entries do not agree ({err})", code=code) from err
    if not np.all(np.isfinite(read.values)):
        raise _unsupported(path, f"{field!r} holds NaN or infinite values", code=code)
    return read


def at_nodes(path: Path, field: str, points: Any) -> Any:
    """Return the scalar ``field`` of a steady result at ``points``, nodes of its mesh.

    The nodes of both are sorted along a direction no mesh is aligned with, so each point
    has few to be compared with. One with no node there is refused.
    """
    np, _ = modules()
    read = read_field(path, field, None)
    near = 1e-9 * float(np.ptp(read.points, axis=0).max())
    along = np.array([0.5773, 0.6411, 0.5057])
    order = np.argsort(read.points @ along)
    places = (read.points @ along)[order]
    first = np.searchsorted(places, points @ along - 2 * near)
    last = np.searchsorted(places, points @ along + 2 * near, side="right")
    found = np.full(len(points), -1)
    for step in range(int((last - first).max(initial=0))):
        rest = np.flatnonzero((found < 0) & (first + step < last))
        candidate = order[first[rest] + step]
        same = np.linalg.norm(read.points[candidate] - points[rest], axis=1) <= near
        found[rest[same]] = candidate[same]
    if np.any(found < 0):
        raise _unsupported(path, "it has no value at a node of the other mesh")
    return read.values[found, 0]


def _exact(path: Path, node: ExpressionNode, points: Any, t: float) -> Any:
    """Evaluate an exact solution, refusing one that is NaN or infinite at a point."""
    np, _ = modules()
    values = evaluate_array(node, points, t)
    if not np.all(np.isfinite(values)):
        raise _unsupported(
            path,
            "the exact solution is not a finite number at a point where it is compared",
            "give an exact solution that is finite on the whole domain",
        )
    return values


def l2_error(
    path: Path,
    field: str,
    exact: ExpressionNode | list[ExpressionNode],
    time: float | None = None,
) -> Measurement:
    """Return the L2 norm of ``field`` minus ``exact`` at the step at ``time`` (the last).

    ``exact`` has one expression per component the file holds; the squares of the
    components' differences are added (ADR 0084).
    """
    np, _ = modules()
    read = read_field(path, field, time)
    points, types, offsets = read.points, read.types, read.offsets
    components = exact if isinstance(exact, list) else [exact]
    if read.values.shape[1] != len(components):
        raise _unsupported(
            path,
            f"{field!r} has {read.values.shape[1]} components and the exact solution "
            f"{len(components)}",
        )
    counts = np.diff(offsets)
    found = sorted(set(zip(types.tolist(), counts.tolist(), strict=True)))
    for kind, count in found:
        if (kind, count) not in BY_VTK:
            raise _unsupported(
                path, f"it has cells of VTK type {kind} with {count} nodes; omsys reads {READ}"
            )
    dimensions = {BY_VTK[pair].dimension for pair in found}
    if len(dimensions) != 1:
        raise _unsupported(path, "it has cells of more than one dimension")
    (dimension,) = dimensions
    if dimension == 2 and np.ptp(points[:, 2]) != 0:
        raise _unsupported(path, "its cells do not lie in the plane z = 0")
    squared = 0.0
    for kind, count in found:
        chosen = np.flatnonzero((types == kind) & (counts == count))
        cells = read.connectivity[offsets[chosen][:, None] + np.arange(count)[None, :]]
        where, weights = rule(dimension, count)
        n, dn = shape(dimension, count, where)
        x = points[cells]  # cells x nodes x 3
        jacobian = np.einsum("qnd,cnk->cqkd", dn, x[:, :, :dimension])
        volume = np.abs(np.linalg.det(jacobian))  # cells x q
        at = np.einsum("qn,cnk->cqk", n, x)  # quadrature points, cells x q x 3
        for values, component in zip(read.values.T, components, strict=True):
            approximate = np.einsum("qn,cn->cq", n, values[cells])
            reference = _exact(path, component, at.reshape(-1, 3), read.time)
            difference = approximate - reference.reshape(approximate.shape)
            squared += float(np.sum(volume * difference**2 * weights))
    return Measurement(
        error=math.sqrt(max(squared, 0.0)),  # some weights are negative: no -1e-28
        dimension=dimension,
        cells=len(counts),
        nodes=points.shape[0],
        time=read.time,
    )


def nodal_error(
    path: Path, field: str, exact: list[ExpressionNode], time: float | None = None
) -> Measurement:
    """Return the largest difference of ``field`` from ``exact`` over nodes and components.

    ``exact`` has one expression per component the file holds. Any cells are read, of
    any order: the exact solution is only evaluated at the nodes.
    """
    np, _ = modules()
    read = read_field(path, field, time)
    if read.values.shape[1] != len(exact):
        raise _unsupported(
            path,
            f"{field!r} has {read.values.shape[1]} components and the exact solution {len(exact)}",
        )
    reference = np.stack([_exact(path, e, read.points, read.time) for e in exact], axis=1)
    flat = np.ptp(read.points[:, 2]) == 0
    return Measurement(
        error=float(np.max(np.abs(read.values - reference))),
        dimension=2 if flat else 3,
        cells=len(read.offsets) - 1,
        nodes=read.points.shape[0],
        time=read.time,
    )


@dataclass(frozen=True)
class PointValue:
    """A result field's value at a node."""

    value: float
    """In the field's SI unit."""
    time: float
    """Time of the measured step."""


def value_at(
    path: Path, field: str, component: int | None, point: list[float], time: float | None = None
) -> PointValue:
    """Return one component of ``field`` at the node at ``point``, at the step at ``time``.

    ``component`` is None only for a field of one component. The point must be a node of
    the mesh, within 1e-9 of the size of the mesh: the value is the one written there,
    with no interpolation.
    """
    np, _ = modules()
    read = read_field(path, field, time)
    count = read.values.shape[1]
    name = f"name a component from 0 to {count - 1}"
    if component is None and count != 1:
        raise _unsupported(path, f"{field!r} has {count} components, and none is named", name)
    if component is not None and component >= count:
        raise _unsupported(
            path, f"{field!r} has {count} components, so no component {component}", name
        )
    component = component or 0
    size = float(np.linalg.norm(np.ptp(read.points, axis=0))) or 1.0
    distances = np.linalg.norm(read.points - np.asarray(point, dtype=float), axis=1)
    node = int(np.argmin(distances))
    if distances[node] > 1e-9 * size:
        where = ", ".join(f"{c:.10g}" for c in point)
        raise _unsupported(
            path,
            f"the mesh has no node at ({where}); the nearest is {distances[node]:.3g} m away",
            "give a point that is a node of every mesh, such as a corner of the geometry",
        )
    return PointValue(value=float(read.values[node, component]), time=read.time)
