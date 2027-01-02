"""Build a mesh with named regions with Gmsh, in Gmsh's own environment (ADR 0054)."""

from __future__ import annotations

import importlib.metadata
import itertools
import math
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from omsys.adapters.environments import environment_python
from omsys.model.errors import ErrorCode, Issue, register
from omsys.model.generated import plain
from omsys.model.shapes import SIDES, parts_of
from omsys.pipeline.interfaces import (
    CONTRACT_VERSION,
    ElementQuality,
    Geometry,
    GeometryEntity,
    GeometryOutcome,
    Mesh,
    MesherManifest,
    MeshOutcome,
    MeshRefinement,
    MeshRegion,
    SICase,
)

if TYPE_CHECKING:
    from types import ModuleType

GMSH_MESHER = "omsys.adapters.gmsh:GmshMesher"
"""The factory the runner uses to make the mesher in Gmsh's environment."""

Kind = Literal["domain", "boundary"]

SAMPLES = 16
"""Steps along each parameter of a curve or curved surface when looking where it goes."""

COARSEST = 2.0
"""The mean edge on a refined region, over the size asked for, above which it is not refined.
Gmsh's own edges scatter around the size; twice as long only happens when it is not applied."""

NO_SIZE = 1e21
"""Gmsh's word for a point without a size is 0, or a number above this."""

POOR = 0.1
"""The quality below which an element is badly shaped (ADR 0102): a triangle with two equal
sides has it when the angle between them is 3.3 degrees."""

UNCHANGED = 1e-9
"""The change of the area or volume, over the whole, below which a part had no effect."""

SHARED = 1e-6
"""The area a boundary shares with a side, over the smaller one, above which it lies on it."""

FLAT = 1e-10
"""The quality below which an element has no area or volume to speak of."""


def gmsh_environment_python() -> list[str]:
    """Return the command that starts Python in Gmsh's environment.

    ``OMSYS_GMSH_PYTHON`` names it; otherwise the ``gmsh`` pixi environment of this
    checkout, if installed; otherwise the current interpreter, which is a separate
    process from omsys's own and so keeps Gmsh out of it.
    """
    return environment_python("gmsh", "OMSYS_GMSH_PYTHON")


@dataclass
class _Region:
    kind: Kind
    entities: list[int]


class GmshMesher:
    """The ``Mesher`` implementation with Gmsh; run it only through the runner."""

    def capabilities(self) -> MesherManifest:
        """Return what this mesher can build."""
        return MesherManifest(
            name="gmsh",
            version=_gmsh_version(),
            contract=CONTRACT_VERSION,
            geometry=[*SIDES, "combined", "template", "step", "geo", "mesh_file"],
            formats=["msh4"],
        )

    def mesh(self, case: SICase, directory: Path) -> MeshOutcome:
        """Build the geometry, assign named regions and write ``mesh.msh``."""
        with _gmsh() as gmsh:
            return _Builder(gmsh, case).build(directory)

    def inspect(self, case: SICase) -> GeometryOutcome:
        """Build the geometry and list its domains and their boundaries (ADR 0103)."""
        with _gmsh() as gmsh:
            return _Builder(gmsh, case).inspect()


@contextmanager
def _gmsh() -> Iterator[ModuleType]:
    """Start Gmsh with an empty model, and end it."""
    import gmsh

    gmsh.initialize([], readConfigFiles=False, interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 1)
        gmsh.option.setNumber("General.Verbosity", 2)
        # A STEP file states its unit, which Gmsh would otherwise leave out (ADR 0100).
        gmsh.option.setString("Geometry.OCCTargetUnit", "M")
        gmsh.model.add("omsys")
        yield gmsh
    finally:
        gmsh.finalize()


def _gmsh_version() -> str:
    try:
        return importlib.metadata.version("gmsh")
    except importlib.metadata.PackageNotFoundError:
        import gmsh

        return str(gmsh.__version__)


