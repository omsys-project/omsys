"""Query a run's results: statistics, probes, integrals, convergence and checks (ADR 0075).

Reads the run's ``run.json``, its result files (VTKHDF) and, for a region, the mesh it
was solved on. A field is evaluated with the shape functions of its own cells,
Lagrange simplices of order 1 or 2, curved ones included, so every number is the
written result or an exact integral or interpolation of it. Anything else is refused
with ``query.unsupported_result`` rather than approximated.

It needs numpy and h5py, the ``verify`` extra, except for the convergence history and
the checks.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from omsys.model.catalog import CATALOG_KEY, catalog_entries
from omsys.model.errors import ErrorCode, Issue, register

from .fields import ReaderUnavailable, UnsupportedResult, modules, quadrature, read_field
from .msh import GmshMesh, MeshUnreadable, read_gmsh

KINDS = ("contents", "stats", "probe", "integral", "convergence", "checks")
"""What a query asks for."""

COMPONENTS = {
    "scalar": ["value"],
    "vector": ["x", "y", "z"],
    "tensor": ["xx", "xy", "xz", "yx", "yy", "yz", "zx", "zy", "zz"],
}
"""Component names, in the order result files hold them."""

# VTK cell types read: lines, triangles and tetrahedra, linear or quadratic.
VTK_CELLS = {
    3: 1,  # VTK_LINE
    21: 1,  # VTK_QUADRATIC_EDGE
    68: 1,  # VTK_LAGRANGE_CURVE
    5: 2,  # VTK_TRIANGLE
    22: 2,  # VTK_QUADRATIC_TRIANGLE
    69: 2,  # VTK_LAGRANGE_TRIANGLE
    10: 3,  # VTK_TETRA
    24: 3,  # VTK_QUADRATIC_TETRA
    71: 3,  # VTK_LAGRANGE_TETRAHEDRON
}

EDGES = {
    # (dimension, nodes): the corners each further node lies between, in VTK's order
    (1, 2): [],
    (1, 3): [(0, 1)],
    (2, 3): [],
    (2, 6): [(0, 1), (1, 2), (2, 0)],
    (3, 4): [],
    (3, 10): [(0, 1), (1, 2), (0, 2), (0, 3), (1, 3), (2, 3)],
}
"""Gmsh orders the lines and triangles of order 2 as VTK does; its tetrahedra are read
from the result files only."""

GMSH_FACETS = {1: (1, 2), 8: (1, 3), 2: (2, 3), 9: (2, 6)}
"""Gmsh element types of boundary facets: (dimension, nodes)."""

GMSH_CELLS = {2: 2, 9: 2, 4: 3, 11: 3}
"""Gmsh element types of cells, by dimension; their corners come first."""

MATCH = 1e-9
"""Nodes of the mesh and of a result file are the same when closer than this, relative
to the size of the mesh."""


class QueryError(Exception):
    """A query that cannot be answered, with its coded issue."""

    def __init__(self, issue: Issue) -> None:
        """Carry ``issue``."""
        super().__init__(issue.message)
        self.issue = issue


def _error(code: str, message: str, **details: Any) -> QueryError:
    return QueryError(Issue(code, "", message, **details))


def _unsupported(why: str, fix: str | None = None) -> QueryError:
    return _error("query.unsupported_result", why, fix=fix)


# --- the run ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FieldOf:
    """A result field of a run, as its record lists it."""

    name: str
    physics: str
    unit: str
    dimension: str
    rank: str
    file: Path


def _rank(physics: str, field: str) -> str:
    entry = catalog_entries().get(physics)
    if entry is not None:
        for f in entry[CATALOG_KEY]["fields"]:
            if f["name"] == field:
                return str(f["rank"])
    raise _unsupported(f"the catalog has no field {field!r} for {physics!r}")


def fields_of(directory: Path, record: dict[str, Any]) -> dict[str, FieldOf]:
    """Return the run's result fields by name."""
    found: dict[str, FieldOf] = {}
    for file in record.get("results") or []:
        for f in file["fields"]:
            found[f["name"]] = FieldOf(
                name=f["name"],
                physics=f["physics"],
                unit=f["unit"],
                dimension=f["dimension"],
                rank=_rank(f["physics"], f["name"]),
                file=directory / file["file"],
            )
    return found


