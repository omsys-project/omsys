"""The cells OpenFOAM solves on, around the nodes of a triangle mesh (ADR 0096)."""

import numpy as np
import pytest

from omsys.adapters.openfoam.cells import (
    NodeCells,
    around_nodes,
    counterclockwise,
    measure,
    shares,
    split,
    swap_edges,
)

Sides = dict[int, list[tuple[int, int]]]


def grid(n: int, height: float = 1.0, lean: float = 0.0) -> tuple[np.ndarray, np.ndarray]:
    """Return a unit square as n x n squares cut into right triangles, stretched and sheared."""
    steps = np.arange(n + 1) / n
    points = np.array([(x + lean * y, height * y, 0.0) for y in steps for x in steps])
    corners = [(n + 1) * j + i for j in range(n) for i in range(n)]
    triangles = [t for a in corners for t in ((a, a + 1, a + n + 2), (a, a + n + 2, a + n + 1))]
    return points, np.array(triangles)


def outline(triangles: np.ndarray, tag: int = 1) -> Sides:
    """Return the boundary of triangles, under one tag."""
    edges = {(row[i - 1], row[i]) for row in triangles.tolist() for i in range(3)}
    return {tag: sorted(edge for edge in edges if edge[::-1] not in edges)}


def check_closed(built: NodeCells) -> None:
    """Every face is shared by two cells, or is on the boundary."""
    faces = {
        (cell[i - 1], cell[i]): number
        for number, cell in enumerate(built.cells)
        for i in range(len(cell))
    }
    assert len(faces) == sum(map(len, built.cells))
    alone = {face: number for face, number in faces.items() if face[::-1] not in faces}
    listed = {(a, b): cell for found in built.boundaries.values() for a, b, cell in found.tolist()}
    assert alone == listed


@pytest.mark.parametrize(("height", "lean"), [(1, 0), (0.1, 0), (1, 1.5), (1, -0.8)])
def test_the_cells_fill_the_domain_once(height: float, lean: float) -> None:
    points, triangles = grid(4, height, lean)
    built = around_nodes(points, swap_edges(points, triangles), outline(triangles))
    areas, centres = measure(built.corners, built.cells)
    assert sorted(built.nodes.tolist()) == list(range(len(points)))
    assert areas.min() > 0
    assert areas.sum() == pytest.approx(height)
    assert areas @ centres[:, 1] / areas.sum() == pytest.approx(height / 2)
    check_closed(built)


def test_a_quadrilateral_is_split_inside_it() -> None:
    points = np.array([(0, 0, 0), (2, 0, 0), (0.5, 0.5, 0), (0, 2, 0)], dtype=float)
    clockwise = np.array([[0, 3, 2, 1]])  # with the corner at node 2 pointing inwards
    rows = counterclockwise(points, clockwise)
    assert rows.tolist() == [[0, 1, 2, 3]]
    triangles = split(points, rows)
    assert {frozenset(t) for t in triangles.tolist()} == {
        frozenset({0, 1, 2}),
        frozenset({0, 2, 3}),
    }
    areas = [shares(points, np.array([t])).sum() for t in triangles]
    assert min(areas) > 0
    assert shares(points, rows).sum() == pytest.approx(sum(areas))


def test_the_shares_of_a_quadrilateral_integrate_a_bilinear_function() -> None:
    points = np.array([(0, 0, 0), (2, 0, 0), (2, 1, 0), (0, 1, 0)], dtype=float)
    x, y, _ = points.T
    weights = shares(points, np.array([[0, 1, 2, 3]]))
    assert weights @ (x * y) == pytest.approx(1)  # the integral of x y over 2 x 1


def test_one_face_passes_a_node_on_a_straight_side() -> None:
    points, triangles = grid(4)
    built = around_nodes(points, triangles, outline(triangles))
    # 3 nodes inside each side with one face each, and 4 corners with two
    assert len(built.boundaries[1]) == 4 * 3 + 4 * 2
    _, centres = measure(built.corners, built.cells)
    a, b, cell = built.boundaries[1].T
    along = built.corners[b] - built.corners[a]
    off = centres[cell] - (built.corners[a] + built.corners[b]) / 2
    passing = np.linalg.norm(along, axis=1) > 0.2  # 0.25 m; those at the corners have half
    lean = np.sum(off * along, axis=1) / np.sum(along**2, axis=1)
    assert np.abs(lean[passing]).max() < 0.01


def test_a_node_between_two_conditions_is_a_corner() -> None:
    points, triangles = grid(2)
    bottom = [(0, 1)]
    others = [edge for edge in outline(triangles)[1] if edge not in bottom]
    built = around_nodes(points, triangles, {1: bottom, 2: others})
    assert len(built.boundaries[1]) == 2
    ends = built.corners[built.boundaries[1][:, :2].ravel()]
    assert any(np.allclose(end, points[1]) for end in ends)
    check_closed(built)


def test_parts_that_touch_in_a_node_have_a_cell_each_there() -> None:
    points = np.array([(0, 0, 0), (-1, 1, 0), (-1, -1, 0), (1, -1, 0), (1, 1, 0)], dtype=float)
    triangles = np.array([(0, 1, 2), (0, 3, 4)])
    built = around_nodes(points, triangles, outline(triangles))
    assert built.nodes.tolist().count(0) == 2
    check_closed(built)


def test_an_edge_is_swapped_where_the_opposite_angles_are_too_wide() -> None:
    points = np.array([(0, 0, 0), (4, 0, 0), (2, 1, 0), (2, -1, 0)], dtype=float)
    flat = np.array([(0, 1, 2), (1, 0, 3)])
    swapped = {frozenset(row) for row in swap_edges(points, flat).tolist()}
    assert swapped == {frozenset((0, 2, 3)), frozenset((1, 2, 3))}


def test_a_square_keeps_its_diagonal() -> None:
    points, triangles = grid(3)
    assert swap_edges(points, triangles).tolist() == triangles.tolist()


def test_swaps_leave_the_outline_alone() -> None:
    points, triangles = grid(5, lean=0.8)
    swapped = swap_edges(points, triangles)
    assert swapped.tolist() != triangles.tolist()
    assert outline(swapped) == outline(triangles)
