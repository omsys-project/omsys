"""Draw the result fields of a run as PNG images (ADR 0127).

A picture shows the values the result file holds: linear between the nodes of each cell,
on the mesh as it was solved, in colours that run evenly from the lowest to the highest
value. A mesh in three dimensions is seen from one corner, from outside or with the cells
of its nearer half taken away. Numbers are not written into the image; they stand
beside it, in :class:`Picture`.

It needs numpy and h5py, the ``verify`` extra, and nothing else: the image is written here.
"""

from __future__ import annotations

import os
import struct
import zlib
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from .elements import BY_NODES, Kind
from .query import COMPONENTS, Cells, FieldOf, QueryError, Read, fields_of, read
from .query import _error as error
from .query import _field as field_named
from .query import _modules as modules

LONGEST = 720
"""Pixels along the longer side of the picture of a mesh."""
SHORTEST = 90
"""Pixels along the shorter side, at least; a thinner mesh is stretched, and is said to be."""
MARGIN = 10
BAR = 24
"""Width in pixels of the colours from low to high, at the right of the picture."""

MAGNITUDE = "magnitude"
SAME = 1e-9
"""Values that differ by less than this, relative to the largest, are drawn in one colour."""
SHARP = 0.85
"""Cosine of the angle between two faces beyond which the edge between them is drawn."""

FOLDER = "pictures"
"""Where a run directory keeps its pictures."""

OUTSIDE = "outside"
INSIDE = "inside"
VIEWS = (OUTSIDE, INSIDE)
"""How a mesh in three dimensions is seen; one in two is seen whole, as a ``plane``."""

_COLOURS = (
    *((68, 1, 84), (72, 40, 120), (62, 74, 137), (49, 104, 142), (38, 130, 142)),
    *((31, 158, 137), (53, 183, 121), (109, 205, 89), (180, 222, 44), (253, 231, 37)),
)
"""From low to high: dark violet, blue, green, yellow. The lightness rises evenly, so the
picture can also be read in grey and by people who do not see every colour."""
_LINE = (60, 60, 60)


@dataclass(frozen=True)
class Picture:
    """What a picture shows, for its caption."""

    field: str
    physics: str
    component: str
    """``value`` of a scalar, ``magnitude`` of a vector, or a component by its name."""
    unit: str
    time: float
    low: float
    high: float
    view: str
    """``plane``, or for a mesh in three dimensions one of ``VIEWS``."""
    stretched: bool
    """Whether the two directions are drawn to different scales."""
    width: int
    height: int

    @property
    def file(self) -> str:
        """Name the file of the picture: the same field, component and view, the same name."""
        default = self.component in ("value", MAGNITUDE)
        parts = [self.field if default else f"{self.field}.{self.component}"]
        return "-".join([*parts, *([INSIDE] if self.view == INSIDE else [])]) + ".png"

    def to_dict(self) -> dict[str, Any]:
        """Return the record of the picture, as JSON values."""
        return asdict(self)


def draw(
    directory: Path,
    record: dict[str, Any],
    name: str | None,
    component: str | None = None,
    time: float | None = None,
    view: str | None = None,
) -> tuple[Picture, bytes]:
    """Draw one field of a run; raise :class:`QueryError` when it cannot be."""
    field = field_named(directory, record, name)
    return _picture(field, read(field, time), component, view)


def draw_all(
    directory: Path, record: dict[str, Any]
) -> tuple[list[tuple[Picture, bytes]], list[dict[str, str]]]:
    """Draw every scalar field and the magnitude of every vector, at the last time.

    A mesh in three dimensions is drawn in both views.

    Also return the fields left out, each with the reason.
    """
    drawn, left_out = [], []
    for field in fields_of(directory, record).values():
        if field.rank == "tensor":
            left_out.append({"field": field.name, "reason": TENSOR})
            continue
        try:
            data = read(field, None)
            views = VIEWS if data.dimension == 3 else (None,)
            drawn += [_picture(field, data, None, view) for view in views]
        except QueryError as err:
            left_out.append({"field": field.name, "reason": err.issue.message})
    return drawn, left_out


TENSOR = "a tensor has no single value to draw; ask for one of its components"