def _field(directory: Path, record: dict[str, Any], name: str | None) -> FieldOf:
    fields = fields_of(directory, record)
    if not fields:
        raise _error(
            "query.no_results",
            f"the run has no results: its status is {record.get('status')!r}",
            fix="query a run that succeeded; `convergence` also reads one that failed",
        )
    if name is None or name not in fields:
        raise _error(
            "query.unknown_field",
            "name a result field of the run" if name is None else f"the run has no field {name!r}",
            found=name,
            alternatives=tuple(sorted(fields)),
        )
    return fields[name]


# --- reading a field -------------------------------------------------------------------


@dataclass
class Cells:
    """Cells of one kind: nodes in VTK's order, by result point."""

    dimension: int
    nodes: Any
    """cells x nodes, indices of result points."""


@dataclass
class Read:
    """One step of one field, with its cells grouped by kind."""

    points: Any
    values: Any
    """points x components"""
    time: float
    cells: list[Cells]
    dimension: int
    """Of the mesh: the largest dimension of its cells."""


def _times(path: Path) -> list[float]:
    _, h5py = _modules()
    try:
        with h5py.File(path, "r") as file:
            return [float(t) for t in file["VTKHDF"]["Steps"]["Values"][:]]
    except (OSError, KeyError) as err:
        raise _unsupported(f"{path.name} is not a readable VTKHDF result file ({err})") from err


def _modules() -> tuple[Any, Any]:
    try:
        return modules()
    except ReaderUnavailable as err:
        raise _error(
            "query.reader_unavailable",
            f"querying results needs numpy and h5py: {err.issue.message.split(': ', 1)[-1]}",
            fix="install omsys with its verify extra: pip install 'omsys[verify]'",
        ) from err


def _step(path: Path, time: float | None) -> float | None:
    """Check that the file has a step at ``time``; None stays None, the last step."""
    if time is None:
        return None
    np, _ = _modules()
    times = _times(path)
    if not any(np.isclose(t, time, rtol=1e-9, atol=1e-12) for t in times):
        raise _error(
            "query.no_step_at_time",
            f"{path.name} has no step at t = {time:g} s",
            found=f"{time:g}",
            alternatives=tuple(f"{t:g}" for t in times),
            fix="give the time of a written step, in seconds, or leave it out for the last",
        )
    return time


def read(field: FieldOf, time: float | None) -> Read:
    """Read one step of ``field`` and group its cells by kind."""
    return read_file(field.file, field.name, time)


def read_file(file: Path, name: str, time: float | None) -> Read:
    """Read one step of the field ``name`` in ``file`` and group its cells by kind."""
    np, _ = _modules()
    try:
        raw = read_field(file, name, _step(file, time), "query.unsupported_result")
    except UnsupportedResult as err:
        raise QueryError(err.issue) from err
    offsets = np.asarray(raw.offsets)
    counts = np.diff(offsets)
    types = np.asarray(raw.types)
    cells: list[Cells] = []
    dimension = 0
    for kind in np.unique(types):
        if int(kind) not in VTK_CELLS:
            raise _unsupported(
                f"{file.name} has cells of VTK type {int(kind)}; a query reads lines, "
                "triangles and tetrahedra of order 1 or 2"
            )
    for (kind, count), _ in _groups(types, counts):
        d = VTK_CELLS[kind]
        if (d, count) not in EDGES:
            raise _unsupported(
                f"{file.name} has cells of VTK type {kind} with {count} nodes; "
                "a query reads Lagrange simplices of order 1 or 2"
            )
        chosen = np.flatnonzero((types == kind) & (counts == count))
        index = offsets[chosen][:, None] + np.arange(count)[None, :]
        cells.append(Cells(dimension=d, nodes=np.asarray(raw.connectivity)[index]))
        dimension = max(dimension, d)
    top = [c for c in cells if c.dimension == dimension]
    points = np.asarray(raw.points, dtype=float)
    for c in top:
        _check_edges(points, c)
    return Read(
        points=points,
        values=np.asarray(raw.values, dtype=float),
        time=raw.time,
        cells=top,
        dimension=dimension,
    )