class _Builder:
    def __init__(self, gmsh: ModuleType, case: SICase) -> None:
        self.gmsh = gmsh
        self.case = case
        self.issues: list[Issue] = []
        self.dim = 0
        self.file_groups: dict[str, tuple[int, list[int]]] = {}
        self.points: dict[tuple[int, int], list[list[float]]] = {}
        """Points of each entity looked at, by dimension and tag."""
        self.sides: dict[str, list[int]] = {}
        """The boundaries of a built-in shape by name."""
        self.sized_points = False
        """Whether the geometry's points get ``mesh.size``: shapes and STEP files, whose
        points carry Gmsh's own default sizes; a ``.geo`` file keeps the sizes it sets."""

    # --- geometry -----------------------------------------------------------------

    def _open(self) -> bool:
        """Read the geometry or the mesh file, with its groups; False, with the issues, if not."""
        gmsh = self.gmsh
        mesh_section = self.case.case.mesh.root
        if hasattr(mesh_section, "generator"):
            self._geometry()
        else:
            path = self.case.resolve(plain(mesh_section.file))
            if path.is_file():
                gmsh.open(str(path))
            else:
                self._missing_file(path, "/mesh/file")
        if self.issues:
            return False
        self.dim = max((d for d, _ in gmsh.model.getEntities()), default=0)
        if self.dim < 2:
            self.issues.append(
                Issue("mesh.no_domain", "", "the geometry has no surface or volume to mesh")
            )
            return False
        self._read_file_groups()
        return True

    def inspect(self) -> GeometryOutcome:
        if not self._open():
            return GeometryOutcome(geometry=None, issues=self.issues)
        named = self._regions()
        entities = [
            self._entity(kind, tag, named)
            for kind in ("domain", "boundary")
            for _, tag in self.gmsh.model.getEntities(self._dim(kind))
        ]
        dimension: Literal[2, 3] = 2 if self.dim == 2 else 3
        return GeometryOutcome(
            geometry=Geometry(dimension=dimension, entities=entities), issues=self.issues
        )

    def _entity(self, kind: Kind, tag: int, named: dict[str, _Region]) -> GeometryEntity:
        """Return what the geometry says of one entity (ADR 0103)."""
        model, dim = self.gmsh.model, self._dim(kind)
        points = self._points(dim, tag)
        measure = centre = normal = flat = None
        if (dim, tag) in model.occ.getEntities(dim):
            measure = float(model.occ.getMass(dim, tag))
            centre = [float(c) for c in model.occ.getCenterOfMass(dim, tag)[: self.dim]]
        elif "Discrete" in model.getType(dim, tag):  # a mesh file: its elements are all it has
            measure = self._facts("", _Region(kind, [tag]), 1).measure
        elif dim == 1:
            measure = self._span(1, tag)
        beside: list[int] = []
        if kind == "boundary":
            beside = sorted(int(t) for t in model.getAdjacencies(dim, tag)[0])
            normal = self._normal(points)
            flat = normal is not None
        return GeometryEntity(
            kind=kind,
            tag=tag,
            regions=sorted(n for n, r in named.items() if r.kind == kind and tag in r.entities),
            low=[_clean(min(p[i] for p in points)) for i in range(self.dim)],
            high=[_clean(max(p[i] for p in points)) for i in range(self.dim)],
            measure=measure,
            centre=centre,
            normal=normal,
            flat=flat,
            beside=beside,
        )

    def _normal(self, points: list[list[float]]) -> list[float] | None:
        """Return the normal of the line or plane through a boundary's points, if they are on one.

        Its sign has no meaning: the first coordinate that is not zero is positive.
        """
        a = points[0]
        b = max(points, key=lambda p: math.dist(a, p))
        along = [q - p for p, q in zip(a, b, strict=True)]
        if self.dim == 2:
            normal = [-along[1], along[0], 0.0]
        else:
            crosses = [
                [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]]
                for u, v in ((along, [q - p for p, q in zip(a, c, strict=True)]) for c in points)
            ]
            normal = max(crosses, key=lambda n: math.hypot(*n))
        length = math.hypot(*normal)
        if length == 0:
            return None
        normal = [n / length for n in normal]
        normal = [0.0 if abs(n) < 1e-12 else n for n in normal]
        sign = next(math.copysign(1.0, n) for n in normal if n)
        if any(
            abs(sum(n * (q - p) for n, p, q in zip(normal, a, c, strict=True))) > self._tolerance
            for c in points
        ):
            return None
        return [sign * n + 0.0 for n in normal[: self.dim]]

    def build(self, directory: Path) -> MeshOutcome:
        gmsh = self.gmsh
        mesh_section = self.case.case.mesh.root
        generate = hasattr(mesh_section, "generator")
        made: list[MeshRefinement] = []
        if not self._open():
            return MeshOutcome(mesh=None, issues=self.issues)
        regions = self._regions()
        self._check_references(regions)
        if any(issue.severity == "error" for issue in self.issues):
            return MeshOutcome(mesh=None, issues=self.issues)
        everywhere = regions  # before a coupled block keeps its own: finer on both its sides
        regions = self._own(regions)
        if any(issue.severity == "error" for issue in self.issues):
            return MeshOutcome(mesh=None, issues=self.issues)
        groups = self._groups(regions)
        if groups is None:
            return MeshOutcome(mesh=None, issues=self.issues)
        tags = self._physical_groups(regions, groups)
        if generate:
            size = float(plain(mesh_section.size))  # type: ignore[union-attr]
            gmsh.option.setNumber("Mesh.MeshSizeMax", size)
            gmsh.option.setNumber("Mesh.MeshSizeMin", 0.0)
            gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 0)
            self._size_points(size)
            refinements = mesh_section.refine or []  # type: ignore[union-attr]
            if refinements:
                self._refine(refinements, everywhere, size)
                if self.issues:
                    return MeshOutcome(mesh=None, issues=self.issues)
            gmsh.model.mesh.generate(self.dim)
            made = self._refinements(refinements, everywhere)
            if self.issues:
                return MeshOutcome(mesh=None, issues=self.issues)
            order = mesh_section.order or 1  # type: ignore[union-attr]
            if order > 1:
                gmsh.model.mesh.setOrder(order)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "mesh.msh"
        gmsh.option.setNumber("Mesh.MshFileVersion", 4.1)
        gmsh.option.setNumber("Mesh.SaveAll", 0)
        gmsh.write(str(path))
        nodes, cells = self._size(regions)
        facts = {name: self._facts(name, regions[name], tags[name]) for name in sorted(tags)}
        if any(issue.severity == "error" for issue in self.issues):
            return MeshOutcome(mesh=None, issues=self.issues)
        return MeshOutcome(
            mesh=Mesh(
                path=path,
                format="msh4",
                dimension=2 if self.dim == 2 else 3,
                regions=facts,
                nodes=nodes,
                cells=cells,
                refinements=made,
            ),
            issues=self.issues,
        )

    def _size_points(self, size: float) -> None:
        """Give ``size`` to the points that have none of their own.

        Gmsh would take a tenth of the model's diagonal there, silently, as the largest
        size. A .geo file keeps the sizes it sets.
        """
        points = self.gmsh.model.getEntities(0)
        if not self.sized_points and points:
            own = self.gmsh.model.mesh.getSizes(points)
            kept = [p for p, s in zip(points, own, strict=True) if 0 < s < NO_SIZE]
            points = [p for p in points if p not in kept]
            self.sized_points = not kept
        if points:
            self.gmsh.model.mesh.setSize(points, size)

    # --- finer near regions -----------------------------------------------------------

    def _refine(self, refinements: Iterable[Any], regions: dict[str, _Region], size: float) -> None:
        """Have the element size grow from that of each refinement to ``size`` (ADR 0101)."""
        field = self.gmsh.model.mesh.field
        if len(field.list()):
            self.issues.append(
                Issue(
                    "mesh.file_has_fields",
                    "/mesh/refine",
                    "the .geo file sets element sizes with fields of its own, which `refine` "
                    "would replace",
                    fix="give the sizes in one place: remove the fields from the file, or "
                    "`refine` from the case",
                )
            )
            return
        fields = []
        for refinement in refinements:
            fine, distance = float(plain(refinement.size)), float(plain(refinement.distance))
            region = regions[plain(refinement.near)]
            dim = self._dim(region.kind)
            if region.kind == "domain":  # everywhere in it; the distance is to its boundary
                constant = field.add("Constant")
                names = "SurfacesList" if dim == 2 else "VolumesList"
                field.setNumbers(constant, names, region.entities)
                field.setNumber(constant, "VIn", fine)
                field.setNumber(constant, "VOut", size)
                fields.append(constant)
                around = self.gmsh.model.getBoundary(
                    [(dim, e) for e in region.entities], combined=False, oriented=False
                )
                entities = sorted({abs(tag) for _, tag in around})
                dim -= 1
            else:
                entities = region.entities
            # Gmsh measures the distance to points it spreads over each entity. They lie at
            # most `spacing` apart, so the distance is at most that much too long: starting
            # the growth that much later keeps every size at or below the one asked for.
            extent = max(self._span(dim, e) for e in entities)
            samples = max(20, math.ceil(2 * extent / fine))
            spacing = extent / samples
            away = field.add("Distance")
            field.setNumbers(away, "CurvesList" if dim == 1 else "SurfacesList", entities)
            field.setNumber(away, "Sampling", samples)
            growing = field.add("Threshold")
            field.setNumber(growing, "InField", away)
            field.setNumber(growing, "SizeMin", fine)
            field.setNumber(growing, "SizeMax", size)
            field.setNumber(growing, "DistMin", spacing)
            field.setNumber(growing, "DistMax", spacing + distance)
            fields.append(growing)
        smallest = field.add("Min")
        field.setNumbers(smallest, "FieldsList", fields)
        field.setAsBackgroundMesh(smallest)
        if self.sized_points:
            # The field says the size everywhere. A .geo file's own point sizes still reach
            # inside from the boundary, as without `refine`; the smaller of the two counts.
            self.gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 0)

    def _span(self, dim: int, tag: int) -> float:
        """Return the length of a curve, or the diagonal of the box around a surface."""
        if dim > 1:
            return _extent(self._points(dim, tag))
        (low,), (high,) = self.gmsh.model.getParametrizationBounds(1, tag)
        steps = [low + (high - low) * k / (8 * SAMPLES) for k in range(8 * SAMPLES + 1)]
        points = _triples(self.gmsh.model.getValue(1, tag, steps))
        return math.fsum(math.dist(a, b) for a, b in itertools.pairwise(points))

    def _refinements(
        self, refinements: Iterable[Any], regions: dict[str, _Region]
    ) -> list[MeshRefinement]:
        """Measure the mesh made near each region, and check that it is as fine as asked."""
        made = []
        for i, refinement in enumerate(refinements):
            near, size = plain(refinement.near), float(plain(refinement.size))
            edge = self._mean_edge(regions[near])
            if edge > COARSEST * size:
                self.issues.append(
                    Issue(
                        "mesh.not_refined",
                        f"/mesh/refine/{i}",
                        f"the element edges on {near!r} are {edge:g} m long on average, for a "
                        f"size of {size:g} m",
                        expected=f"{size:g} m",
                        found=f"{edge:g} m",
                        fix="a .geo file that fixes the number of elements, such as with "
                        "Transfinite, takes no size: change it in the file",
                    )
                )
            distance = float(plain(refinement.distance))
            made.append(MeshRefinement(near=near, size=size, distance=distance, edge=edge))
        return made

    def _mean_edge(self, region: _Region) -> float:
        """Return the mean length of the edges of a region's elements."""
        mesh = self.gmsh.model.mesh
        dim = self._dim(region.kind)
        edges: set[tuple[int, int]] = set()
        at: dict[int, list[float]] = {}
        for entity in region.entities:
            tags, coordinates, _ = mesh.getNodes(dim, entity, includeBoundary=True)
            at.update(zip((int(t) for t in tags), _triples(coordinates), strict=True))
            for kind, _, nodes in zip(*mesh.getElements(dim, entity), strict=True):
                ends = nodes if dim == 1 else mesh.getElementEdgeNodes(kind, entity, primary=True)
                pairs = [int(n) for n in ends]
                edges.update(
                    (min(a, b), max(a, b)) for a, b in zip(pairs[::2], pairs[1::2], strict=True)
                )
        return math.fsum(math.dist(at[a], at[b]) for a, b in edges) / len(edges)

    def _facts(self, name: str, region: _Region, tag: int) -> MeshRegion:
        """Return what a region turned out to be in the mesh: its size and extent (ADR 0102).

        For a domain it includes the shape of the elements, and it is an error when one is
        flat or folded over: the solution is meaningless there.
        """
        import numpy as np

        mesh = self.gmsh.model.mesh
        dim = self._dim(region.kind)
        measure, count, folded = 0.0, 0, 0
        points, shapes = [], []
        for entity in region.entities:
            points.append(mesh.getNodes(dim, entity, includeBoundary=True)[1].reshape(-1, 3))
            for kind, cells, _ in zip(*mesh.getElements(dim, entity), strict=True):
                count += len(cells)
                _, _, order, corners, nodes, _ = mesh.getElementProperties(kind)
                places, weights = mesh.getIntegrationPoints(kind, f"Gauss{2 * order + 2}")
                sizes = mesh.getJacobians(kind, places, entity)[1].reshape(-1, len(weights))
                measure += float(np.sum(np.abs(sizes) @ np.asarray(weights)))
                if region.kind == "boundary":
                    continue
                shape = np.abs(mesh.getElementQualities(cells, "minSICN"))
                # The sign of the map at the nodes: it changes inside an element folded over.
                local = np.zeros((corners, 3))
                local[:, :dim] = np.reshape(nodes, (corners, dim))
                jacobians = mesh.getJacobians(kind, local.ravel(), entity)[0].reshape(-1, 3, 3)
                signs = np.linalg.det(jacobians[:, :dim, :dim]).reshape(-1, corners)
                turned = signs.min(axis=1) * signs.max(axis=1) <= 0
                folded += int(np.count_nonzero(turned | (shape < FLAT)))
                shapes.append(shape)
        quality = None
        if shapes:
            shape = np.clip(np.concatenate(shapes), 0, 1)
            poor = int(np.count_nonzero(shape < POOR))
            quality = ElementQuality(
                minimum=float(shape.min()),
                percentile_5=float(np.percentile(shape, 5)),
                median=float(np.median(shape)),
                poor=poor,
                threshold=POOR,
            )
            self._shape_issues(name, count, folded, quality)
        nodes_at = np.concatenate(points)[:, : self.dim]
        return MeshRegion(
            kind=region.kind,
            tag=tag,
            measure=measure,
            elements=count,
            low=[float(v) for v in nodes_at.min(axis=0)],
            high=[float(v) for v in nodes_at.max(axis=0)],
            quality=quality,
        )

    def _shape_issues(self, name: str, count: int, folded: int, quality: ElementQuality) -> None:
        if folded:
            self.issues.append(
                Issue(
                    "mesh.inverted_elements",
                    "/mesh",
                    f"{folded} of the {count} elements of {name!r} are flat or folded over",
                    found=str(folded),
                    expected="0",
                    fix="use a smaller mesh size where the geometry is thin or curved, or "
                    "`order: 1`; for a mesh file, make the mesh again",
                )
            )
        elif quality.poor:
            self.issues.append(
                Issue(
                    "mesh.poor_elements",
                    "/mesh",
                    f"{quality.poor} of the {count} elements of {name!r} are badly shaped: their "
                    f"quality is below {POOR:g}, the lowest {quality.minimum:.2g}",
                    found=f"{quality.minimum:.2g}",
                    expected=f"at least {POOR:g}",
                    fix="use a smaller mesh size near thin parts, or remove tiny edges and "
                    "gaps from the geometry",
                )
            )

    def _size(self, regions: dict[str, _Region]) -> tuple[int, int]:
        """Return the numbers of nodes and cells in the file."""
        mesh = self.gmsh.model.mesh
        if self.case.coupling is None:
            _, cells, _ = mesh.getElements(self.dim)
            return len(mesh.getNodes()[0]), sum(len(t) for t in cells)
        nodes: set[int] = set()
        count = 0
        for entity in {e for r in regions.values() if r.kind == "domain" for e in r.entities}:
            _, cells, found = mesh.getElements(self.dim, entity)
            count += sum(len(t) for t in cells)
            nodes.update(int(n) for block in found for n in block)
        return len(nodes), count

    def _geometry(self) -> None:
        gmsh = self.gmsh
        if self.case.case.geometry is None:
            self.issues.append(
                Issue("model.geometry_required", "", "a generated mesh needs a geometry")
            )
            return
        geometry = self.case.case.geometry.root
        if not hasattr(geometry, "file"):
            given = geometry.model_dump(exclude_none=True)
            if "template" in given:
                self._template(given)
            else:
                self._shapes(given)
            self.sized_points = True
            return
        path = self.case.resolve(plain(geometry.file))
        if not path.is_file():
            self._missing_file(path, "/geometry/file")
            return
        if path.suffix.lower() == ".geo":
            gmsh.open(str(path))
        else:
            gmsh.model.occ.importShapes(str(path))
            gmsh.model.occ.synchronize()
            self.sized_points = True

    # --- built-in shapes ------------------------------------------------------------

    def _shape(self, shape: dict[str, Any]) -> tuple[int, int]:
        """Make one shape, and return its dimension and tag."""
        occ = self.gmsh.model.occ
        if "min" in shape:
            low, high = ([float(v) for v in shape[end]] for end in ("min", "max"))
            size = [h - lo for lo, h in zip(low, high, strict=True)]
            if shape["shape"] == "rectangle":
                return 2, occ.addRectangle(low[0], low[1], 0.0, *size)
            return 3, occ.addBox(*low, *size)
        radius = float(shape["radius"])
        if shape["shape"] == "disk":
            return 2, occ.addDisk(*(float(v) for v in shape["centre"]), 0.0, radius, radius)
        start, end = ([float(v) for v in shape[k]] for k in ("start", "end"))
        return 3, occ.addCylinder(*start, *(b - a for a, b in zip(start, end, strict=True)), radius)

    def _sides(self, shape: dict[str, Any], dim: int, tag: int) -> dict[str, int]:
        """Return the boundary that is each side of a shape on its own."""
        occ = self.gmsh.model.occ
        faces = [t for _, t in self.gmsh.model.getBoundary([(dim, tag)], oriented=False)]
        if len(SIDES[shape["shape"]]) == 1:
            return {SIDES[shape["shape"]][0]: faces[0]}
        at = {t: occ.getCenterOfMass(dim - 1, t) for t in faces}
        found = {}
        if "min" in shape:
            for axis, letter in enumerate("xyz"[:dim]):
                found[f"{letter}min"] = min(faces, key=lambda t: at[t][axis])
                found[f"{letter}max"] = max(faces, key=lambda t: at[t][axis])
            return found
        for name in ("start", "end"):
            centre = [float(v) for v in shape[name]]
            found[name] = min(faces, key=lambda t: math.dist(at[t], centre))
        found["side"] = next(t for t in faces if t not in found.values())
        return found

    def _shapes(self, geometry: dict[str, Any]) -> None:
        """Make the shape, or put the parts together in their order (ADR 0117)."""
        occ = self.gmsh.model.occ
        parts = parts_of(geometry)
        if not parts:
            dim, tag = self._shape(geometry)
            occ.synchronize()
            self.sides = {n: [t] for n, t in self._sides(geometry, dim, tag).items()}
            return
        whole = [self._shape(parts[0][2])]
        dim = whole[0][0]
        for i, (name, operation, shape) in enumerate(parts[1:], 1):
            before = math.fsum(occ.getMass(*e) for e in whole)
            combine = {"add": occ.fuse, "subtract": occ.cut, "intersect": occ.intersect}[operation]
            whole = [e for e in combine(whole, [self._shape(shape)])[0] if e[0] == dim]
            after = math.fsum(occ.getMass(*e) for e in whole)
            pointer = f"/geometry/parts/{i}/{operation}"
            if not whole:
                self.issues.append(
                    Issue("mesh.empty_shape", pointer, f"nothing is left after {name!r}")
                )
                return
            if abs(after - before) <= UNCHANGED * before:
                self.issues.append(
                    Issue(
                        "mesh.part_without_effect",
                        pointer,
                        f"the geometry is the same with and without {name!r}",
                        fix="check the coordinates: a part to add lies inside the others, one to "
                        "subtract is outside them, or one to intersect holds them all",
                    )
                )
                return
        occ.synchronize()
        faces = self.gmsh.model.getBoundary(whole, oriented=False)
        for name, _, shape in parts:
            self._name_sides(name, shape, faces)

    def _name_sides(self, name: str, shape: dict[str, Any], faces: list[tuple[int, int]]) -> None:
        """Find the boundaries that lie on the sides of a part: those that share an area with it."""
        occ = self.gmsh.model.occ
        part = self._shape(shape)
        occ.synchronize()
        sides = self._sides(shape, *part)
        for side, tag in sides.items():
            own = (part[0] - 1, tag)
            size = occ.getMass(*own)
            found = []
            for face in faces:
                _, (one, other) = occ.intersect([face], [own], removeObject=False, removeTool=False)
                # Gmsh's list of results leaves out one that was there before; its maps do not.
                shared = math.fsum(occ.getMass(*e) for e in set(one) & set(other))
                if shared > SHARED * min(size, occ.getMass(*face)):
                    found.append(face[1])
                made = {*one, *other} - {*faces, *((own[0], t) for t in sides.values())}
                occ.remove(sorted(made), recursive=True)
            if found:
                self.sides[f"{name}_{side}"] = found
        occ.remove([part], recursive=True)
        occ.synchronize()

    # --- templates (ADR 0123) -------------------------------------------------------

    def _template(self, given: dict[str, Any]) -> None:
        """Draw a template; each of its curves has its name."""
        occ = self.gmsh.model.occ
        size = {k: float(v) for k, v in given.items() if k not in ("template", "part")}
        if given["template"] == "plate_with_hole":
            w, h, r = size["width"] / 2, size["height"] / 2, size["hole_radius"]
            if given["part"] == "quarter":
                outline = self._outline(
                    [(r, 0.0), (w, 0.0), (w, h), (0.0, h), (0.0, r)],
                    ["y_symmetry", "right", "top", "x_symmetry", "hole"],
                    {"hole": (0.0, 0.0)},
                )
                occ.addPlaneSurface([outline])
            else:
                outline = self._outline(
                    [(-w, -h), (w, -h), (w, h), (-w, h)], ["bottom", "right", "top", "left"]
                )
                circle = occ.addCircle(0, 0, 0, r)
                self.sides["hole"] = [circle]
                occ.addPlaneSurface([outline, occ.addCurveLoop([circle])])
        elif given["template"] == "l_bracket":
            high, long = size["height"], size["length"]
            t, r = size["thickness"], size["fillet_radius"]
            outline = self._outline(
                [
                    (0.0, 0.0),
                    (long, 0.0),
                    (long, t),
                    (t + r, t),
                    (t, t + r),
                    (t, high),
                    (0.0, high),
                ],
                ["base", "tip", "inner_horizontal", "fillet", "inner_vertical", "top", "back"],
                {"fillet": (t + r, t + r)},
            )
            occ.addPlaneSurface([outline])
        else:
            a, b, angle = size["inner_radius"], size["outer_radius"], size["angle"]
            # an arc spans less than half a turn, so each is drawn in three
            ways = [(math.cos(angle * k / 3), math.sin(angle * k / 3)) for k in range(4)]
            outline = self._outline(
                [(r * c, r * s) for r, turn in ((b, ways), (a, ways[::-1])) for c, s in turn],
                ["outer", "outer", "outer", "end", "inner", "inner", "inner", "start"],
                {"outer": (0.0, 0.0), "inner": (0.0, 0.0)},
            )
            occ.addPlaneSurface([outline])
        occ.synchronize()

    def _outline(
        self,
        corners: list[tuple[float, float]],
        names: list[str],
        centres: dict[str, tuple[float, float]] | None = None,
    ) -> int:
        """Join each corner to the next, in a line or an arc about its centre, and name it."""
        occ = self.gmsh.model.occ
        points = [occ.addPoint(x, y, 0.0) for x, y in corners]
        curves = []
        for start, end, name in zip(points, points[1:] + points[:1], names, strict=True):
            if centres and name in centres:
                middle = occ.addPoint(*centres[name], 0.0)
                curve = occ.addCircleArc(start, middle, end)
                occ.remove([(0, middle)])
            else:
                curve = occ.addLine(start, end)
            self.sides.setdefault(name, []).append(curve)
            curves.append(curve)
        return int(occ.addCurveLoop(curves))

    def _missing_file(self, path: Path, pointer: str) -> MeshOutcome:
        self.issues.append(
            Issue(
                "mesh.file_not_found",
                pointer,
                f"no file {path}",
                found=str(path),
                fix="give the path relative to the case file",
            )
        )
        return MeshOutcome(mesh=None, issues=self.issues)

    # --- regions --------------------------------------------------------------------

    def _kind(self, dim: int) -> Kind | None:
        if dim == self.dim:
            return "domain"
        if dim == self.dim - 1:
            return "boundary"
        return None

    def _dim(self, kind: Kind) -> int:
        return self.dim if kind == "domain" else self.dim - 1

    def _read_file_groups(self) -> None:
        gmsh = self.gmsh
        for dim, tag in gmsh.model.getPhysicalGroups():
            name = gmsh.model.getPhysicalName(dim, tag)
            if name:
                entities = [int(e) for e in gmsh.model.getEntitiesForPhysicalGroup(dim, tag)]
                self.file_groups[name] = (dim, entities)
        # Groups are rebuilt from the named regions; removing a group keeps its name,
        # which would then attach to a new group with the same tag.
        for name in self.file_groups:
            gmsh.model.removePhysicalName(name)
        gmsh.model.removePhysicalGroups()

    def _regions(self) -> dict[str, _Region]:
        regions: dict[str, _Region] = {}
        for name, (dim, members) in self.file_groups.items():
            group_kind = self._kind(dim)
            if group_kind is not None:
                regions[name] = _Region(group_kind, members)
        geometry = self.case.case.geometry.root if self.case.case.geometry else None
        if geometry is not None and not hasattr(geometry, "file"):
            regions.update(self._builtin_regions())
        for key, region in (self.case.case.regions or {}).items():
            name = plain(key)
            kind: Kind = region.dim
            selected = self._select(name, kind, region.select.root)
            if selected is not None:
                regions[name] = _Region(kind, selected)
        return regions

    def _builtin_regions(self) -> dict[str, _Region]:
        domain = [t for _, t in self.gmsh.model.getEntities(self.dim)]
        return {
            "domain": _Region("domain", domain),
            **{name: _Region("boundary", tags) for name, tags in self.sides.items()},
        }

    @cached_property
    def _tolerance(self) -> float:
        """How far a point may lie from a box or a plane and still be in it.

        A millionth of the model's size plus 1e-6 m, but never more than a hundredth of the
        smallest edge: in a thin or very small model a fixed tolerance would reach from one
        side to the other (ADR 0074).
        """
        box = self.gmsh.model.getBoundingBox(-1, -1)
        size = max(box[3] - box[0], box[4] - box[1], box[5] - box[2])
        edges = [_extent(self._points(1, tag)) for _, tag in self.gmsh.model.getEntities(1)]
        return float(min([1e-6 * (1.0 + size), *(e / 100 for e in edges if e > 0)]))

    def _points(self, dim: int, tag: int) -> list[list[float]]:
        """Return points of an entity: its corners, and samples along it and inside it.

        The corners alone do not show where a curved entity goes between them.
        """
        key = (dim, tag)
        if key not in self.points:
            self.points[key] = self._sample(dim, tag)
        return self.points[key]

    def _sample(self, dim: int, tag: int) -> list[list[float]]:
        model = self.gmsh.model
        if dim == 0:
            return [[float(c) for c in model.getValue(0, tag, [])]]
        boundary = model.getBoundary([(dim, tag)], combined=False, oriented=False)
        points = [p for d, t in boundary for p in self._points(d, abs(t))]
        kind = model.getType(dim, tag)
        if "Discrete" in kind:  # read from a mesh file: its nodes are its geometry
            _, coordinates, _ = model.mesh.getNodes(dim, tag, includeBoundary=True)
            return points + _triples(coordinates)
        if dim == 3 or kind == "Plane":  # its boundary says where it goes
            return points
        low, high = model.getParametrizationBounds(dim, tag)
        steps = [
            [lo + (hi - lo) * k / SAMPLES for k in range(SAMPLES + 1)]
            for lo, hi in zip(low, high, strict=True)
        ]
        inside = [
            list(at)
            for at in itertools.product(*steps)
            if dim == 1 or model.isInside(dim, tag, list(at), parametric=True)
        ]
        flat = [float(v) for at in inside for v in at]
        return points + (_triples(model.getValue(dim, tag, flat)) if flat else [])

    def _select(self, name: str, kind: Kind, selector: Any) -> list[int] | None:
        gmsh = self.gmsh
        pointer = f"/regions/{name}/select"
        dim = self._dim(kind)
        existing = {t for _, t in gmsh.model.getEntities(dim)}
        if hasattr(selector, "physical_group"):
            wanted = plain(selector.physical_group)
            group = self.file_groups.get(wanted)
            if group is None:
                self.issues.append(
                    Issue(
                        "reference.unknown_region",
                        f"{pointer}/physical_group",
                        f"the file has no physical group {wanted!r}",
                        found=wanted,
                        alternatives=tuple(sorted(self.file_groups)),
                    )
                )
                return None
            if group[0] != dim:
                self.issues.append(
                    Issue(
                        "reference.wrong_region_kind",
                        f"{pointer}/physical_group",
                        f"physical group {wanted!r} is not a {kind}",
                        expected=kind,
                        found=self._kind(group[0]) or f"dimension {group[0]}",
                    )
                )
                return None
            return group[1]
        if hasattr(selector, "tags"):
            tags = [int(plain(t)) for t in selector.tags]
            missing = [t for t in tags if t not in existing]
            if missing:
                self.issues.append(
                    Issue(
                        "mesh.unknown_tag",
                        f"{pointer}/tags",
                        f"the geometry has no {kind} entities with tags {missing}",
                        found=", ".join(map(str, missing)),
                        alternatives=tuple(str(t) for t in sorted(existing)),
                    )
                )
                return None
            return tags
        if hasattr(selector, "box"):
            low = _point(selector.box.min)
            high = _point(selector.box.max)
            entities = self._in_box(dim, low, high)
        else:
            entities = self._in_plane(dim, _point(selector.plane.point), selector.plane.normal)
        if not entities:
            self.issues.append(
                Issue(
                    "mesh.empty_selection",
                    pointer,
                    f"region {name!r} selects no {kind} entities of the geometry",
                    fix="check the coordinates; a box selects only entities lying entirely "
                    "inside it, a plane only entities lying in it",
                )
            )
            return None
        return sorted(entities)

    def _in_plane(self, dim: int, point: list[float], normal: Iterable[float]) -> list[int]:
        gmsh = self.gmsh
        n = [float(v) for v in normal] + [0.0] * (3 - len(list(normal)))
        length = math.sqrt(sum(v * v for v in n))
        if length == 0:
            return []
        n = [v / length for v in n]
        tol = self._tolerance * 10  # a normal is often written with few digits
        selected = []
        for _, tag in gmsh.model.getEntities(dim):
            points = self._points(dim, tag)
            if points and all(
                abs(sum(n[i] * (p[i] - point[i]) for i in range(3))) <= tol for p in points
            ):
                selected.append(tag)
        return selected

    def _in_box(self, dim: int, low: list[float], high: list[float]) -> list[int]:
        """Return the entities lying entirely inside a box.

        Gmsh's own search compares bounding boxes, which OpenCASCADE pads by 1e-7, so it
        needs a wide tolerance: it finds the candidates, and their points decide.
        """
        wide = 1e-6 + self._tolerance
        found = self.gmsh.model.getEntitiesInBoundingBox(
            *(v - wide for v in low), *(v + wide for v in high), dim
        )
        tol = self._tolerance
        return [
            tag
            for _, tag in found
            if all(
                low[i] - tol <= p[i] <= high[i] + tol
                for p in self._points(dim, tag)
                for i in range(3)
            )
        ]

    def _uses(self) -> list[tuple[str, str, Kind]]:
        """Return each use of a region by the physics: its pointer, the name and the kind."""
        uses: list[tuple[str, str, Kind]] = []
        for key, block in self.case.case.physics.items():
            base, physics = f"/physics/{plain(key)}", block.root
            several = getattr(physics, "materials", None) is not None
            for region in self.case.domains(plain(key)):
                pointer = f"{base}/materials/{region}" if several else f"{base}/region"
                uses.append((pointer, region, "domain"))
            for i, c in enumerate(physics.boundary_conditions or []):
                pointer = f"{base}/boundary_conditions/{i}/boundary"
                uses.append((pointer, plain(plain(c).boundary), "boundary"))
        if self.case.coupling is not None:
            pointer = f"{self.case.coupling.pointer}/interface"
            uses.append((pointer, self.case.coupling.interface, "boundary"))
        return uses

    def _own(self, regions: dict[str, _Region]) -> dict[str, _Region]:
        """Return what the physics needs of the regions, where the geometry holds more.

        In a coupled case that is the other block's domain, which has a mesh of its own
        (ADR 0092), and in any case the domains it leaves out on purpose (ADR 0111). Here the
        domains are then those of the physics, and the boundaries the parts of them on these.
        """
        left_out = {plain(n) for n in getattr(self.case.case.mesh.root, "leave_out", None) or []}
        if self.case.coupling is None and not left_out:
            return regions
        uses = self._uses()
        domains = dict.fromkeys(name for _, name, kind in uses if kind == "domain")
        used = [use for use in uses if use[2] == "boundary"]
        if self.case.coupling is not None:
            mine = {e for name in domains for e in regions[name].entities}
        else:
            away = {e for name in left_out for e in regions[name].entities}
            mine = {e for r in regions.values() if r.kind == "domain" for e in r.entities} - away
        around = self.gmsh.model.getBoundary(
            [(self.dim, e) for e in sorted(mine)], combined=False, oriented=False
        )
        edge = {abs(tag) for _, tag in around}
        kept = {}
        for name, region in regions.items():
            entities = [e for e in region.entities if e in (mine, edge)[region.kind == "boundary"]]
            if region.kind == "domain" and len(entities) < len(region.entities):
                continue
            kept[name] = _Region(region.kind, entities)
        self.issues += [
            Issue(
                "mesh.overlapping_regions",
                pointer,
                f"part of {name!r}, where a physics is solved, is in a domain left out",
                found=name,
            )
            for pointer, name, kind in uses
            if kind == "domain" and name not in kept
        ]
        for pointer, name, _ in used:
            if not kept[name].entities:
                self.issues.append(
                    Issue(
                        "mesh.boundary_of_other_domain",
                        pointer,
                        f"no part of {name!r} is on the boundary of "
                        f"{' or '.join(map(repr, domains))}, where this physics is solved",
                        found=name,
                    )
                )
        return kept

    def _check_references(self, regions: dict[str, _Region]) -> None:
        for i, refinement in enumerate(getattr(self.case.case.mesh.root, "refine", None) or []):
            near = plain(refinement.near)
            if near not in regions:
                self.issues.append(
                    Issue(
                        "reference.unknown_region",
                        f"/mesh/refine/{i}/near",
                        f"no region {near!r} in the geometry or `regions`",
                        found=near,
                        alternatives=tuple(sorted(regions)),
                    )
                )
        left_out = getattr(self.case.case.mesh.root, "leave_out", None) or []
        skipped: list[tuple[str, str, Kind]] = [
            (f"/mesh/leave_out/{i}", plain(name), "domain") for i, name in enumerate(left_out)
        ]
        for pointer, region_name, kind in [*self._uses(), *skipped]:
            region = regions.get(region_name)
            if region is None:
                self.issues.append(
                    Issue(
                        "reference.unknown_region",
                        pointer,
                        f"no region {region_name!r} in the geometry or `regions`",
                        found=region_name,
                        alternatives=tuple(sorted(n for n, r in regions.items() if r.kind == kind)),
                    )
                )
            elif region.kind != kind:
                self.issues.append(
                    Issue(
                        "reference.wrong_region_kind",
                        pointer,
                        f"region {region_name!r} is a {region.kind}, not a {kind}",
                        expected=kind,
                        found=region.kind,
                    )
                )

    def _groups(self, regions: dict[str, _Region]) -> dict[str, str] | None:
        """Return, for each region the mesh can name, the region whose group it uses.

        An engine reads one tag per facet or cell, so groups never overlap (ADR 0074):
        regions of the same entities share one group, a region the physics uses comes
        before one it does not, and an unused region that overlaps another is left out.
        None, with the issues, when two used regions overlap in part, when leaving a
        domain out would leave its cells out of the mesh, or when a domain has no physics.
        """
        used: dict[str, str] = {}
        for pointer, name, _ in self._uses():
            used.setdefault(name, pointer)
        owners: dict[tuple[str, int], str] = {}
        groups: dict[str, str] = {}
        failed = False
        for name in [*used, *sorted(set(regions) - set(used))]:
            region = regions[name]
            if not region.entities:
                continue
            holders = {owners.get((region.kind, e)) for e in region.entities}
            if holders == {None}:
                groups[name] = name
                owners.update({(region.kind, e): name for e in region.entities})
                continue
            first = sorted(h for h in holders if h is not None)[0]
            same = holders == {first} and set(regions[first].entities) == set(region.entities)
            if same and not (region.kind == "domain" and name in used and first in used):
                groups[name] = first
            elif name in used or (region.kind == "domain" and None in holders):
                failed = True
                self.issues.append(
                    Issue(
                        "mesh.overlapping_regions",
                        used.get(name, ""),
                        f"the {region.kind} regions {name!r} and {first!r} share part of the "
                        "geometry, so the mesh cannot tell them apart",
                        found=name,
                        fix="give regions that are the same or share nothing, for example by "
                        "splitting the larger one",
                    )
                )
        idle = sorted(n for n, g in groups.items() if g not in used and regions[n].kind == "domain")
        if idle:
            failed = True
            pointer = next(p for p, _, kind in self._uses() if kind == "domain")
            self.issues.append(
                Issue(
                    "mesh.domain_without_physics",
                    pointer,
                    f"no physics is solved on {', '.join(map(repr, idle))}, which the mesh "
                    "would hold too",
                    found=", ".join(idle),
                )
            )
        failed = self._apart(regions, [n for _, n, kind in self._uses() if kind == "domain"]) or (
            failed
        )
        return None if failed else groups

    def _apart(self, regions: dict[str, _Region], domains: list[str]) -> bool:
        """Report domains of one physics that share no boundary with the others (ADR 0111).

        Two parts of a CAD file may lie against each other and still each have a face of its
        own there. Their meshes would not join, and nothing would pass from one to the other.
        """
        if len(domains) < 2:
            return False
        faces = {
            e: {
                abs(tag)
                for _, tag in self.gmsh.model.getBoundary(
                    [(self.dim, e)], combined=False, oriented=False
                )
            }
            for name in domains
            for e in regions[name].entities
        }
        first, *_ = faces
        reached, edge = {first}, set(faces[first])
        while near := {e for e in faces if e not in reached and faces[e] & edge}:
            reached |= near
            edge |= {tag for e in near for tag in faces[e]}
        alone = [n for n in domains if not set(regions[n].entities) <= reached]
        if not alone:
            return False
        pointers = {name: pointer for pointer, name, _ in self._uses()}
        self.issues.append(
            Issue(
                "mesh.domains_not_joined",
                pointers[alone[0]],
                f"{alone[0]!r} shares no boundary with {domains[0]!r}, so the mesh would not join "
                "them and nothing would pass from one to the other",
                found=alone[0],
            )
        )
        return True

    def _physical_groups(
        self, regions: dict[str, _Region], groups: dict[str, str]
    ) -> dict[str, int]:
        numbers: dict[str, int] = {}
        for number, name in enumerate(sorted(set(groups.values())), start=1):
            region = regions[name]
            self.gmsh.model.addPhysicalGroup(self._dim(region.kind), region.entities, number, name)
            numbers[name] = number
        return {name: numbers[group] for name, group in groups.items()}


