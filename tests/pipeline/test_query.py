"""Integration and interpolation of ``omsys query`` on cells with known integrals (ADR 0075).

These test the formulas on hand-made cells, not computed results; queries of real runs
are in the CLI, MCP and acceptance tests.
"""

import math
from pathlib import Path

import numpy as np
import pytest

from omsys.pipeline.internal.elements import KINDS, Kind
from omsys.pipeline.internal.fields import rule, shape
from omsys.pipeline.internal.msh import MeshUnreadable, read_gmsh
from omsys.pipeline.internal.query import (
    Cells,
    QueryError,
    Read,
    _check_order,
    integrate,
    interpolate,
)

# A quadratic triangle on the unit right triangle, in VTK's order: corners, then the
# middles of edges 0-1, 1-2 and 2-0.
P2_TRIANGLE = np.array(
    [[0, 0, 0], [1, 0, 0], [0, 1, 0], [0.5, 0, 0], [0.5, 0.5, 0], [0, 0.5, 0]], dtype=float
)


def test_shape_functions_sum_to_one_and_interpolate_their_nodes() -> None:
    for dimension, nodes, corners in [(1, 3, 2), (2, 6, 3), (3, 10, 4), (2, 3, 3)]:
        rng = np.random.default_rng(0)
        bary = rng.dirichlet(np.ones(dimension + 1), size=5)
        n, dn = shape(dimension, nodes, bary)
        assert n.sum(axis=1) == pytest.approx(np.ones(5))
        assert dn.sum(axis=1) == pytest.approx(np.zeros((5, dimension)), abs=1e-12)
        at_corners = shape(dimension, nodes, np.eye(dimension + 1))[0]
        assert at_corners[:, :corners] == pytest.approx(np.eye(corners))


def test_a_quadratic_field_is_integrated_exactly() -> None:
    x = P2_TRIANGLE[:, 0:1]
    total = integrate(P2_TRIANGLE, x**2, 2, np.arange(6)[None, :])
    assert total.measure == pytest.approx(0.5)
    assert total.components == pytest.approx([1 / 12])  # ∫ x² over the triangle


def test_a_curved_edge_adds_its_parabolic_segment() -> None:
    delta = 0.1
    curved = P2_TRIANGLE.copy()
    curved[4, :2] += delta / math.sqrt(2)  # the middle of the hypotenuse, pushed outward
    total = integrate(curved, np.ones((6, 1)), 2, np.arange(6)[None, :])
    assert total.measure == pytest.approx(0.5 + 2 / 3 * math.sqrt(2) * delta)


def test_lines_in_space_and_vector_magnitudes() -> None:
    points = np.array([[0, 0, 0], [3, 4, 0], [1.5, 2, 0]], dtype=float)
    values = np.array([[3, 4, 0], [3, 4, 0], [3, 4, 0]], dtype=float)
    total = integrate(points, values, 1, np.array([[0, 1, 2]]))
    assert total.measure == pytest.approx(5)
    assert total.components == pytest.approx([15, 20, 0])
    assert total.magnitude == pytest.approx(25)


def test_only_ascii_meshes_of_format_4_1_are_read(tmp_path: Path) -> None:
    path = tmp_path / "old.msh"
    path.write_text("$MeshFormat\n2.2 0 8\n$EndMeshFormat\n", encoding="utf-8")
    with pytest.raises(MeshUnreadable, match=r"format 4\.1"):
        read_gmsh(path)
    path.write_bytes(b"$MeshFormat\n4.1 1 8\n\xff\xfe$EndMeshFormat\n")
    with pytest.raises(MeshUnreadable, match="ASCII"):
        read_gmsh(path)


# --- quadrilaterals and hexahedra (ADR 0098) -------------------------------------------------


def reference_nodes(kind: Kind) -> np.ndarray:
    """Return the nodes of the reference cell of a kind, as points in space."""
    corners = np.array(kind.places, dtype=float)
    rows = [*corners, *(corners[list(between)].mean(axis=0) for between in kind.middles)]
    return np.pad(np.array(rows), ((0, 0), (0, 3 - kind.dimension)))


