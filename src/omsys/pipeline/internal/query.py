"""Query a run's results: statistics, probes, integrals, convergence and checks (ADR 0075).

Reads the run's ``run.json``, its result files (VTKHDF) and, for a region, the mesh it
was solved on. A field is evaluated with the shape functions of its own cells,
Lagrange elements of order 1 or 2, curved ones included, so every number is the
written result or an integral or interpolation of it. Anything else is refused
with ``query.unsupported_result`` rather than approximated.

It needs numpy and h5py, the ``verify`` extra, except for the convergence history and
the checks.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from omsys.model.catalog import CATALOG_KEY, catalog_entries
from omsys.model.errors import ErrorCode, Issue, register
from omsys.model.units import UnitError, quantity_to_si

from .elements import BY_GMSH, BY_NODES, BY_VTK, READ, Kind
from .fields import ReaderUnavailable, UnsupportedResult, modules, read_field, rule, shape
from .histories import FORMAT as SYSTEM_FORMAT
from .histories import PHYSICS as DYNAMIC_SYSTEM
from .histories import History, read_history
from .msh import GmshMesh, MeshUnreadable, read_gmsh

KINDS = (
    "contents",
    "stats",
    "probe",
    "line",
    "integral",
    "history",
    "convergence",
    "checks",
)
"""What a query asks for."""

COMPONENTS = {
    "scalar": ["value"],
    "vector": ["x", "y", "z"],
    "tensor": ["xx", "xy", "xz", "yx", "yy", "yz", "zx", "zy", "zz"],
}
"""Component names, in the order result files hold them."""

Point = Sequence[float | str]
"""Two or three coordinates: numbers in metres, or quantities such as ``10 mm``."""

SAMPLES = 101
"""Places a line is read at, unless the query says how many."""
MOST_SAMPLES = 10_001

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
    if physics == DYNAMIC_SYSTEM:
        return "scalar"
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
    """Return a field that has values in space."""
    field = _any_field(directory, record, name)
    if field.physics == DYNAMIC_SYSTEM:
        raise _unsupported(
            f"{field.name!r} is a state of a dynamic system, which has no place in space",
            fix="ask for its `history`",
        )
    return field


def _any_field(directory: Path, record: dict[str, Any], name: str | None) -> FieldOf:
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

    @property
    def kind(self) -> Kind:
        """Return the kind of these cells."""
        return BY_NODES[(self.dimension, self.nodes.shape[1])]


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


def _states(path: Path) -> History:
    try:
        return read_history(path)
    except (OSError, ValueError) as err:
        raise _unsupported(f"{path.name} cannot be read: {err}") from err


def _times(path: Path) -> list[float]:
    if path.suffix == f".{SYSTEM_FORMAT}":
        return _states(path).times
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
    for (kind, count), _ in _groups(types, counts):
        if (kind, count) not in BY_VTK:
            raise _unsupported(
                f"{file.name} has cells of VTK type {kind} with {count} nodes; omsys reads {READ}"
            )
        d = BY_VTK[(kind, count)].dimension
        chosen = np.flatnonzero((types == kind) & (counts == count))
        index = offsets[chosen][:, None] + np.arange(count)[None, :]
        cells.append(Cells(dimension=d, nodes=np.asarray(raw.connectivity)[index]))
        dimension = max(dimension, d)
    top = [c for c in cells if c.dimension == dimension]
    points = np.asarray(raw.points, dtype=float)
    for c in top:
        _check_order(points, c)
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


def _check_order(points: Any, cells: Cells) -> None:
    """Refuse cells whose further nodes are not near the middle of their corners.

    The shape functions assume VTK's order of those nodes; a file in another order
    would otherwise be integrated wrongly without a sign.
    """
    np, _ = _modules()
    kind = cells.kind
    for i, between in enumerate(kind.middles):
        x = points[cells.nodes[:, between]]  # cells x corners x 3
        mid = points[cells.nodes[:, kind.corners + i]]
        off = np.linalg.norm(mid - x.mean(axis=1), axis=1)
        size = np.linalg.norm(x - x[:, :1], axis=2).max(axis=1)
        if np.any(off > 0.25 * size):
            raise _unsupported(
                "the nodes of the quadratic cells are not in VTK's order, so the field "
                "cannot be interpolated in them"
            )


# --- integration -----------------------------------------------------------------------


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
    at, weights = rule(dimension, nodes.shape[1])
    n, dn = shape(dimension, nodes.shape[1], at)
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
        corners = nodes[: BY_GMSH[kind].corners]
        if any(c not in to_result for c in corners):
            raise _unsupported("the result has no value at some nodes of the region")
        wanted.add(frozenset(to_result[c] for c in corners))
    blocks = []
    for cells in read.cells:
        corners = cells.nodes[:, : cells.kind.corners].tolist()
        keep = np.asarray([frozenset(c) in wanted for c in corners], dtype=bool)
        blocks.append(cells.nodes[keep])
    if sum(b.shape[0] for b in blocks) != len(wanted):
        raise _unsupported("the cells of the region do not all match cells of the result")
    return blocks


def _boundary(group: Any, to_result: dict[int, int]) -> list[Any]:
    np, _ = _modules()
    by_kind: dict[int, list[list[int]]] = {}
    for kind, nodes in group.elements:
        if any(n not in to_result for n in nodes):
            raise _unsupported("the result has no value at some nodes of the boundary")
        by_kind.setdefault(kind, []).append([to_result[n] for n in nodes])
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


def history(
    directory: Path,
    record: dict[str, Any],
    name: str | None,
    samples: int = SAMPLES,
    time: float | None = None,
) -> dict[str, Any]:
    """Return a state of a dynamic system over the time, and its extremes (ADR 0130)."""
    field = _any_field(directory, record, name)
    if field.physics != DYNAMIC_SYSTEM:
        raise _unsupported(
            f"{field.name!r} is a field in space, and `history` is of a state of a dynamic system",
            fix="ask for a `probe` at a `time`",
        )
    if not 2 <= samples <= MOST_SAMPLES:
        raise _error(
            "query.invalid_request",
            f"a history is read at 2 to {MOST_SAMPLES} samples",
            found=str(samples),
        )
    data = _states(field.file)
    values, count = data.values[field.name], len(data.times)
    if time is not None:
        found = data.at(field.name, time)
        if found is None:
            raise _error(
                "query.no_step_at_time",
                f"{field.file.name} has nothing written at t = {time:g} s",
                found=f"{time:g}",
                fix="give a written time; `solver.time.every` sets them",
            )
        shown, read_at = [time], [found]
    else:
        kept = min(samples, count)
        rows = [round(k * (count - 1) / (kept - 1)) for k in range(kept)]
        shown, read_at = [data.times[k] for k in rows], [values[k] for k in rows]
    low, high = min(values), max(values)
    return {
        "query": "history",
        "field": field.name,
        "physics": field.physics,
        "unit": field.unit,
        "dimension": field.dimension,
        "written": count,
        "times": shown,
        "values": read_at,
        "first": values[0],
        "last": values[-1],
        "min": low,
        "min_at": data.times[values.index(low)],
        "max": high,
        "max_at": data.times[values.index(high)],
        "mean": data.mean(field.name),
    }


def probe(
    directory: Path,
    record: dict[str, Any],
    name: str | None,
    points: Sequence[Point],
    time: float | None,
) -> dict[str, Any]:
    """Return the field at each point, interpolated in the cell that holds it."""
    field = _field(directory, record, name)
    places = [_place(point) for point in points]
    data = read(field, time)
    names = _components(field, data)
    at = locator(data)
    rows = []
    for p in places:
        found = at(p)
        if found is None:
            raise _error(
                "query.point_outside_mesh",
                f"the point {_written(p)} is not in the mesh; its nearest node is "
                f"{_distance(data, p):.3g} m away",
                found=_written(p),
                fix="give points inside the geometry",
            )
        rows.append(
            {
                "point": [float(c) for c in p],
                "values": [
                    {"component": c, "value": float(v)} for c, v in zip(names, found, strict=True)
                ],
            }
        )
    described = {"query": "probe", **_describe(field, data, None)}
    return {**described, **rows[0]} if len(rows) == 1 else {**described, "points": rows}


def _place(point: Point) -> Any:
    """Return a point's three coordinates in metres."""
    np, _ = _modules()
    try:
        place = [quantity_to_si(c, "length") for c in point]
    except UnitError as err:
        raise _error(
            "query.invalid_request",
            f"a coordinate is a number in metres or a length with its unit: {err}",
            found=", ".join(str(c) for c in point),
            fix="write it as 0.01 or 10 mm",
        ) from err
    if len(place) not in (2, 3):
        raise _error(
            "query.invalid_request",
            "a point has two or three coordinates",
            found=", ".join(str(c) for c in point),
        )
    return np.asarray([*place, 0.0][:3], dtype=float)


