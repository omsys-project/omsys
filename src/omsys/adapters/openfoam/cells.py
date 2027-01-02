"""The cells OpenFOAM solves on: one around each node of the mesh (ADR 0096).

On triangles that repeat a pattern, OpenFOAM's velocity does not converge to the solution.
Cells around the nodes have no such pattern. Their corners lie inside the triangles, and on
the boundary at the middles of the edges, and at a node where the boundary bends or its
condition changes. Elsewhere one face passes the node, so that it lies square to its cell's
centre: OpenFOAM takes the two to be level.

A quadrilateral is split into two triangles first (ADR 0115).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

TOWARDS_CIRCUMCENTRE = 0.99
"""Where in a triangle the corner of the cells around it lies: 0 is the centroid, 1 the
circumcentre. At the circumcentre, faces stand square to the line between two nodes, and the
cells along a straight boundary lean to neither side. At 1, the corners of two right triangles
with a common longest side would coincide."""

CLEARANCE = 0.25
"""The least height of that corner above a side of the triangle on the boundary, over the
triangle's height. Lower, the cell on the far side would all but reach the boundary."""

FLAT_ANGLE = 1e-9
"""How far two opposite angles may exceed a half turn, in radians, before an edge is swapped."""

STRAIGHT = 1e-6
"""The sine of the largest angle between two edges of the boundary taken as one line."""


def split(points: np.ndarray, quadrilaterals: np.ndarray) -> np.ndarray:
    """Return two triangles for each counterclockwise quadrilateral, on the same nodes.

    Of its two diagonals, the one whose smaller triangle is the larger: in one with a corner
    that points inwards, the other diagonal would lie outside.
    """
    found: list[tuple[int, ...]] = []
    for row in quadrilaterals.reshape(-1, 4):
        a, b, c, d = row
        cuts = (((a, b, c), (a, c, d)), ((b, c, d), (b, d, a)))
        found += max(cuts, key=lambda cut: min(_area(points[list(t)]) for t in cut))
    return np.array(found, dtype=np.int64).reshape(-1, 3)


def _area(corners: np.ndarray) -> float:
    """Return the area of a polygon, negative where its corners run clockwise."""
    x, y = (corners - corners[0])[:, :2].T
    return float(x @ np.roll(y, -1) - y @ np.roll(x, -1)) / 2


def counterclockwise(points: np.ndarray, elements: np.ndarray) -> np.ndarray:
    """Return elements, rows of nodes, with every one that runs clockwise turned around."""
    found = elements.copy()
    for row in found:
        if _area(points[row]) < 0:
            row[1:] = row[:0:-1].copy()
    return found


def shares(points: np.ndarray, elements: np.ndarray) -> np.ndarray:
    """Return the integral over the elements of the function that is 1 at each node, by node.

    Triangles carry linear functions and quadrilaterals bilinear ones, whose Jacobian
    determinant is linear.
    """
    found = np.zeros(len(points))
    n = elements.shape[1]
    for row in elements:
        place = points[row]
        if n == 3:
            found[row] += _area(place) / 3
            continue
        at = np.array([_area(place[[i, (i + 1) % 4, i - 1]]) * 2 for i in range(4)])
        found[row] += (4 * at + 2 * np.roll(at, 1) + 2 * np.roll(at, -1) + np.roll(at, 2)) / 36
    return found


@dataclass(frozen=True)
class NodeCells:
    """Polygons around the nodes of a triangle mesh."""

    corners: np.ndarray
    """points x 3"""
    cells: list[list[int]]
    """The corners of each cell, counterclockwise."""
    nodes: np.ndarray
    """The node in each cell. A node has two where parts of the domain touch in it only."""
    boundaries: dict[int, np.ndarray]
    """By tag, the faces on a boundary, faces x 3: two corners, and the cell on their left."""


def swap_edges(points: np.ndarray, triangles: np.ndarray) -> np.ndarray:
    """Return triangles on the same nodes and boundary, with no edge a swap would improve.

    An edge is swapped for the other diagonal of its two triangles where the angles opposite
    it sum to more than a half turn (Delaunay's condition). Triangles are counterclockwise.
    """
    found = triangles.tolist()
    place = points[:, :2].tolist()
    across = {
        (row[i], row[(i + 1) % 3]): (cell, row[(i + 2) % 3])
        for cell, row in enumerate(found)
        for i in range(3)
    }

    def angle(at: int, one: int, other: int) -> float:
        (x, y), (ax, ay), (bx, by) = place[at], place[one], place[other]
        ux, uy, vx, vy = ax - x, ay - y, bx - x, by - y
        return float(np.arctan2(abs(ux * vy - uy * vx), ux * vx + uy * vy))

    waiting = [edge for edge in across if edge[0] < edge[1]]
    while waiting:
        a, b = waiting.pop()
        if (a, b) not in across or (b, a) not in across:
            continue
        (one, c), (other, d) = across[a, b], across[b, a]
        if angle(c, a, b) + angle(d, a, b) <= np.pi + FLAT_ANGLE:
            continue
        del across[a, b], across[b, a]
        for cell, row in ((one, (c, a, d)), (other, (d, b, c))):
            found[cell] = list(row)
            for i in range(3):
                across[row[i], row[(i + 1) % 3]] = (cell, row[(i + 2) % 3])
        waiting += [(a, d), (d, b), (b, c), (c, a)]
    return np.array(found, dtype=np.int64).reshape(-1, 3)