def _groups(types: Any, counts: Any) -> list[tuple[tuple[int, int], int]]:
    pairs: dict[tuple[int, int], int] = {}
    for kind, count in zip(types.tolist(), counts.tolist(), strict=True):
        pairs[(int(kind), int(count))] = pairs.get((int(kind), int(count)), 0) + 1
    return sorted(pairs.items())


def _check_edges(points: Any, cells: Cells) -> None:
    """Refuse cells whose further nodes are not near the middle of their edges.

    The shape functions assume VTK's order of those nodes; a file in another order
    would otherwise be integrated wrongly without a sign.
    """
    np, _ = _modules()
    edges = EDGES[(cells.dimension, cells.nodes.shape[1])]
    corners = cells.dimension + 1
    for i, (a, b) in enumerate(edges):
        xa, xb = points[cells.nodes[:, a]], points[cells.nodes[:, b]]
        mid = points[cells.nodes[:, corners + i]]
        off = np.linalg.norm(mid - (xa + xb) / 2, axis=1)
        if np.any(off > 0.25 * np.linalg.norm(xb - xa, axis=1)):
            raise _unsupported(
                "the nodes of the quadratic cells are not in VTK's order, so the field "
                "cannot be interpolated in them"
            )


# --- shape functions and integration ---------------------------------------------------


def shape(dimension: int, nodes: int, bary: Any) -> tuple[Any, Any]:
    """Return the shape functions and their derivatives at barycentric points.

    ``bary`` is points x (dimension + 1). The derivatives are with respect to the
    reference coordinates ``λ1 … λd``, with ``λ0 = 1 - Σ λk``: points x nodes x d.
    """
    np, _ = _modules()
    edges = EDGES[(dimension, nodes)]
    q = bary.shape[0]
    n = np.zeros((q, nodes))
    dl = np.zeros((q, nodes, dimension + 1))  # with respect to each λ
    corners = dimension + 1
    for i in range(corners):
        if edges:
            n[:, i] = bary[:, i] * (2 * bary[:, i] - 1)
            dl[:, i, i] = 4 * bary[:, i] - 1
        else:
            n[:, i] = bary[:, i]
            dl[:, i, i] = 1.0
    for k, (a, b) in enumerate(edges):
        n[:, corners + k] = 4 * bary[:, a] * bary[:, b]
        dl[:, corners + k, a] = 4 * bary[:, b]
        dl[:, corners + k, b] = 4 * bary[:, a]
    return n, dl[:, :, 1:] - dl[:, :, :1]


@dataclass
class Integral:
    """The integral of each component, of the magnitude, and the measure integrated over."""

    components: list[float]
    magnitude: float | None
    measure: float