def _written(p: Any) -> str:
    return "(" + ", ".join(f"{c:.10g}" for c in p) + ") m"


def _distance(data: Read, p: Any) -> float:
    np, _ = _modules()
    return float(np.min(np.linalg.norm(data.points - p, axis=1)))


def line(
    directory: Path,
    record: dict[str, Any],
    name: str | None,
    start: Point,
    end: Point,
    samples: int,
    time: float | None,
) -> dict[str, Any]:
    """Return the field at evenly spaced points from ``start`` to ``end``, and its extremes.

    Where the line leaves the mesh, as across a hole, there is no value.
    """
    np, _ = _modules()
    field = _field(directory, record, name)
    if not 2 <= samples <= MOST_SAMPLES:
        raise _error(
            "query.invalid_request",
            f"a line is read at 2 to {MOST_SAMPLES} samples",
            found=str(samples),
        )
    first, last = _place(start), _place(end)
    length = float(np.linalg.norm(last - first))
    if length == 0:
        raise _error(
            "query.invalid_request",
            "the line's two ends are the same point",
            found=_written(first),
            fix="use `probe` for one point",
        )
    data = read(field, time)
    names = _components(field, data)
    at = locator(data)
    part = np.linspace(0.0, 1.0, samples)
    places = first * (1 - part)[:, None] + last * part[:, None]
    read_at = [at(p) for p in places]
    inside = [i for i, found in enumerate(read_at) if found is not None]
    if not inside:
        raise _error(
            "query.line_outside_mesh",
            f"none of the {samples} samples from {_written(first)} to {_written(last)} "
            "is in the mesh",
            fix="give a line through the geometry",
        )
    values = np.asarray([read_at[i] for i in inside])
    columns = list(zip(names, values.T, strict=True))
    if values.shape[1] == 3:
        columns.append(("magnitude", np.linalg.norm(values, axis=1)))
    rows = []
    for component, column in columns:
        low, high = int(np.argmin(column)), int(np.argmax(column))
        written: list[float | None] = [None] * samples
        for i, v in zip(inside, column.tolist(), strict=True):
            written[i] = v
        rows.append(
            {
                "component": component,
                "min": float(column[low]),
                "min_at": [float(c) for c in places[inside[low]]],
                "max": float(column[high]),
                "max_at": [float(c) for c in places[inside[high]]],
                "values": written,
            }
        )
    return {
        "query": "line",
        **_describe(field, data, None),
        "start": [float(c) for c in first],
        "end": [float(c) for c in last],
        "samples": samples,
        "outside": samples - len(inside),
        "distances": [float(d) for d in part * length],
        "profiles": rows,
    }