def _point(values: Any) -> list[float]:
    """Return a point of the case (any nesting of generated root models) as x, y, z."""
    coords = [float(plain(v)) for v in plain(values)]
    return coords + [0.0] * (3 - len(coords))


def _clean(coordinate: float) -> float:
    """Return 0 for a coordinate that only misses it by rounding, in metres."""
    return 0.0 if abs(coordinate) < 1e-15 else coordinate


def _triples(flat: Iterable[float]) -> list[list[float]]:
    """Return Gmsh's flat list of coordinates as points."""
    values = [float(v) for v in flat]
    return [values[i : i + 3] for i in range(0, len(values), 3)]


def _extent(points: list[list[float]]) -> float:
    """Return the diagonal of the box around ``points``; 0 for none."""
    return (
        math.dist(*([f(c) for c in zip(*points, strict=True)] for f in (min, max))) if points else 0
    )


register(
    ErrorCode(
        "mesh.part_without_effect",
        "error",
        "A part of a combined shape changes nothing.",
        "Correct its coordinates, or remove it.",
    ),
    ErrorCode(
        "mesh.file_not_found",
        "error",
        "A geometry or mesh file named in the case does not exist.",
        "Give the path relative to the case file.",
    ),
    ErrorCode(
        "mesh.file_has_fields",
        "error",
        "The case refines the mesh near regions, and its .geo file sets sizes with fields.",
        "Give the sizes in one place: the file's fields, or `mesh.refine`.",
    ),
    ErrorCode(
        "mesh.not_refined",
        "error",
        "The mesh near a region is much coarser than `mesh.refine` asks for.",
        "Remove what fixes the number of elements there in the .geo file, such as Transfinite.",
    ),
    ErrorCode(
        "mesh.inverted_elements",
        "error",
        "The mesh has elements that are flat or folded over, where no solution has a meaning.",
        "Use a smaller mesh size where the geometry is thin or curved, or `order: 1`.",
    ),
    ErrorCode(
        "mesh.poor_elements",
        "warning",
        "Some elements of the mesh are badly shaped; gradients such as stress are less accurate "
        "there.",
        "Use a smaller mesh size near thin parts, or remove tiny edges from the geometry.",
    ),
    ErrorCode(
        "mesh.no_domain",
        "error",
        "The geometry has no surface or volume to mesh.",
        "Check that the geometry file holds a 2D or 3D body.",
    ),
    ErrorCode(
        "mesh.empty_selection",
        "error",
        "A region's box or plane selects nothing in the geometry.",
        "Check the coordinates against the geometry.",
    ),
    ErrorCode(
        "mesh.unknown_tag",
        "error",
        "A region names entity tags the geometry does not have.",
        "Use tags from `alternatives`; the Gmsh GUI shows them.",
    ),
    ErrorCode(
        "mesh.overlapping_regions",
        "error",
        "Two regions share part of the geometry but not all of it, so the mesh cannot say "
        "which of them a facet or cell belongs to.",
        "Use regions that are the same or share nothing.",
    ),
    ErrorCode(
        "mesh.boundary_of_other_domain",
        "error",
        "In a coupled case, a boundary condition or the interface is on a boundary that is "
        "not one of the block's own region.",
        "Name a boundary of the block's region; the interface must be one of both blocks'.",
    ),
    ErrorCode(
        "mesh.domain_without_physics",
        "error",
        "A named part of the geometry has no physics. The engines would keep its cells in the "
        "mesh with nothing to solve there, and report values that mean nothing.",
        "Give it a material in the physics's `materials`, or leave it out on purpose with the "
        "mesh's `leave_out`.",
    ),
    ErrorCode(
        "mesh.domains_not_joined",
        "error",
        "The domains of one physics share no boundary, so their meshes would not join and "
        "nothing would pass from one to the other.",
        "Join the parts in the geometry, so that they share the face between them: `Coherence;` "
        "or BooleanFragments in a `.geo` file, or an imprint in the CAD program.",
    ),
)