def integrate(points: Any, values: Any, dimension: int, nodes: Any) -> Integral:
    """Integrate ``values`` over cells or facets given by their nodes, in VTK's order.

    The geometry is mapped with the same shape functions (isoparametric), so curved
    cells of order 2 are integrated over their curved shape.
    """
    np, _ = _modules()
    if nodes.shape[0] == 0:
        return Integral([0.0] * values.shape[1], 0.0 if values.shape[1] == 3 else None, 0.0)
    bary, weights = quadrature(dimension)
    n, dn = shape(dimension, nodes.shape[1], bary)
    x = points[nodes]  # cells x nodes x 3
    v = values[nodes]  # cells x nodes x components
    jacobian = np.einsum("qnd,cnk->cqkd", dn, x)  # cells x q x 3 x d
    metric = np.einsum("cqkd,cqke->cqde", jacobian, jacobian)
    density = np.sqrt(np.abs(np.linalg.det(metric)))  # cells x q
    at = np.einsum("qn,cnk->cqk", n, v)  # cells x q x components
    w = density * weights[None, :]
    magnitude = float(np.sum(w * np.linalg.norm(at, axis=2))) if values.shape[1] == 3 else None
    return Integral(
        components=[float(s) for s in np.einsum("cq,cqk->k", w, at)],
        magnitude=magnitude,
        measure=float(np.sum(w)),
    )


# --- regions ---------------------------------------------------------------------------


@dataclass
class Region:
    """What a query covers: cells of the mesh, or facets of a boundary."""

    name: str | None
    kind: str
    """``domain`` or ``boundary``."""
    dimension: int
    blocks: list[Any]
    """Node indices into the result points, per kind of cell or facet."""


def _size(points: Any) -> float:
    np, _ = _modules()
    return float(np.linalg.norm(np.ptp(points, axis=0))) or 1.0


def region_of(directory: Path, record: dict[str, Any], read: Read, name: str | None) -> Region:
    """Return the cells or facets of the named region, or of the whole mesh."""
    if name is None:
        return Region(None, "domain", read.dimension, [c.nodes for c in read.cells])
    regions = (record.get("mesh") or {}).get("regions") or {}
    if name not in regions:
        raise _error(
            "query.unknown_region",
            f"the mesh has no region {name!r}",
            found=name,
            alternatives=tuple(sorted(regions)),
        )
    region = regions[name]
    path = directory / record["mesh"]["file"]
    try:
        mesh = read_gmsh(path)
    except MeshUnreadable as err:
        raise _unsupported(
            f"the regions of the mesh cannot be read: {path.name}: {err}",
            "query the whole mesh, without a region",
        ) from err
    dimension = read.dimension if region["kind"] == "domain" else read.dimension - 1
    group = mesh.groups.get((dimension, int(region["tag"])))
    if group is None:
        raise _unsupported(f"the mesh file has no physical group for {name!r}")
    to_result = _node_map(mesh, read.points)
    if region["kind"] == "domain":
        return Region(name, "domain", dimension, _domain(read, group, to_result))
    return Region(name, "boundary", dimension, _boundary(group, to_result))


def _node_map(mesh: GmshMesh, points: Any) -> dict[int, int]:
    """Map each node of the mesh file to the result point at the same place."""
    np, _ = _modules()
    tolerance = MATCH * _size(points)
    keys = {
        tuple(np.round(p / tolerance).astype(np.int64).tolist()): i for i, p in enumerate(points)
    }
    mapping: dict[int, int] = {}
    for tag, xyz in mesh.nodes.items():
        p = np.asarray(xyz)
        index = keys.get(tuple(np.round(p / tolerance).astype(np.int64).tolist()))
        if index is None:
            distances = np.linalg.norm(points - p, axis=1)
            nearest = int(np.argmin(distances))
            if distances[nearest] > tolerance:
                continue  # a node the result does not hold, such as one of an unused region
            index = nearest
        mapping[tag] = index
    return mapping


def _domain(read: Read, group: Any, to_result: dict[int, int]) -> list[Any]:
    np, _ = _modules()
    wanted: set[frozenset[int]] = set()
    for kind, nodes in group.elements:
        if kind not in GMSH_CELLS:
            raise _unsupported(f"the region's elements are of Gmsh type {kind}")
        corners = nodes[: GMSH_CELLS[kind] + 1]
        if any(c not in to_result for c in corners):
            raise _unsupported("the result has no value at some nodes of the region")
        wanted.add(frozenset(to_result[c] for c in corners))
    blocks = []
    for cells in read.cells:
        corners = cells.nodes[:, : cells.dimension + 1].tolist()
        keep = np.asarray([frozenset(c) in wanted for c in corners], dtype=bool)
        blocks.append(cells.nodes[keep])
    if sum(b.shape[0] for b in blocks) != len(wanted):
        raise _unsupported("the cells of the region do not all match cells of the result")
    return blocks