def interpolate(data: Read, p: Any) -> Any | None:
    """Return the components at ``p``, interpolated in its cell; None outside the mesh."""
    return locator(data)(p)


def locator(data: Read) -> Callable[[Any], Any | None]:
    """Return ``interpolate`` for many points of ``data``: what they share is computed once."""
    tolerance = MATCH * _size(data.points)
    searched = []
    for cells in data.cells:
        x = data.points[cells.nodes]  # cells x nodes x 3
        near = (_near_simplices if cells.kind.simplex else _near_boxes)(cells.kind, x, tolerance)
        searched.append((cells, x, near))

    def at(p: Any) -> Any | None:
        for cells, x, near in searched:
            for index, start in zip(*near(p), strict=True):
                found = _newton(cells.kind, x[index], start, p, tolerance)
                if found is not None:
                    n, _ = shape(cells.dimension, cells.nodes.shape[1], found[None, :])
                    return n[0] @ data.values[cells.nodes[index]]
        return None

    return at


Near = Callable[[Any], tuple[Any, Any]]
"""Returns the cells that may hold a point, the likeliest first, and where in each."""


def _near_simplices(kind: Kind, x: Any, tolerance: float) -> Near:
    """Choose cells by the barycentric coordinates in the simplex of their corners."""
    np, _ = _modules()
    d = kind.dimension
    base = x[:, 0, :]
    axes = x[:, 1 : d + 1, :] - base[:, None, :]  # cells x d x 3
    gram = np.einsum("cdk,cek->cde", axes, axes)
    good = np.flatnonzero(np.abs(np.linalg.det(gram)) > 0)
    inverse = np.linalg.solve(gram[good], axes[good])  # cells x d x 3

    def near(p: Any) -> tuple[Any, Any]:
        guess = np.einsum("cdk,ck->cd", inverse, p[None, :] - base[good])
        least = np.minimum(1 - guess.sum(axis=1), guess.min(axis=1))
        chosen = np.flatnonzero(least > -0.25)
        chosen = chosen[np.argsort(-least[chosen])]
        return good[chosen], guess[chosen]

    return near


