"""Check on the mesh that the supports of an elastic body leave it no rigid motion (ADR 0082).

A rigid motion strains nothing, so elasticity does not determine it: the matrix is
singular, and a solver fails or returns a displacement that means nothing. In small
displacements a rigid motion is a translation ``t`` plus a rotation ``r``, which move the
point ``p`` by ``t + r x p``. Each displacement component a condition holds at a node is
one linear equation on ``(t, r)``; the motions that satisfy all of them are free.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from omsys.model.errors import Issue
from omsys.model.pointers import escape
from omsys.model.validation import SOLIDS
from omsys.pipeline.interfaces import Mesh
from omsys.pipeline.internal.msh import MeshUnreadable, read_boundaries

AXES = ("x", "y", "z")
TOLERANCE = 1e-6
"""A motion is free when it moves no held point by more than this part of what it moves the
body: supports this close to a line or a point hold no better than one. The mesher finds
regions to the same part of the model's size (ADR 0074)."""

Point = Sequence[float]
Vector = list[float]


def free_motions(
    held: Mapping[str, Iterable[Point]],
    dimension: int,
    planes: Iterable[tuple[Vector, Iterable[Point]]] = (),
) -> list[Vector]:
    """Return a basis of the rigid motions that leave every held component at 0.

    ``held`` maps an axis to the points where the displacement along it is prescribed, and
    ``planes`` has the unit normal of each plane of symmetry with the points on it.
    Points must be scaled so that the body has a size of about 1 around the origin. Each
    motion is ``(tx, ty, rz)`` in 2D and ``(tx, ty, tz, rx, ry, rz)`` in 3D.
    """
    size = 3 if dimension == 2 else 6
    rows = [
        _equation(AXES.index(axis), point, dimension)
        for axis, points in held.items()
        for point in points
    ]
    for normal, points in planes:
        for point in points:
            along = [_equation(axis, point, dimension) for axis in range(dimension)]
            rows.append(
                [
                    math.fsum(n * v for n, v in zip(normal, column, strict=True))
                    for column in zip(*along, strict=True)
                ]
            )
    constrained = _orthonormal(rows, size)
    units = [[float(i == j) for j in range(size)] for i in range(size)]
    for q in constrained:
        units = [_without(row, q) for row in units]
    return _orthonormal(units, size - len(constrained))


def _equation(axis: int, point: Point, dimension: int) -> Vector:
    """Return the displacement along ``axis`` at ``point`` as a row acting on a motion."""
    if dimension == 2:
        return [1.0, 0.0, -point[1]] if axis == 0 else [0.0, 1.0, point[0]]
    x, y, z = point
    lever = ([0.0, z, -y], [-z, 0.0, x], [y, -x, 0.0])[axis]
    return [float(axis == k) for k in range(3)] + lever


def _orthonormal(rows: list[Vector], most: int) -> list[Vector]:
    """Return an orthonormal basis of the span of ``rows``, the largest remainder first."""
    basis: list[Vector] = []
    while rows and len(basis) < most:
        largest = max(rows, key=_square)
        length = math.sqrt(_square(largest))
        if length <= TOLERANCE:
            break
        q = [v / length for v in largest]
        basis.append(q)
        rows = [_without(row, q) for row in rows]
    return basis


def _square(row: Vector) -> float:
    return sum(v * v for v in row)


def _without(row: Vector, q: Vector) -> Vector:
    """Return ``row`` less its part along the unit vector ``q``."""
    along = sum(a * b for a, b in zip(row, q, strict=True))
    return [a - along * b for a, b in zip(row, q, strict=True)]


def _directions(motions: list[Vector]) -> list[Vector]:
    """Return the directions the motions rotate about, along the axes where they can be."""
    rows = [motion[3:] for motion in motions]
    found: list[Vector] = []
    for column in range(3):  # Gauss-Jordan elimination
        pivot = max(rows, key=lambda row: abs(row[column]), default=None)
        if pivot is None or abs(pivot[column]) <= TOLERANCE:
            continue
        rows.remove(pivot)
        unit = [v / pivot[column] for v in pivot]

        def cleared(row: Vector, unit: Vector = unit, column: int = column) -> Vector:
            return [a - row[column] * b for a, b in zip(row, unit, strict=True)]

        rows, found = [cleared(row) for row in rows], [cleared(row) for row in found] + [unit]
    return found


def _normal(points: Sequence[Point], dimension: int) -> Vector | None:
    """Return the unit normal of the line or plane through points, or None if they bend.

    The points are scaled as in ``free_motions``.
    """
    start = points[0]
    apart = [[v - s for v, s in zip(p, start, strict=True)][:dimension] for p in points]
    along = max(apart, key=_square)
    if dimension == 2:
        normal = [-along[1], along[0]]
    else:
        normal = max((_cross(along, other) for other in apart), key=_square)
    length = math.sqrt(_square(normal))
    if length == 0:
        return None
    normal = [v / length for v in normal]
    flat = all(abs(sum(n * v for n, v in zip(normal, p, strict=True))) <= TOLERANCE for p in apart)
    return normal if flat else None