def _boundary(group: Any, to_result: dict[int, int]) -> list[Any]:
    np, _ = _modules()
    by_kind: dict[tuple[int, int], list[list[int]]] = {}
    for kind, nodes in group.elements:
        if kind not in GMSH_FACETS:
            raise _unsupported(f"the boundary's elements are of Gmsh type {kind}")
        if any(n not in to_result for n in nodes):
            raise _unsupported("the result has no value at some nodes of the boundary")
        by_kind.setdefault(GMSH_FACETS[kind], []).append([to_result[n] for n in nodes])
    return [np.asarray(rows, dtype=np.int64) for _, rows in sorted(by_kind.items())]


# --- the queries -----------------------------------------------------------------------


def _describe(field: FieldOf, read: Read, region: Region | None) -> dict[str, Any]:
    described: dict[str, Any] = {
        "field": field.name,
        "physics": field.physics,
        "unit": field.unit,
        "dimension": field.dimension,
        "components": _components(field, read),
        "time": read.time,
    }
    if region is not None:
        described["region"] = region.name
        described["region_kind"] = region.kind
    return described


def _components(field: FieldOf, read: Read) -> list[str]:
    names = COMPONENTS[field.rank]
    if len(names) != read.values.shape[1]:
        raise _unsupported(
            f"{field.name!r} has {read.values.shape[1]} components; a {field.rank} has {len(names)}"
        )
    return names


def _integral(region: Region, read: Read) -> Integral:
    parts = [integrate(read.points, read.values, region.dimension, b) for b in region.blocks]
    width = read.values.shape[1]
    return Integral(
        components=[sum(p.components[k] for p in parts) for k in range(width)],
        magnitude=(sum(p.magnitude or 0.0 for p in parts) if width == 3 else None),
        measure=sum(p.measure for p in parts),
    )


def _measure_unit(dimension: int) -> str:
    return "m" if dimension == 1 else f"m^{dimension}"


def stats(
    directory: Path,
    record: dict[str, Any],
    name: str | None,
    region: str | None,
    time: float | None,
) -> dict[str, Any]:
    """Return the minimum and maximum at the nodes, and the mean, of each component."""
    np, _ = _modules()
    field = _field(directory, record, name)
    data = read(field, time)
    where = region_of(directory, record, data, region)
    nodes = np.unique(np.concatenate([b.reshape(-1) for b in where.blocks]))
    if nodes.size == 0:
        raise _unsupported(f"the region {region!r} has no cells or facets in the result")
    integral = _integral(where, data)
    names = _components(field, data)
    columns: list[tuple[str, Any, float | None]] = [
        (n, data.values[nodes, k], integral.components[k]) for k, n in enumerate(names)
    ]
    if data.values.shape[1] == 3:
        columns.append(
            ("magnitude", np.linalg.norm(data.values[nodes], axis=1), integral.magnitude)
        )
    rows = []
    for component, values, total in columns:
        low, high = int(np.argmin(values)), int(np.argmax(values))
        rows.append(
            {
                "component": component,
                "min": float(values[low]),
                "min_at": [float(c) for c in data.points[nodes[low]]],
                "max": float(values[high]),
                "max_at": [float(c) for c in data.points[nodes[high]]],
                "mean": (
                    float(total) / integral.measure
                    if total is not None and integral.measure > 0
                    else None
                ),
            }
        )
    return {
        "query": "stats",
        **_describe(field, data, where),
        "nodes": int(nodes.size),
        "measure": integral.measure,
        "measure_unit": _measure_unit(where.dimension),
        "statistics": rows,
    }


