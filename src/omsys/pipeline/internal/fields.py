"""Measure a result field against an exact solution (ADR 0062).

Reads the VTKHDF result files backends write and integrates the error over the cells.
It needs numpy and h5py, the ``verify`` extra; only this module imports them.

Both measures apply to the field **as written**. The L2 norm reads values at the mesh
nodes of linear triangles or tetrahedra, interpolated linearly within each cell; the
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

if TYPE_CHECKING:
    import numpy as np

QUADRATURE = 3
"""Grundmann-Moeller rule index s: exact for polynomials of degree 2s + 1 = 7."""

LINEAR_SIMPLICES = {
    # VTK cell type: (dimension, nodes per cell)
    5: (2, 3),  # VTK_TRIANGLE
    69: (2, 3),  # VTK_LAGRANGE_TRIANGLE, first order
    10: (3, 4),  # VTK_TETRA
    71: (3, 4),  # VTK_LAGRANGE_TETRAHEDRON, first order
}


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


_UFUNCS = {"abs": "fabs", "asin": "arcsin", "acos": "arccos", "atan": "arctan"}


def evaluate_array(node: ExpressionNode, points: np.ndarray, t: float = 0.0) -> np.ndarray:
    """Evaluate an expression tree at many points at once (rows of x, y, z)."""
    numpy, _ = modules()
    values = {"x": points[:, 0], "y": points[:, 1], "z": points[:, 2]}

    def walk(n: ExpressionNode) -> Any:
        if isinstance(n, NumberNode):
            return n.value
        if isinstance(n, VariableNode):
            return t if n.name == "t" else values[n.name]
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
    "the L2 norm also needs one component on linear triangles or tetrahedra"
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
    kinds = {LINEAR_SIMPLICES.get(int(k)) for k in np.unique(types)}
    if len(kinds) != 1 or None in kinds:
        names = ", ".join(str(int(k)) for k in np.unique(types))
        raise _unsupported(path, f"its cells are not all linear simplices (VTK types {names})")
    (dimension, per_cell) = kinds.pop()  # type: ignore[misc]
    if np.any(np.diff(offsets) != per_cell):
        raise _unsupported(path, "its cells do not all have the nodes of a linear simplex")
    if dimension == 2 and np.ptp(points[:, 2]) != 0:
        raise _unsupported(path, "its triangles do not lie in the plane z = 0")
    cells = read.connectivity.reshape(-1, per_cell)
    bary, weights = quadrature(dimension)
    corners = points[cells]  # cells x nodes x 3
    jacobian = corners[:, 1:, :dimension] - corners[:, :1, :dimension]
    volume = np.abs(np.linalg.det(jacobian))  # 1/dimension! of it is the cell's measure
    at = np.einsum("qn,cnk->cqk", bary, corners)  # quadrature points, cells x q x 3
    squared = 0.0
    for values, component in zip(read.values.T, components, strict=True):
        approximate = np.einsum("qn,cn->cq", bary, values[cells])
        reference = _exact(path, component, at.reshape(-1, 3), read.time)
        difference = approximate - reference.reshape(approximate.shape)
        squared += float(np.sum(volume * (difference**2 @ weights)))
    return Measurement(
        error=math.sqrt(max(squared, 0.0)),  # some weights are negative: no -1e-28
        dimension=dimension,
        cells=cells.shape[0],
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