def _picture(
    field: FieldOf, data: Read, component: str | None, view: str | None
) -> tuple[Picture, bytes]:
    np, _ = modules()
    component, values = _values(field, data, component)
    if data.dimension < 2:
        raise error("query.unsupported_result", "a mesh of lines is not drawn")
    flat = data.dimension == 2
    if view not in (None, *VIEWS) or (flat and view is not None):
        raise error(
            "query.unknown_view",
            "a mesh in two dimensions has one view" if flat else f"there is no view {view!r}",
            found=view,
            alternatives=() if flat else VIEWS,
            fix="leave the view out" if flat else None,
        )
    if view == INSIDE:
        data = _opened(data)
    triangles = np.concatenate([_triangles(nodes, kind) for nodes, kind in _surface(data)])
    low, high = float(values[triangles].min()), float(values[triangles].max())
    at, towards = _view(data.points, flat)
    used = at[np.unique(triangles)]
    start, size = used.min(axis=0), np.ptp(used, axis=0)
    wanted = LONGEST * size / size.max()
    pixels = np.maximum(np.rint(wanted), SHORTEST).astype(int)
    stretched = bool(np.any(wanted < SHORTEST))
    places = (at - start) / size * pixels
    normals = None if flat else _normals(data.points[triangles])
    seen, which = _raster(places[triangles], towards[triangles], values[triangles], pixels)
    image = _coloured(seen, which, normals, low, high)
    made = Picture(
        field=field.name,
        physics=field.physics,
        component=component,
        unit=field.unit,
        time=data.time,
        low=low,
        high=high,
        view="plane" if flat else view or OUTSIDE,
        stretched=stretched,
        width=image.shape[1],
        height=image.shape[0],
    )
    return made, png(image)


def _values(field: FieldOf, data: Read, component: str | None) -> tuple[str, Any]:
    np, _ = modules()
    names = COMPONENTS[field.rank]
    known = [*names, *([MAGNITUDE] if field.rank == "vector" else [])]
    if component is None and field.rank == "tensor":
        raise error("query.component_required", TENSOR, alternatives=tuple(names))
    wanted = component or (MAGNITUDE if field.rank == "vector" else names[0])
    if wanted not in known:
        raise error(
            "query.unknown_component",
            f"{field.name!r} has no component {wanted!r}",
            found=wanted,
            alternatives=tuple(known),
        )
    if wanted == MAGNITUDE:
        return wanted, np.linalg.norm(data.values, axis=1)
    return wanted, data.values[:, names.index(wanted)]


# --- what is seen of the mesh ------------------------------------------------------------


def _opened(data: Read) -> Read:
    """Take away the cells of the nearer half, across the thinner of x and y.

    Whole cells are taken, so what is seen is the values at nodes and no cut through a cell.
    """
    np, _ = modules()
    used = data.points[np.unique(np.concatenate([c.nodes.reshape(-1) for c in data.cells]))]
    middle, size = (used.min(axis=0) + used.max(axis=0)) / 2, np.ptp(used, axis=0)
    axis, sign = (0, 1) if size[0] < size[1] else (1, -1)  # who looks is at +x, -y
    kept = []
    for cells in data.cells:
        corners = data.points[cells.nodes[:, : cells.kind.corners]]
        far = sign * (corners[:, :, axis].mean(axis=1) - middle[axis]) <= 0
        if far.any():
            kept.append(Cells(cells.dimension, cells.nodes[far]))
    if not kept:
        raise error("query.unsupported_result", "the mesh is too coarse to be opened")
    return replace(data, cells=kept)


def _surface(data: Read) -> list[tuple[Any, Kind]]:
    """Return the cells of a flat mesh, or the facets of a solid one that are outside."""
    if data.dimension == 2:
        return [(cells.nodes, cells.kind) for cells in data.cells]
    np, _ = modules()
    by_corners: dict[int, list[tuple[Any, Any]]] = {}
    for cells in data.cells:
        for facet in cells.kind.facets:
            inside = set(facet)
            middles = [
                cells.kind.corners + k
                for k, between in enumerate(cells.kind.middles)
                if set(between) <= inside
            ]
            kind = BY_NODES[(2, len(facet) + len(middles))]
            order = _facet_order(facet, cells.kind, middles, kind)
            nodes = cells.nodes[:, order]
            by_corners.setdefault(len(facet), []).append((nodes[:, : len(facet)], nodes))
    found = []
    for blocks in by_corners.values():
        corners = np.sort(np.concatenate([c for c, _ in blocks]), axis=1)
        _, back, count = np.unique(corners, axis=0, return_inverse=True, return_counts=True)
        alone = count[back.reshape(-1)] == 1
        start = 0
        for _, nodes in blocks:
            chosen = nodes[alone[start : start + len(nodes)]]
            start += len(nodes)
            if len(chosen):
                found.append((chosen, BY_NODES[(2, chosen.shape[1])]))
    return found