def _near_boxes(kind: Kind, x: Any, tolerance: float) -> Near:
    """Choose cells by the box around their nodes, widened by a quarter for bulging sides.

    The map of a quadrilateral or hexahedron is not linear, so the search in each starts
    from its middle.
    """
    np, _ = _modules()
    low, high, centres = x.min(axis=1), x.max(axis=1), x.mean(axis=1)
    margin = 0.25 * (high - low).max(axis=1, keepdims=True) + tolerance
    low, high = low - margin, high + margin

    def near(p: Any) -> tuple[Any, Any]:
        chosen = np.flatnonzero(np.all((p >= low) & (p <= high), axis=1))
        chosen = chosen[np.argsort(np.linalg.norm(centres[chosen] - p, axis=1))]
        return chosen, np.full((chosen.size, kind.dimension), 0.5)

    return near


def _newton(kind: Kind, x: Any, start: Any, p: Any, tolerance: float) -> Any | None:
    """Invert the cell's map at ``p``; None when ``p`` is not in the cell."""
    np, _ = _modules()

    def given(xi: Any) -> Any:
        return np.concatenate([[1 - xi.sum()], xi]) if kind.simplex else xi

    xi = start.copy()
    for _ in range(30):
        n, dn = shape(kind.dimension, kind.nodes, given(xi)[None, :])
        at = n[0] @ x
        jacobian = x.T @ dn[0]  # 3 x d
        residual = p - at
        if np.linalg.norm(residual) <= tolerance:
            break
        step, *_ = np.linalg.lstsq(jacobian, residual, rcond=None)
        xi = xi + step
        if not kind.simplex:  # a map that is not linear may send a step far away
            xi = np.clip(xi, -0.5, 1.5)
    else:
        return None
    found = given(xi)
    if found.min() < -1e-9 or found.max() > 1 + 1e-9:
        return None
    found = np.clip(found, 0.0, 1.0)
    return found / found.sum() if kind.simplex else found