def integral(
    directory: Path,
    record: dict[str, Any],
    name: str | None,
    region: str | None,
    time: float | None,
) -> dict[str, Any]:
    """Return the integral of each component over a region, a boundary or the whole mesh."""
    field = _field(directory, record, name)
    data = read(field, time)
    where = region_of(directory, record, data, region)
    total = _integral(where, data)
    names = _components(field, data)
    return {
        "query": "integral",
        **_describe(field, data, where),
        "measure": total.measure,
        "measure_unit": _measure_unit(where.dimension),
        "integral_unit": f"{field.unit}*{_measure_unit(where.dimension)}",
        "integrals": [
            {"component": n, "value": v} for n, v in zip(names, total.components, strict=True)
        ],
    }


def probe(
    directory: Path,
    record: dict[str, Any],
    name: str | None,
    point: list[float],
    time: float | None,
) -> dict[str, Any]:
    """Return the field at a point, interpolated in the cell that holds it."""
    np, _ = _modules()
    field = _field(directory, record, name)
    data = read(field, time)
    if len(point) not in (2, 3) or not all(math.isfinite(c) for c in point):
        raise _error(
            "query.invalid_request",
            "a point has two or three finite coordinates, in metres",
            found=", ".join(str(c) for c in point),
        )
    p = np.asarray([*point, 0.0][:3], dtype=float)
    values = interpolate(data, p)
    if values is None:
        distances = np.linalg.norm(data.points - p, axis=1)
        where = ", ".join(f"{c:.10g}" for c in p)
        raise _error(
            "query.point_outside_mesh",
            f"the point ({where}) is not in the mesh; its nearest node is "
            f"{float(np.min(distances)):.3g} m away",
            fix="give a point inside the geometry, in metres",
        )
    names = _components(field, data)
    return {
        "query": "probe",
        **_describe(field, data, None),
        "point": [float(c) for c in p],
        "values": [{"component": c, "value": float(v)} for c, v in zip(names, values, strict=True)],
    }


def interpolate(data: Read, p: Any) -> Any | None:
    """Return the components at ``p``, interpolated in its cell; None outside the mesh."""
    found = _locate(data, p)
    if found is None:
        return None
    cells, index, bary = found
    n, _ = shape(cells.dimension, cells.nodes.shape[1], bary[None, :])
    return n[0] @ data.values[cells.nodes[index]]


def _locate(data: Read, p: Any) -> tuple[Cells, int, Any] | None:
    """Find a cell holding ``p`` and its barycentric coordinates there."""
    np, _ = _modules()
    tolerance = MATCH * _size(data.points)
    for cells in data.cells:
        d = cells.dimension
        x = data.points[cells.nodes]  # cells x nodes x 3
        base = x[:, 0, :]
        axes = x[:, 1 : d + 1, :] - base[:, None, :]  # cells x d x 3
        gram = np.einsum("cdk,cek->cde", axes, axes)
        rhs = np.einsum("cdk,ck->cd", axes, p[None, :] - base)
        good = np.abs(np.linalg.det(gram)) > 0
        guess = np.zeros((x.shape[0], d))
        guess[good] = np.linalg.solve(gram[good], rhs[good][..., None])[..., 0]
        lam = np.concatenate([1 - guess.sum(axis=1, keepdims=True), guess], axis=1)
        candidates = np.flatnonzero(good & (lam.min(axis=1) > -0.25))
        order = candidates[np.argsort(-lam[candidates].min(axis=1))]
        for index in order.tolist():
            solved = _newton(x[index], d, guess[index], p, tolerance)
            if solved is not None:
                return cells, index, solved
    return None