def _cross(a: Vector, b: Vector) -> Vector:
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _slides(held: Iterable[str], normals: list[Vector], dimension: int) -> list[str]:
    """Return the directions no condition holds, along the axes where they can be."""
    rows = [[float(axis == k) for k in AXES[:dimension]] for axis in held] + normals
    left = [[float(i == j) for j in range(dimension)] for i in range(dimension)]
    for q in _orthonormal(rows, dimension):
        left = [_without(row, q) for row in left]
    free = _orthonormal(left, dimension)
    names = []
    for direction in _directions([[0.0] * 3 + row + [0.0] * (3 - dimension) for row in free]):
        along = [axis for axis, v in zip(AXES, direction, strict=True) if abs(v) > TOLERANCE]
        shown = ", ".join(f"{v if abs(v) > TOLERANCE else 0:.3g}" for v in direction[:dimension])
        names.append(along[0] if len(along) == 1 else f"({shown})")
    return sorted(names)


def _rotations(motions: list[Vector], dimension: int) -> list[str]:
    if dimension == 2:
        return ["rotation about z"] if any(abs(m[2]) > TOLERANCE for m in motions) else []
    names = []
    for direction in _directions(motions):
        along = [axis for axis, v in zip(AXES, direction, strict=True) if abs(v) > TOLERANCE]
        shown = ", ".join(f"{v if abs(v) > TOLERANCE else 0:.3g}" for v in direction)
        names.append(f"rotation about {along[0] if len(along) == 1 else f'({shown})'}")
    return names


def support_issues(data: dict[str, Any], mesh: Mesh) -> list[Issue]:
    """Return an issue for each elastic body of a schema-valid case that is free to move.

    A mesh this cannot read is left to the backend, which has to read it too.
    """
    elastic = {n: b for n, b in data["physics"].items() if b["type"] in SOLIDS}
    if not elastic or mesh.format != "msh4":
        return []
    try:
        nodes, boundaries = read_boundaries(mesh.path, mesh.dimension - 1)
    except MeshUnreadable:
        return []
    if not nodes:
        return []
    ranges = [(min(c), max(c)) for c in zip(*nodes.values(), strict=True)]
    middle = [(low + high) / 2 for low, high in ranges]
    size = max(high - low for low, high in ranges)
    if not size > 0:
        return []
    axes = AXES[: mesh.dimension]
    issues = []
    for name, block in elastic.items():
        tags: dict[str, set[int]] = {}
        planes: list[tuple[Vector, list[Vector]]] = []
        bent: list[Issue] = []
        for i, condition in enumerate(block.get("boundary_conditions", [])):
            if condition["type"] in ("displacement", "symmetry"):
                region = mesh.regions.get(condition["boundary"])
                on = boundaries.get(region.tag, set()) if region is not None else set()
                if not on:
                    return []  # the backend reports a condition without facets
                if condition["type"] == "symmetry":
                    points = [_scaled(nodes[n], middle, size) for n in on]
                    normal = _normal(points, mesh.dimension)
                    if normal is None:
                        pointer = f"/physics/{escape(name)}/boundary_conditions/{i}/boundary"
                        bent.append(_bent(pointer, condition["boundary"]))
                    else:
                        planes.append((normal, points))
                    continue
                for axis in axes:
                    if axis in condition:
                        tags.setdefault(axis, set()).update(on)
        held = {axis: [_scaled(nodes[n], middle, size) for n in on] for axis, on in tags.items()}
        if bent:
            issues += bent
            continue
        if "time" in data.get("solver", {}) and block["type"] == "linear_elasticity":
            continue  # its inertia holds a body that moves in time (ADR 0119)
        motions = free_motions(held, mesh.dimension, planes)
        slides = _slides(held, [normal for normal, _ in planes], mesh.dimension)
        rotations = _rotations(motions, mesh.dimension)
        if not slides and not rotations:
            continue
        where = ""
        if mesh.dimension == 2 and rotations and not slides:
            tx, ty, r = motions[0]
            centre = (-ty / r + middle[0] / size, tx / r + middle[1] / size)
            shown = ", ".join(f"{(round(v, 6) + 0.0) * size:g}" for v in centre)
            where = f" through ({shown}) m"
        issues.append(
            _free(f"/physics/{escape(name)}/boundary_conditions", slides, rotations, where)
        )
    return issues


def _scaled(point: Point, middle: Vector, size: float) -> Vector:
    return [(v - m) / size for v, m in zip(point, middle, strict=True)]


def _bent(pointer: str, boundary: str) -> Issue:
    return Issue(
        "backend.symmetry_not_flat",
        pointer,
        f"{boundary!r} does not lie in one plane, so it is no plane of symmetry",
        found=boundary,
        fix="give each plane a condition of its own; a curved boundary has none",
    )


def _free(pointer: str, slides: list[str], rotations: list[str], where: str) -> Issue:
    free = [f"translation along {axis}" for axis in slides] + rotations
    fixes = []
    if slides:
        if all(a in AXES for a in slides):
            fixes.append("add a displacement condition with " + ", ".join(f"`{a}`" for a in slides))
        else:
            fixes.append("hold the displacement along " + " and ".join(slides))
    if rotations:
        fixes.append(
            "hold a displacement component on a boundary whose points the rotation moves that way"
        )
    return Issue(
        "backend.not_well_posed",
        pointer,
        f"the displacement conditions leave the body free to move: {', '.join(free)}{where}, "
        "so the displacement is not determined",
        found=", ".join([*slides, *rotations]),
        fix="; ".join(fixes),
    )