REGION_FACTS = ("measure", "elements", "low", "high", "quality")
"""What the mesher says of each region (ADR 0102)."""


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
        "problem": record.get("problem"),
        "fields": listed,
        "regions": [  # a record written before ADR 0102 has no more than their kind
            {"name": n, "kind": r["kind"], **{key: r.get(key) for key in REGION_FACTS}}
            for n, r in sorted(regions.items())
        ],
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
            "the run has several physics blocks, each with its own results",
            alternatives=tuple(blocks),
            fix="name one of the blocks",
        )
    if block not in blocks:
        raise _error(
            "query.unknown_block",
            f"the run has no physics block {block!r} of its own"
            + ("" if blocks else ", since it has one physics"),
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
        "problem": record.get("problem"),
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
        "assumptions": record.get("assumptions"),
        "credibility": record.get("credibility"),
    }


def query(
    directory: Path,
    record: dict[str, Any],
    kind: str,
    *,
    field: str | None = None,
    region: str | None = None,
    points: Sequence[Point] | None = None,
    start: Point | None = None,
    end: Point | None = None,
    samples: int | None = None,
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
            ("field", field, ("stats", "probe", "line", "integral", "history")),
            ("region", region, ("stats", "integral")),
            ("point", points, ("probe",)),
            ("start", start, ("line",)),
            ("end", end, ("line",)),
            ("samples", samples, ("line", "history")),
            ("time", time, ("stats", "probe", "line", "integral", "history")),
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
    if kind == "history":
        return history(directory, record, field, SAMPLES if samples is None else samples, time)
    if kind == "probe":
        if not points:
            raise _error("query.invalid_request", "a probe needs a point", fix="give a point")
        return probe(directory, record, field, points, time)
    if kind == "line":
        if start is None or end is None:
            raise _error(
                "query.invalid_request", "a line needs two ends", fix="give its `start` and `end`"
            )
        count = SAMPLES if samples is None else samples
        return line(directory, record, field, start, end, count, time)
    if kind == "stats":
        return stats(directory, record, field, region, time)
    return integral(directory, record, field, region, time)


register(
    ErrorCode(
        "query.invalid_request",
        "error",
        "The query is not one omsys answers, or lacks or has an argument it does not take.",
        "Ask for contents, stats, probe, line, integral, history, convergence or checks, with the "
        "arguments each takes.",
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
        "The run has several physics blocks, and the query does not say which it is about.",
        "Name one of the blocks listed; `contents` lists them too.",
    ),
    ErrorCode(
        "query.unknown_block",
        "error",
        "The run has no physics block of that name with results of its own.",
        "Use one of the blocks listed, or none for a run of one physics.",
    ),
    ErrorCode(
        "query.unknown_field",
        "error",
        "The run has no result field of that name.",
        "Use one of the fields listed; `contents` lists them.",
    ),
    ErrorCode(
        "query.component_required",
        "error",
        "A tensor has no single value to draw.",
        "Name one of the components listed, such as `xx`.",
    ),
    ErrorCode(
        "query.unknown_component",
        "error",
        "The field has no component of that name.",
        "Use one of the components listed, or none for a scalar or a vector's magnitude.",
    ),
    ErrorCode(
        "query.unknown_view",
        "error",
        "The mesh cannot be seen that way.",
        "Use `outside` or `inside` for a mesh in three dimensions, and none for one in two.",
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
        "Give a point inside the geometry; a number without a unit is in metres.",
    ),
    ErrorCode(
        "query.line_outside_mesh",
        "error",
        "No sample of the line is inside the mesh.",
        "Give a line through the geometry; a number without a unit is in metres.",
    ),
    ErrorCode(
        "query.unsupported_result",
        "error",
        "The result or mesh file is in a form a query does not read, so it is refused "
        "rather than read approximately.",
        "Query a result on cells of order 1 or 2 (triangles, quadrilaterals, tetrahedra, "
        "hexahedra), in one piece; or query the whole mesh when its regions cannot be read.",
    ),
    ErrorCode(
        "query.reader_unavailable",
        "error",
        "Querying results needs numpy and h5py, which are not installed.",
        "Install omsys with its verify extra: pip install 'omsys[verify]'.",
    ),
)


__all__ = ["KINDS", "QueryError", "integrate", "query"]