def _newton(x: Any, d: int, start: Any, p: Any, tolerance: float) -> Any | None:
    """Invert the cell's map at ``p``; None when ``p`` is not in the cell."""
    np, _ = _modules()
    xi = start.copy()
    for _ in range(30):
        bary = np.concatenate([[1 - xi.sum()], xi])
        n, dn = shape(d, x.shape[0], bary[None, :])
        at = n[0] @ x
        jacobian = x.T @ dn[0]  # 3 x d
        residual = p - at
        if np.linalg.norm(residual) <= tolerance:
            break
        step, *_ = np.linalg.lstsq(jacobian, residual, rcond=None)
        xi = xi + step
    else:
        return None
    bary = np.concatenate([[1 - xi.sum()], xi])
    if np.linalg.norm(residual) > tolerance or bary.min() < -1e-9:
        return None
    return np.clip(bary, 0.0, 1.0) / np.clip(bary, 0.0, 1.0).sum()


def contents(directory: Path, record: dict[str, Any]) -> dict[str, Any]:
    """List what can be queried: the fields with their components and times, and the regions."""
    fields = fields_of(directory, record)
    listed = []
    for f in sorted(fields.values(), key=lambda f: f.name):
        listed.append(
            {
                "field": f.name,
                "physics": f.physics,
                "unit": f.unit,
                "dimension": f.dimension,
                "rank": f.rank,
                "components": COMPONENTS[f.rank],
                "times": _times(f.file) if f.file.is_file() else [],
            }
        )
    regions = (record.get("mesh") or {}).get("regions") or {}
    return {
        "query": "contents",
        "status": record["status"],
        "blocks": None,
        "fields": listed,
        "regions": [{"name": n, "kind": r["kind"]} for n, r in sorted(regions.items())],
    }


def block_of(record: dict[str, Any], kind: str, block: str | None) -> str | None:
    """Return the folder of the run a query is about: a block's of a coupled run, or None.

    None is the run itself: one of a single physics, or the ``contents`` of a coupled
    one, which lists its blocks.
    """
    blocks = record.get("blocks") or {}
    if block is None:
        if not blocks or kind == "contents":
            return None
        raise _error(
            "query.block_required",
            "the run is coupled: each physics block has its own results",
            alternatives=tuple(blocks),
            fix="name one of the blocks",
        )
    if block not in blocks:
        raise _error(
            "query.unknown_block",
            f"the run has no physics block {block!r} of its own"
            + ("" if blocks else ", since it is not a coupled run"),
            found=block,
            alternatives=tuple(blocks),
            fix=None if blocks else "leave the block out",
        )
    return str(blocks[block]["directory"])


def coupled_contents(record: dict[str, Any]) -> dict[str, Any]:
    """List the blocks of a coupled run; each one's own ``contents`` has its fields."""
    return {
        "query": "contents",
        "status": record["status"],
        "blocks": [
            {
                "block": name,
                "status": block["status"],
                "fields": sorted(
                    f["name"]
                    for file in record["results"]
                    if file.get("block") == name
                    for f in file["fields"]
                ),
            }
            for name, block in record["blocks"].items()
        ],
        "fields": [],
        "regions": [],
    }


def convergence(record: dict[str, Any]) -> dict[str, Any]:
    """Return the solver's convergence history and its engine messages, from ``run.json``."""
    diagnostics = record.get("diagnostics")
    if diagnostics is None:
        raise _error(
            "query.no_results",
            f"the run has no diagnostics: its status is {record.get('status')!r}",
            fix="query a run that reached its backend",
        )
    history = diagnostics.get("convergence", [])
    return {
        "query": "convergence",
        "status": record["status"],
        "converged": diagnostics.get("converged"),
        "records": len(history),
        "dofs": diagnostics.get("dofs", {}),
        "history": history,
        "messages": diagnostics.get("messages", []),
    }