def _facet_order(facet: tuple[int, ...], cell: Kind, middles: list[int], kind: Kind) -> list[int]:
    """Return the cell's nodes of a facet, in the order of a flat cell of their number."""
    between = {frozenset(cell.middles[m - cell.corners]): m for m in middles}
    return [*facet, *(between[frozenset(facet[c] for c in pair)] for pair in kind.middles)]


def _triangles(nodes: Any, kind: Kind) -> Any:
    """Cut cells into triangles between their nodes."""
    np, _ = modules()
    cuts = {
        3: ((0, 1, 2),),
        4: ((0, 1, 2), (0, 2, 3)),
        6: ((0, 3, 5), (3, 1, 4), (5, 4, 2), (3, 4, 5)),
        9: tuple(
            t
            for a, b, c, d in ((0, 4, 8, 7), (4, 1, 5, 8), (8, 5, 2, 6), (7, 8, 6, 3))
            for t in ((a, b, c), (a, c, d))
        ),
    }[kind.nodes]
    return np.concatenate([nodes[:, list(cut)] for cut in cuts])


def _view(points: Any, flat: bool) -> tuple[Any, Any]:
    """Return each point's place across and down, and how near it is to who looks."""
    np, _ = modules()
    if flat:
        return np.stack([points[:, 0], -points[:, 1]], axis=1), np.zeros(len(points))
    towards = np.array([1.0, -1.4, 0.9])
    towards /= np.linalg.norm(towards)
    across = np.array([-towards[1], towards[0], 0.0])
    across /= np.linalg.norm(across)
    up = np.cross(towards, across)
    return np.stack([points @ across, -(points @ up)], axis=1), points @ towards


def _normals(corners: Any) -> Any:
    np, _ = modules()
    normal = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    size = np.linalg.norm(normal, axis=1, keepdims=True)
    return np.divide(normal, size, out=np.zeros_like(normal), where=size > 0)


# --- pixels ------------------------------------------------------------------------------

_CHUNK = 2_000_000
"""Places tested at once, which bounds the memory a picture takes."""


def _raster(places: Any, near: Any, values: Any, pixels: Any) -> tuple[Any, Any]:
    """Return the value at each pixel, NaN outside the mesh, and the triangle seen there."""
    np, _ = modules()
    width, height = int(pixels[0]), int(pixels[1])
    seen = np.full(width * height, np.nan)
    which = np.full(width * height, -1)
    depth = np.full(width * height, -np.inf)
    # The pixels whose middle may be in each triangle: a square of them, by its size
    first = np.maximum(np.floor(places.min(axis=1) - 0.5), 0).astype(int)
    last = np.minimum(np.ceil(places.max(axis=1) - 0.5), [width - 1, height - 1]).astype(int)
    span = np.maximum((last - first).max(axis=1) + 1, 1)
    sizes = 2 ** np.ceil(np.log2(span)).astype(int)
    a, b, c = places[:, 0], places[:, 1], places[:, 2]
    area = _cross(b - a, c - a)
    for size in np.unique(sizes):
        square = np.stack(np.meshgrid(np.arange(size), np.arange(size)), axis=-1).reshape(-1, 2)
        chosen = np.flatnonzero((sizes == size) & (area != 0))
        step = max(1, _CHUNK // len(square))
        for begin in range(0, len(chosen), step):
            t = chosen[begin : begin + step]
            pixel = first[t][:, None, :] + square[None, :, :]
            at = pixel + 0.5
            second = _cross(at - a[t][:, None], (c - a)[t][:, None]) / area[t][:, None]
            third = _cross((b - a)[t][:, None], at - a[t][:, None]) / area[t][:, None]
            weights = np.stack([1 - second - third, second, third], axis=-1)
            inside = (weights >= -1e-9).all(axis=-1) & (pixel < [width, height]).all(axis=-1)
            row, column = np.nonzero(inside)
            if not len(row):
                continue
            weight, of = weights[row, column], t[row]
            where = pixel[row, column, 1] * width + pixel[row, column, 0]
            far = (weight * near[of]).sum(axis=1)
            order = np.argsort(far, kind="stable")  # the nearest is written last
            order = order[far[order] > depth[where[order]]]
            where, of, weight, far = where[order], of[order], weight[order], far[order]
            depth[where], which[where] = far, of
            seen[where] = (weight * values[of]).sum(axis=1)
    return seen.reshape(height, width), which.reshape(height, width)


def _cross(a: Any, b: Any) -> Any:
    return a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0]