def leaning(points: np.ndarray) -> np.ndarray:
    """Map the reference cell to one without parallel sides, by a map linear in each axis."""
    x, y, z = points.T
    return np.stack([x * (1 + 0.5 * y), y * (1 + 0.3 * x), z * (1 + 0.2 * x * y)], axis=1)


@pytest.mark.parametrize("kind", KINDS, ids=lambda k: f"{k.dimension}d-{k.nodes}")
def test_each_shape_function_is_one_at_its_node_only(kind: Kind) -> None:
    nodes = reference_nodes(kind)[:, : kind.dimension]
    at = np.column_stack([1 - nodes.sum(axis=1), nodes]) if kind.simplex else nodes
    n, dn = shape(kind.dimension, kind.nodes, at)
    assert n == pytest.approx(np.eye(kind.nodes))
    step = 1e-6  # the slopes, by differences
    for axis in range(kind.dimension):
        moved = at.copy()
        moved[:, axis + (1 if kind.simplex else 0)] += step
        if kind.simplex:
            moved[:, 0] -= step
        after, _ = shape(kind.dimension, kind.nodes, moved)
        assert (after - n) / step == pytest.approx(dn[:, :, axis], abs=1e-4)


@pytest.mark.parametrize("kind", KINDS, ids=lambda k: f"{k.dimension}d-{k.nodes}")
def test_the_facets_of_a_cell_are_its_sides(kind: Kind) -> None:
    corners = np.array(kind.places, dtype=float)
    centre = corners.mean(axis=0)
    for facet in kind.facets:
        on = corners[list(facet)]
        assert np.linalg.matrix_rank(on - on[0]) == kind.dimension - 1  # they lie in one plane
        others = np.delete(corners, list(facet), axis=0)
        away = on.mean(axis=0) - centre
        assert np.all((others - on[0]) @ away < 1e-12)  # and the rest lies on one side of it
    assert len(set(map(frozenset, kind.facets))) == len(kind.facets)


@pytest.mark.parametrize("nodes", [4, 9])
def test_a_leaning_quadrilateral_is_integrated_exactly(nodes: int) -> None:
    (kind,) = [k for k in KINDS if (k.dimension, k.nodes) == (2, nodes)]
    points = leaning(reference_nodes(kind))
    total = integrate(points, points[:, :1], 2, np.arange(nodes)[None, :])
    assert total.measure == pytest.approx(1.4)  # ∫ 1 + 0.5 y + 0.3 x over the unit square
    assert total.components == pytest.approx([11 / 12])


@pytest.mark.parametrize("kind", [k for k in KINDS if not k.simplex], ids=lambda k: str(k.nodes))
def test_a_point_is_found_in_a_leaning_cell(kind: Kind) -> None:
    points = leaning(reference_nodes(kind))
    cells = Cells(dimension=kind.dimension, nodes=np.arange(kind.nodes)[None, :])
    data = Read(points, 1 + 2 * points[:, :1] - points[:, 1:2], 0.0, [cells], kind.dimension)
    rng = np.random.default_rng(0)
    inside = np.pad(rng.random((20, kind.dimension)), ((0, 0), (0, 3 - kind.dimension)))
    for p in leaning(inside):
        assert interpolate(data, p) == pytest.approx([1 + 2 * p[0] - p[1]])
    assert interpolate(data, leaning(np.array([[1.01, 0.5, 0.0]]))[0]) is None


def test_gauss_rules_are_exact_to_their_degree() -> None:
    for dimension, nodes in ((2, 4), (3, 27)):
        at, weights = rule(dimension, nodes)
        assert weights.sum() == pytest.approx(1)
        assert weights @ np.prod(at**7, axis=1) == pytest.approx(1 / 8**dimension)


def test_nodes_in_another_order_are_refused() -> None:
    (kind,) = [k for k in KINDS if k.nodes == 27]
    order = np.arange(27)
    _check_order(reference_nodes(kind), Cells(dimension=3, nodes=order[None, :]))
    order[[20, 24]] = order[[24, 20]]  # two faces, as Gmsh and VTK number them differently
    with pytest.raises(QueryError, match="not in VTK's order"):
        _check_order(reference_nodes(kind), Cells(dimension=3, nodes=order[None, :]))