def checks(record: dict[str, Any]) -> dict[str, Any]:
    """Return the checks made after the solve, from ``run.json`` (ADR 0077)."""
    made = record.get("post_solve")
    if made is None:
        raise _error(
            "query.no_results",
            f"the run has no checks after the solve: its status is {record.get('status')!r}",
            fix="query a run whose results were written",
        )
    return {
        "query": "checks",
        "status": record["status"],
        "passed": bool(made) and all(c["status"] == "passed" for c in made),
        "checks": made,
    }


def query(
    directory: Path,
    record: dict[str, Any],
    kind: str,
    *,
    field: str | None = None,
    region: str | None = None,
    point: list[float] | None = None,
    time: float | None = None,
) -> dict[str, Any]:
    """Answer one query on the run in ``directory`` whose record is ``record``."""
    if kind not in KINDS:
        raise _error(
            "query.invalid_request", f"there is no query {kind!r}", found=kind, alternatives=KINDS
        )
    unused = [
        name
        for name, value, takes in (
            ("field", field, ("stats", "probe", "integral")),
            ("region", region, ("stats", "integral")),
            ("point", point, ("probe",)),
            ("time", time, ("stats", "probe", "integral")),
        )
        if value is not None and kind not in takes
    ]
    if unused:
        raise _error(
            "query.invalid_request",
            f"a {kind} query takes no {', '.join(unused)}",
            fix=f"leave out {', '.join(unused)}",
        )
    if kind == "convergence":
        return convergence(record)
    if kind == "checks":
        return checks(record)
    if kind == "contents":
        return coupled_contents(record) if record.get("blocks") else contents(directory, record)
    if kind == "probe":
        if point is None:
            raise _error(
                "query.invalid_request", "a probe needs a point", fix="give a point, in metres"
            )
        return probe(directory, record, field, point, time)
    if kind == "stats":
        return stats(directory, record, field, region, time)
    return integral(directory, record, field, region, time)


register(
    ErrorCode(
        "query.invalid_request",
        "error",
        "The query is not one omsys answers, or lacks or has an argument it does not take.",
        "Ask for contents, stats, probe, integral, convergence or checks, with the arguments "
        "each takes.",
    ),
    ErrorCode(
        "query.no_results",
        "error",
        "The run has no results to query, or no diagnostics, since it did not get that far.",
        "Query a run that succeeded; a failed run still has its convergence history.",
    ),
    ErrorCode(
        "query.block_required",
        "error",
        "The run is coupled, and the query does not say which physics block it is about.",
        "Name one of the blocks listed; `contents` lists them too.",
    ),
    ErrorCode(
        "query.unknown_block",
        "error",
        "The run has no physics block of that name with results of its own.",
        "Use one of the blocks listed, or none for a run that is not coupled.",
    ),
    ErrorCode(
        "query.unknown_field",
        "error",
        "The run has no result field of that name.",
        "Use one of the fields listed; `contents` lists them.",
    ),
    ErrorCode(
        "query.unknown_region",
        "error",
        "The run's mesh has no region of that name.",
        "Use one of the regions listed; `contents` lists them.",
    ),
    ErrorCode(
        "query.no_step_at_time",
        "error",
        "The result file has no step at the time given.",
        "Give one of the times listed, in seconds, or leave the time out for the last step.",
    ),
    ErrorCode(
        "query.point_outside_mesh",
        "error",
        "The point is not inside the mesh.",
        "Give a point inside the geometry, in metres.",
    ),
    ErrorCode(
        "query.unsupported_result",
        "error",
        "The result or mesh file is in a form a query does not read, so it is refused "
        "rather than read approximately.",
        "Query a result of Lagrange lines, triangles or tetrahedra of order 1 or 2, in one "
        "piece; or query the whole mesh when its regions cannot be read.",
    ),
    ErrorCode(
        "query.reader_unavailable",
        "error",
        "Querying results needs numpy and h5py, which are not installed.",
        "Install omsys with its verify extra: pip install 'omsys[verify]'.",
    ),
)


__all__ = ["KINDS", "QueryError", "integrate", "query", "shape"]