def inner_points(
    points: np.ndarray, triangles: np.ndarray, sides: dict[int, list[tuple[int, int]]]
) -> np.ndarray:
    """Return a point inside each triangle, near its circumcentre where that is inside too."""
    a, b, c = (points[triangles[:, i]] for i in range(3))
    squares = np.stack(
        [np.sum((b - c) ** 2, axis=1), np.sum((c - a) ** 2, axis=1), np.sum((a - b) ** 2, axis=1)],
        axis=1,
    )
    shares = np.maximum(squares * (squares.sum(axis=1)[:, None] - 2 * squares), 0)
    shares /= shares.sum(axis=1)[:, None]
    outer = {edge for edges in sides.values() for edge in edges}
    opposite = np.array(
        [[(row[i - 2], row[i - 1]) in outer for i in range(3)] for row in triangles.tolist()]
    )
    lowest = np.where(opposite, shares, 1).min(axis=1)  # the height above a side is its share
    towards = np.full(len(triangles), TOWARDS_CIRCUMCENTRE)
    low = lowest < CLEARANCE
    towards[low] = np.minimum(towards[low], (1 / 3 - CLEARANCE) / (1 / 3 - lowest[low]))
    shares = towards[:, None] * shares + (1 - towards[:, None]) / 3
    return np.asarray(np.einsum("ij,ijk->ik", shares, points[triangles]))


def _in_line(before: np.ndarray, after: np.ndarray) -> bool:
    """Tell whether two edges, one after the other, lie on one straight line."""
    turn = before[0] * after[1] - before[1] * after[0]
    size = float(np.linalg.norm(before[:2]) * np.linalg.norm(after[:2]))
    return bool(abs(turn) <= STRAIGHT * size and before[:2] @ after[:2] > 0)


def around_nodes(
    points: np.ndarray, triangles: np.ndarray, sides: dict[int, list[tuple[int, int]]]
) -> NodeCells:
    """Return the cells around the nodes of counterclockwise triangles.

    ``sides`` has every edge of the boundary by tag, in the direction of its triangle.
    """
    after = {
        (row[i], row[(i + 1) % 3]): (cell, row[(i + 2) % 3])
        for cell, row in enumerate(triangles.tolist())
        for i in range(3)
    }
    corners = list(inner_points(points, triangles, sides))
    tags = {edge: tag for tag, edges in sides.items() for edge in edges}
    middle: dict[tuple[int, int], int] = {}
    for a, b in tags:
        middle[a, b] = len(corners)
        corners.append((points[a] + points[b]) / 2)
    cells: list[list[int]] = []
    nodes: list[int] = []
    faces: dict[int, list[tuple[int, int, int]]] = {tag: [] for tag in sides}
    seen: set[tuple[int, int]] = set()
    for start in [*middle, *after]:  # the nodes on the boundary, from one edge of it to the next
        if start in seen:
            continue
        node, towards = start
        cell = [middle[start]] if start in middle else []
        while (node, towards) in after and (node, towards) not in seen:
            seen.add((node, towards))
            triangle, towards = after[node, towards]
            cell.append(triangle)
        if start in middle:
            end = (towards, node)
            cell.append(middle[end])
            straight = _in_line(points[node] - points[towards], points[start[1]] - points[node])
            if tags[start] == tags[end] and straight:
                faces[tags[end]].append((middle[end], middle[start], len(cells)))
            else:
                corner = len(corners)
                corners.append(points[node])
                cell.append(corner)
                faces[tags[end]].append((middle[end], corner, len(cells)))
                faces[tags[start]].append((corner, middle[start], len(cells)))
        cells.append(cell)
        nodes.append(node)
    return NodeCells(
        corners=np.array(corners),
        cells=cells,
        nodes=np.array(nodes, dtype=np.int64),
        boundaries={tag: np.array(found, dtype=np.int64) for tag, found in faces.items()},
    )


def measure(corners: np.ndarray, cells: list[list[int]]) -> tuple[np.ndarray, np.ndarray]:
    """Return the area and the centroid (cells x 3) of each polygon."""
    counts = np.array([len(cell) for cell in cells])
    one = np.concatenate([np.array(cell) for cell in cells])
    other = np.concatenate([np.roll(cell, -1) for cell in cells])
    owner = np.repeat(np.arange(len(cells)), counts)
    origin = corners[[cell[0] for cell in cells]]  # near, so that no digits cancel
    p, q = corners[one] - origin[owner], corners[other] - origin[owner]
    twice = p[:, 0] * q[:, 1] - p[:, 1] * q[:, 0]
    areas = np.bincount(owner, weights=twice) / 2
    centres = origin.copy()
    for i in range(2):
        centres[:, i] += np.bincount(owner, weights=twice * (p + q)[:, i]) / (6 * areas)
    return areas, centres
