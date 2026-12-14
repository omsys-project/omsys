"""Measure a result field against an exact solution (ADR 0062).

Reads the VTKHDF result files backends write and integrates the error over the cells.
It needs numpy and h5py, the ``verify`` extra; only this module imports them.

The measure applies to the field **as written**: values at the mesh nodes of linear
triangles or tetrahedra, interpolated linearly within each cell. Any other layout is
refused with ``verify.unsupported_result`` rather than measured wrongly.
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
    """L2 norm of the difference, in the field's SI unit times m^(dimension/2)."""
    dimension: int
    cells: int
    nodes: int
    time: float
    """Time of the measured step: the last one written."""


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
    return cast("np.ndarray", numpy.broadcast_to(numpy.asarray(walk(node), dtype=float), shape))


def _unsupported(path: Path, why: str) -> UnsupportedResult:
    return UnsupportedResult(
        Issue(
            "verify.unsupported_result",
            "",
            f"{path.name} cannot be measured: {why}",
            fix="the error measure reads linear triangles or tetrahedra in one piece",
        )
    )


def l2_error(path: Path, field: str, exact: ExpressionNode) -> Measurement:
    """Return the L2 norm of ``field`` minus ``exact`` at the last step of ``path``."""
    np, h5py = modules()
    try:
        with h5py.File(path, "r") as file:
            root = file["VTKHDF"]
            if root.attrs.get("Type") not in (b"UnstructuredGrid", "UnstructuredGrid"):
                raise _unsupported(path, "it is not an unstructured grid")
            if len(root["NumberOfPoints"]) != 1 or int(root["Steps"]["NumberOfParts"][-1]) != 1:
                raise _unsupported(path, "it is written in more than one piece")
            steps = root["Steps"]
            if int(steps["PointOffsets"][-1]) != 0 or int(steps["CellOffsets"][-1]) != 0:
                raise _unsupported(path, "its mesh changes between steps")
            if field not in root["PointData"]:
                raise _unsupported(path, f"it has no point field named {field!r}")
            points = root["Points"][:]
            connectivity = root["Connectivity"][:]
            offsets = root["Offsets"][:]
            types = root["Types"][:]
            time = float(root["Steps"]["Values"][-1])
            start = int(root["Steps"]["PointDataOffsets"][field][-1])
            data = root["PointData"][field]
            values = data[start : start + points.shape[0]]
    except OSError as err:
        raise _unsupported(path, f"it is not a readable HDF5 file ({err})") from err
    except KeyError as err:
        raise _unsupported(path, f"it lacks the VTKHDF entry {err}") from err
    if values.ndim > 1:
        if values.shape[1] != 1:
            raise _unsupported(path, f"{field!r} is not a scalar field")
        values = values[:, 0]
    kinds = {LINEAR_SIMPLICES.get(int(k)) for k in np.unique(types)}
    if len(kinds) != 1 or None in kinds:
        names = ", ".join(str(int(k)) for k in np.unique(types))
        raise _unsupported(path, f"its cells are not all linear simplices (VTK types {names})")
    (dimension, per_cell) = kinds.pop()  # type: ignore[misc]
    if np.any(np.diff(offsets) != per_cell):
        raise _unsupported(path, "its cells do not all have the nodes of a linear simplex")
    if dimension == 2 and np.ptp(points[:, 2]) != 0:
        raise _unsupported(path, "its triangles do not lie in the plane z = 0")
    cells = connectivity.reshape(-1, per_cell)
    bary, weights = quadrature(dimension)
    corners = points[cells]  # cells x nodes x 3
    jacobian = corners[:, 1:, :dimension] - corners[:, :1, :dimension]
    volume = np.abs(np.linalg.det(jacobian))  # 1/dimension! of it is the cell's measure
    at = np.einsum("qn,cnk->cqk", bary, corners)  # quadrature points, cells x q x 3
    approximate = np.einsum("qn,cn->cq", bary, values[cells])
    reference = evaluate_array(exact, at.reshape(-1, 3), time).reshape(approximate.shape)
    squared = float(np.sum(volume * ((approximate - reference) ** 2 @ weights)))
    return Measurement(
        error=math.sqrt(max(squared, 0.0)),  # some weights are negative: no -1e-28
        dimension=dimension,
        cells=cells.shape[0],
        nodes=points.shape[0],
        time=time,
    )