def _coloured(seen: Any, which: Any, normals: Any, low: float, high: float) -> Any:
    """Return the picture: the mesh, its outline and the colours from low to high."""
    np, _ = modules()
    height, width = seen.shape
    image = np.full((height + 2 * MARGIN, width + 3 * MARGIN + BAR, 3), 255, dtype=np.uint8)
    drawn = which >= 0
    same = high - low <= SAME * max(abs(low), abs(high))
    share = np.full(seen.shape, 0.5) if same else (seen - low) / (high - low)
    mesh = image[MARGIN : MARGIN + height, MARGIN : MARGIN + width]
    mesh[drawn] = _colour(share[drawn])
    mesh[_outline(which, normals)] = _LINE
    up = np.full(height, 0.5) if same else np.linspace(1, 0, height)
    left = width + 2 * MARGIN
    image[MARGIN : MARGIN + height, left : left + BAR] = _colour(up)[:, None]
    return image


def _colour(share: Any) -> Any:
    np, _ = modules()
    stops = np.linspace(0, 1, len(_COLOURS))
    colours = np.array(_COLOURS, dtype=float)
    channels = [np.interp(share, stops, colours[:, k]) for k in range(3)]
    return np.rint(np.stack(channels, axis=-1)).astype(np.uint8)


def _outline(which: Any, normals: Any) -> Any:
    """Return the pixels at the outline of the mesh, and at the sharp edges of a solid."""
    np, _ = modules()
    drawn = which >= 0
    edge = np.zeros_like(drawn)
    around = np.pad(drawn, 1)
    for axis, by in ((0, 1), (0, -1), (1, 1), (1, -1)):
        edge |= drawn & ~np.roll(around, by, axis)[1:-1, 1:-1]
    if normals is not None:
        for one, other in (
            ((slice(1, None), slice(None)), (slice(None, -1), slice(None))),
            ((slice(None), slice(1, None)), (slice(None), slice(None, -1))),
        ):
            both = drawn[one] & drawn[other]
            turn = np.abs((normals[which[one]] * normals[which[other]]).sum(axis=-1))
            edge[one] |= both & (turn < SHARP)
    return edge


def png(image: Any) -> bytes:
    """Write an image of rows, columns and red, green and blue as a PNG file."""
    np, _ = modules()
    height, width, _ = image.shape
    rows = np.concatenate([np.zeros((height, 1), np.uint8), image.reshape(height, -1)], axis=1)

    def chunk(kind: bytes, data: bytes) -> bytes:
        check = zlib.crc32(kind + data)
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", check)

    return b"".join(
        (
            b"\x89PNG\r\n\x1a\n",
            chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)),
            chunk(b"IDAT", zlib.compress(rows.tobytes(), 9)),
            chunk(b"IEND", b""),
        )
    )


def write(directory: Path, name: str, data: bytes) -> str:
    """Write a picture into the run ``directory``; return its path in there."""
    folder = directory / FOLDER
    folder.mkdir(exist_ok=True)
    temporary = folder / f"{name}.tmp"
    temporary.write_bytes(data)
    os.replace(temporary, folder / name)
    return f"{FOLDER}/{name}"


def write_all(directory: Path, record: dict[str, Any]) -> dict[str, Any]:
    """Draw the fields of a run into its directory and return what its record says of them."""
    drawn, left_out = draw_all(directory, record)
    return {
        "drawn": [
            {"file": write(directory, made.file, data), **made.to_dict()} for made, data in drawn
        ],
        "left_out": left_out,
    }
