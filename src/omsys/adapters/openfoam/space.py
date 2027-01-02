"""The cells OpenFOAM solves on in three dimensions: one around each node (ADR 0116).

The mesh is made of tetrahedra. Every edge of it joins two nodes, and the face between their
cells goes around the edge: its corners are points inside the tetrahedra that share it. On the
boundary a cell ends at points in the middle of the triangles around its node. Where the
boundary bends or its condition changes, the middles of the edges and the node are corners too.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from omsys.adapters.openfoam.cells import TOWARDS_CIRCUMCENTRE
from omsys.adapters.openfoam.foam import patch, write_faces

FLAT = 1e-6
"""The sine of the largest angle between two triangles of the boundary taken as one plane."""

CLEARANCE = 0.1
"""The least share of a corner in the point inside a triangle or tetrahedron: how far it stays from
the opposite side, over the height."""

OPPOSITE = np.array([(1, 2, 3), (0, 3, 2), (0, 1, 3), (0, 2, 1)])
"""The corners of each facet of a tetrahedron, counterclockwise from outside."""

AROUND = ((0, 1, 2, 3), (0, 2, 3, 1), (0, 3, 1, 2), (1, 2, 0, 3), (1, 3, 2, 0), (2, 3, 0, 1))
"""Each edge of a tetrahedron, and its other corners in the order that turns around the edge."""

_TRIANGLE_RULE = (
    (1 / 3, 1 / 3, 0.225),
    *(
        (x, y, w)
        for a, w in ((0.470142064105115, 0.132394152788506), (0.101286507323456, 0.125939180544827))
        for x, y in ((a, a), (a, 1 - 2 * a), (1 - 2 * a, a))
    ),
)
"""Points and weights on a triangle, exact to degree 5 (Radon, 1948)."""


@dataclass(frozen=True)
class SpaceMesh:
    """A mesh of tetrahedra, and the cells OpenFOAM solves on."""

    points: np.ndarray
    """The mesh nodes, points x 3."""
    edges: dict[int, np.ndarray]
    """By tag of a boundary, its mesh triangles, triangles x 3, counterclockwise from outside."""
    corners: np.ndarray
    """The corners of the cells, points x 3."""
    nodes: np.ndarray
    """The mesh node in each cell."""
    areas: np.ndarray
    """The volume of each cell."""
    centres: np.ndarray
    """The centroid of each cell, cells x 3."""
    faces: list[list[int]]
    """The corners of each face: the inner ones first, then each boundary's in its order."""
    internal: np.ndarray
    """inner faces x 2: the two cells, the face seen counterclockwise from the second."""
    owners: dict[int, np.ndarray]
    """By tag, the cell of each face."""

    @property
    def count(self) -> int:
        """Return the number of cells."""
        return len(self.nodes)

    def pairs(self) -> np.ndarray:
        """Return the two cells of each inner face."""
        return self.internal

    def sizes(self) -> np.ndarray:
        """Return the area of each inner face."""
        return np.asarray(
            np.linalg.norm(self.face_vectors(self.faces[: len(self.internal)]), axis=1)
        )

    def boundary_faces(self, tag: int) -> list[list[int]]:
        """Return the faces on a boundary."""
        start = len(self.internal)
        for one, cells in self.owners.items():
            if one == tag:
                return self.faces[start : start + len(cells)]
            start += len(cells)
        raise KeyError(tag)

    def face_vectors(self, faces: list[list[int]]) -> np.ndarray:
        """Return the area of each face times its normal, faces x 3."""
        face, a, b, c = _triangles(self.corners, faces)
        found = np.zeros((len(faces), 3))
        np.add.at(found, face, np.cross(b - a, c - a) / 2)
        return found

    def rule(self, tag: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """Return points on a boundary to integrate with, and the area vectors of its faces.

        The points are rows, with the face each is on and its share of that face.
        """
        faces = self.boundary_faces(tag)
        face, a, b, c = _triangles(self.corners, faces)
        areas = np.linalg.norm(np.cross(b - a, c - a), axis=1) / 2
        places = [a + x * (b - a) + y * (c - a) for x, y, _ in _TRIANGLE_RULE]
        weights = [w * areas for _, _, w in _TRIANGLE_RULE]
        on = np.tile(face, len(_TRIANGLE_RULE))
        found = np.concatenate(weights)
        whole = np.bincount(face, weights=areas, minlength=len(faces))
        return np.concatenate(places), on, found / whole[on], self.face_vectors(faces)

    def write(self, directory: Path) -> None:
        """Write ``constant/polyMesh``."""
        order = np.lexsort((self.internal[:, 1], self.internal[:, 0]))  # OpenFOAM's upper order
        inner = len(self.internal)
        listed = [self.faces[i] for i in order] + self.faces[inner:]
        owner = np.concatenate([self.internal[order, 0], *self.owners.values()])
        patches, start = [], inner
        for tag, cells in self.owners.items():
            patches.append((patch(tag), "patch", len(cells), start))
            start += len(cells)
        write_faces(
            directory,
            self.corners,
            [f"{len(f)}({' '.join(map(str, f))})" for f in listed],
            owner.tolist(),
            self.internal[order, 1].tolist(),
            patches,
        )


def _triangles(
    corners: np.ndarray, faces: list[list[int]]
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Cut each face into triangles around the mean of its corners: the face, and its corners."""
    counts = np.array([len(f) for f in faces], dtype=np.int64)
    flat = np.array([i for f in faces for i in f], dtype=np.int64)
    after = np.array([i for f in faces for i in (*f[1:], f[0])], dtype=np.int64)
    face = np.repeat(np.arange(len(faces)), counts)
    middle = np.zeros((len(faces), 3))
    np.add.at(middle, face, corners[flat])
    middle /= counts[:, None]
    return face, middle[face], corners[flat], corners[after]


def orient(points: np.ndarray, tetrahedra: np.ndarray) -> np.ndarray:
    """Return tetrahedra whose last corner sees the others counterclockwise from outside."""
    found = tetrahedra.copy()
    flipped = volumes(points, found) < 0
    found[flipped] = found[flipped][:, [0, 2, 1, 3]]
    return found


def volumes(points: np.ndarray, tetrahedra: np.ndarray) -> np.ndarray:
    """Return the signed volume of each tetrahedron."""
    a, b, c, d = (points[tetrahedra[:, i]] for i in range(4))
    return np.asarray(np.einsum("ij,ij->i", b - a, np.cross(c - a, d - a)) / 6)


def facets(tetrahedra: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return the facets of tetrahedra, and the facet on the other side of each, or -1.

    Facet ``4 t + i`` lies opposite corner ``i`` of tetrahedron ``t``.
    """
    rows = tetrahedra[:, OPPOSITE].reshape(-1, 3)
    order = np.lexsort(np.sort(rows, axis=1).T)
    ordered = np.sort(rows, axis=1)[order]
    same = np.flatnonzero(np.all(ordered[1:] == ordered[:-1], axis=1))
    other = np.full(len(rows), -1, dtype=np.int64)
    other[order[same]], other[order[same + 1]] = order[same + 1], order[same]
    return rows, other


def _parts(tetrahedra: np.ndarray, other: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return the cell in each corner of each tetrahedron, and the node in each cell.

    A node has more than one cell where parts of the domain touch in it, or along an edge.
    """
    corner = np.arange(tetrahedra.size).reshape(-1, 4)
    one = np.flatnonzero(other > np.arange(len(other)))
    two = other[one]
    links = []
    for k in range(3):
        mine = corner[one // 4, OPPOSITE[one % 4][:, k]]
        node = tetrahedra[one // 4, OPPOSITE[one % 4][:, k]]
        theirs = np.argmax(tetrahedra[two // 4] == node[:, None], axis=1)
        links.append(np.stack([mine, corner[two // 4, theirs]]))
    a, b = np.concatenate(links, axis=1)
    label = corner.ravel().copy()
    while True:
        before = label.copy()
        low = np.minimum(label[a], label[b])
        np.minimum.at(label, a, low)
        np.minimum.at(label, b, low)
        if np.array_equal(label, before):
            break
    kept, cell = np.unique(label, return_inverse=True)
    return cell.reshape(-1, 4), tetrahedra.ravel()[kept]


def inner_points(places: np.ndarray) -> np.ndarray:
    """Return a point inside each simplex, from the centroid towards the circumcentre.

    ``places`` has the corners of each, simplices x corners x 3.
    """
    count = places.shape[1]
    steps = places[:, 1:] - places[:, :1]
    gram = np.einsum("nik,njk->nij", steps, steps)
    half = np.einsum("nii->ni", gram) / 2
    shares = np.linalg.solve(gram, half[:, :, None])[:, :, 0]
    shares = np.hstack([1 - shares.sum(axis=1)[:, None], shares])  # of the circumcentre
    low = shares.min(axis=1)
    towards = np.full(len(places), TOWARDS_CIRCUMCENTRE)
    out = low < CLEARANCE
    towards[out] = np.minimum(
        TOWARDS_CIRCUMCENTRE, (1 / count - CLEARANCE) / (1 / count - low[out])
    )
    shares = towards[:, None] * shares + (1 - towards[:, None]) / count
    return np.asarray(np.einsum("ni,nik->nk", shares, places))


class _Builder:
    """Puts the cells together, face by face."""

    def __init__(
        self, points: np.ndarray, tetrahedra: np.ndarray, sides: dict[int, np.ndarray]
    ) -> None:
        self.points = points
        rows, other = facets(tetrahedra)
        cells, self.nodes = _parts(tetrahedra, other)
        self.rows, self.tetrahedra = rows.tolist(), tetrahedra.tolist()
        self.other, self.cell_of = other.tolist(), cells.tolist()
        self.tags = {f: tag for tag, listed in sides.items() for f in listed.tolist()}
        outer = np.fromiter(self.tags, dtype=np.int64, count=len(self.tags))
        corners = points[rows[outer]]
        normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
        normals /= np.linalg.norm(normals, axis=1)[:, None]
        self.normals = dict(zip(outer.tolist(), normals.tolist(), strict=True))
        self.middle = {f: len(tetrahedra) + i for i, f in enumerate(outer.tolist())}
        """The corner in the middle of each facet on the boundary."""
        self.corners = [*inner_points(points[tetrahedra]), *inner_points(corners)]
        self.inner: list[list[int]] = []
        self.pairs: list[tuple[int, int]] = []
        self.beside: dict[tuple[int, int, int], int] = {}
        """The facet next to one on the boundary, across its edge between two nodes."""
        self.bends: dict[tuple[int, int, int], int] = {}
        """The corner in the middle of such an edge, where the boundary does not run on flat."""
        self.sides: dict[int, tuple[list[list[int]], list[int]]] = {t: ([], []) for t in sides}

    def smooth(self, one: int, other: int) -> bool:
        """Tell whether two facets of the boundary lie in one plane, under one condition."""
        p, q = self.normals[one], self.normals[other]
        cosine = p[0] * q[0] + p[1] * q[1] + p[2] * q[2]
        turn = np.cross(p, q)
        flat = cosine > 0 and float(turn @ turn) <= FLAT**2
        return flat and self.tags[one] == self.tags[other]

    def around(self, t: int, i: int, j: int, m: int) -> tuple[list[int], int | None]:
        """Go around the edge from corner ``i`` to ``j`` of a tetrahedron, entering opposite ``m``.

        Return the tetrahedra, and the facet of the boundary it ends at, if any.
        """
        a, b = self.tetrahedra[t][i], self.tetrahedra[t][j]
        first, found = t, []
        while True:
            found.append(t)
            self.seen.add((t, min(i, j), max(i, j)))
            leave = 4 * t + 6 - i - j - m
            enter = self.other[leave]
            if enter < 0:
                return found, leave
            t, m = divmod(enter, 4)
            if t == first:
                return found, None
            row = self.tetrahedra[t]
            i, j = row.index(a), row.index(b)

    def between(self) -> None:
        """Make the face around every edge of the mesh."""
        self.seen: set[tuple[int, int, int]] = set()
        for facet in self.tags:  # the edges on the boundary first, from one end to the other
            t, m = divmod(facet, 4)
            for i, j, k, last in _TURNS[m]:
                assert last == m
                a, b = self.tetrahedra[t][i], self.tetrahedra[t][j]
                if a > b:  # found from the other end
                    continue
                del k
                ring, end = self.around(t, i, j, m)
                assert end is not None
                low, high = a, b
                self.beside[facet, low, high] = end
                self.beside[end, low, high] = facet
                face = [self.middle[facet], *ring, self.middle[end]]
                if not self.smooth(facet, end):
                    bend = len(self.corners)
                    self.corners.append((self.points[a] + self.points[b]) / 2)
                    self.bends[facet, low, high] = self.bends[end, low, high] = bend
                    face.append(bend)
                self.join(face, self.cell_of[t][i], self.cell_of[t][j])
        for t, row in enumerate(self.tetrahedra):
            for i, j, _, m in AROUND:
                if (t, min(i, j), max(i, j)) not in self.seen:
                    ring, _ = self.around(t, i, j, m)
                    self.join(ring, self.cell_of[t][i], self.cell_of[t][j])
            del row

    def join(self, face: list[int], one: int, other: int) -> None:
        """Add a face that is counterclockwise from the cell ``other``."""
        if one > other:
            one, other = other, one
            face = face[::-1]
        self.inner.append(face)
        self.pairs.append((one, other))

    def outside(self) -> None:
        """Make the faces on the boundary."""
        done: set[tuple[int, int]] = set()
        ends: dict[int, int] = {}
        for closed in (False, True):  # those that end at a bend first
            for facet, tag in self.tags.items():
                for n in range(3):
                    row = self.rows[facet]
                    node, towards = row[n], row[(n + 1) % 3]
                    start = self.bends.get((facet, *_ordered(node, towards)))
                    if (facet, node) in done or (start is None) != closed:
                        continue
                    cell = self.cell_of[facet // 4][self.tetrahedra[facet // 4].index(node)]
                    face, at = [], facet
                    while (at, node) not in done:
                        done.add((at, node))
                        face.append(self.middle[at])
                        row = self.rows[at]
                        edge = (at, *_ordered(node, row[row.index(node) - 1]))
                        if edge in self.bends:
                            assert start is not None
                            if cell not in ends:
                                ends[cell] = len(self.corners)
                                self.corners.append(self.points[node])
                            face = [ends[cell], start, *face, self.bends[edge]]
                            break
                        at = self.beside[edge]
                    self.sides[tag][0].append(face)
                    self.sides[tag][1].append(cell)

    def mesh(self, edges: dict[int, np.ndarray]) -> SpaceMesh:
        """Return the finished mesh."""
        self.between()
        self.outside()
        corners = np.array(self.corners)
        faces = [*self.inner, *(f for listed, _ in self.sides.values() for f in listed)]
        owners = {t: np.array(cells, dtype=np.int64) for t, (_, cells) in self.sides.items()}
        internal = np.array(self.pairs, dtype=np.int64).reshape(-1, 2)
        face, a, b, c = _triangles(corners, faces)
        origin = self.points[self.nodes]
        owner = np.concatenate([internal[:, 0], *owners.values()])
        volume = np.zeros(len(self.nodes))
        moment = np.zeros((len(self.nodes), 3))
        within = face < len(internal)
        second = internal[face[within], 1]
        for cell, sign, p, q, r in (
            (owner[face], 1.0, a, b, c),
            (second, -1.0, a[within], b[within], c[within]),
        ):
            p, q, r = p - origin[cell], q - origin[cell], r - origin[cell]
            part = sign * np.einsum("ij,ij->i", p, np.cross(q, r)) / 6
            np.add.at(volume, cell, part)
            np.add.at(moment, cell, part[:, None] * (p + q + r) / 4)
        return SpaceMesh(
            points=self.points,
            edges=edges,
            corners=corners,
            nodes=self.nodes,
            areas=volume,
            centres=origin + moment / volume[:, None],
            faces=faces,
            internal=internal,
            owners=owners,
        )


def _ordered(a: int, b: int) -> tuple[int, int]:
    return (a, b) if a < b else (b, a)


_TURNS = [
    [turn for way in AROUND for turn in (way, (way[1], way[0], way[3], way[2])) if turn[3] == m]
    for m in range(4)
]
"""For each corner, the edges opposite it, in the direction that turns away from its facet."""


def around_nodes(
    points: np.ndarray, tetrahedra: np.ndarray, sides: dict[int, np.ndarray]
) -> SpaceMesh:
    """Return the cells around the nodes of tetrahedra that ``orient`` returned.

    ``sides`` has every facet of the boundary by tag, as numbers of ``facets``.
    """
    rows, _ = facets(tetrahedra)
    edges = {tag: rows[listed] for tag, listed in sides.items()}
    return _Builder(points, tetrahedra, sides).mesh(edges)
