"""The kinds of cells and facets omsys reads from meshes and results (ADR 0075, ADR 0098).

Lagrange elements of order 1 and 2: lines, triangles and tetrahedra, whose points are
given by barycentric coordinates, and quadrilaterals and hexahedra, whose points are
given by coordinates from 0 to 1 along each axis. This module holds what follows from the
numbering of their nodes alone; :mod:`omsys.pipeline.internal.fields` evaluates them.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Kind:
    """A kind of cell or facet. Nodes are in VTK's order, corners first."""

    dimension: int
    places: tuple[tuple[int, ...], ...]
    """Each corner's reference coordinates, 0 or 1 along each axis."""
    middles: tuple[tuple[int, ...], ...]
    """For each further node, the corners it lies in the middle of."""
    facets: tuple[tuple[int, ...], ...]
    """The corners of each facet."""
    vtk: tuple[int, ...]
    """VTK's cell types of this kind."""
    gmsh: int
    """Gmsh's element type. Its corners are VTK's, and so are all nodes but those of a
    tetrahedron or hexahedron of order 2."""

    @property
    def corners(self) -> int:
        """Count the corners."""
        return len(self.places)

    @property
    def nodes(self) -> int:
        """Count the nodes."""
        return len(self.places) + len(self.middles)

    @property
    def simplex(self) -> bool:
        """Whether points in it are given by barycentric coordinates."""
        return self.corners == self.dimension + 1


_LINE = ((0,), (1,))
_TRIANGLE = ((0, 0), (1, 0), (0, 1))
_TETRAHEDRON = ((0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1))
_QUADRILATERAL = ((0, 0), (1, 0), (1, 1), (0, 1))
_HEXAHEDRON = tuple((x, y, z) for z in (0, 1) for x, y in _QUADRILATERAL)

_OF_TRIANGLE = ((0, 1), (1, 2), (2, 0))
_OF_TETRAHEDRON = ((0, 1, 2), (0, 1, 3), (1, 2, 3), (0, 2, 3))
_OF_QUADRILATERAL = ((0, 1), (1, 2), (2, 3), (3, 0))
_OF_HEXAHEDRON = (
    *((0, 3, 7, 4), (1, 2, 6, 5)),  # x = 0, x = 1
    *((0, 1, 5, 4), (3, 2, 6, 7)),  # y = 0, y = 1
    *((0, 1, 2, 3), (4, 5, 6, 7)),  # z = 0, z = 1
)

_TETRAHEDRON_EDGES = ((0, 1), (1, 2), (0, 2), (0, 3), (1, 3), (2, 3))
_HEXAHEDRON_EDGES = (
    *((0, 1), (1, 2), (2, 3), (3, 0)),
    *((4, 5), (5, 6), (6, 7), (7, 4)),
    *((0, 4), (1, 5), (2, 6), (3, 7)),
)

KINDS = (
    Kind(1, _LINE, (), _LINE, (3, 68), 1),
    Kind(1, _LINE, ((0, 1),), _LINE, (21, 68), 8),
    Kind(2, _TRIANGLE, (), _OF_TRIANGLE, (5, 69), 2),
    Kind(2, _TRIANGLE, _OF_TRIANGLE, _OF_TRIANGLE, (22, 69), 9),
    Kind(3, _TETRAHEDRON, (), _OF_TETRAHEDRON, (10, 71), 4),
    Kind(3, _TETRAHEDRON, _TETRAHEDRON_EDGES, _OF_TETRAHEDRON, (24, 71), 11),
    Kind(2, _QUADRILATERAL, (), _OF_QUADRILATERAL, (9, 70), 3),
    Kind(2, _QUADRILATERAL, (*_OF_QUADRILATERAL, (0, 1, 2, 3)), _OF_QUADRILATERAL, (28, 70), 10),
    Kind(3, _HEXAHEDRON, (), _OF_HEXAHEDRON, (12, 72), 5),
    Kind(
        3,
        _HEXAHEDRON,
        (*_HEXAHEDRON_EDGES, *_OF_HEXAHEDRON, tuple(range(8))),
        _OF_HEXAHEDRON,
        (29, 72),
        12,
    ),
)

READ = "lines, triangles, quadrilaterals, tetrahedra and hexahedra of order 1 or 2"
"""What is read, for messages."""

BY_NODES = {(kind.dimension, kind.nodes): kind for kind in KINDS}
"""By dimension and number of nodes, which differ for each kind."""

BY_VTK = {(of, kind.nodes): kind for kind in KINDS for of in kind.vtk}
"""By VTK's cell type and number of nodes."""

BY_GMSH = {kind.gmsh: kind for kind in KINDS}
