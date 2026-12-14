"""Build a mesh with named regions with Gmsh, in Gmsh's own environment (ADR 0054)."""

from __future__ import annotations

import importlib.metadata
import math
import os
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from omsys.model.errors import ErrorCode, Issue, register
from omsys.pipeline.interfaces import (
    CONTRACT_VERSION,
    Mesh,
    MesherManifest,
    MeshOutcome,
    MeshRegion,
    SICase,
)

if TYPE_CHECKING:
    from types import ModuleType

GMSH_MESHER = "omsys.adapters.gmsh:GmshMesher"
"""The factory the runner uses to make the mesher in Gmsh's environment."""

Kind = Literal["domain", "boundary"]


def gmsh_environment_python() -> list[str]:
    """Return the command that starts Python in Gmsh's environment.

    ``OMSYS_GMSH_PYTHON`` names it (a path, or a command such as
    ``pixi run -e gmsh python``); otherwise the ``gmsh`` pixi environment of this
    checkout, if installed; otherwise the current interpreter, which is a separate
    process from omsys's own and so keeps Gmsh out of it.
    """
    explicit = os.environ.get("OMSYS_GMSH_PYTHON")
    if explicit:
        return explicit.split()
    for parent in Path(__file__).resolve().parents:
        candidate = parent / ".pixi" / "envs" / "gmsh" / "bin" / "python"
        if candidate.exists():
            return [str(candidate)]
    import sys

    return [sys.executable]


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
            geometry=["rectangle", "box", "step", "geo", "mesh_file"],
            formats=["msh4"],
        )

    def mesh(self, case: SICase, directory: Path) -> MeshOutcome:
        """Build the geometry, assign named regions and write ``mesh.msh``."""
        import gmsh

        gmsh.initialize([], readConfigFiles=False, interruptible=False)
        try:
            gmsh.option.setNumber("General.Terminal", 1)
            gmsh.option.setNumber("General.Verbosity", 2)
            gmsh.model.add("omsys")
            return _Builder(gmsh, case).build(directory)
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
        self.sized_points = False
        """Whether the geometry's points get ``mesh.size``: shapes and STEP files, whose
        points carry Gmsh's own default sizes; a ``.geo`` file keeps the sizes it sets."""

    # --- geometry -----------------------------------------------------------------

    def build(self, directory: Path) -> MeshOutcome:
        gmsh = self.gmsh
        mesh_section = self.case.case.mesh.root
        generate = hasattr(mesh_section, "generator")
        if generate:
            self._geometry()
        else:
            path = self.case.resolve(_v(mesh_section.file))  # type: ignore[union-attr]
            if not path.is_file():
                return self._missing_file(path, "/mesh/file")
            gmsh.open(str(path))
        if self.issues:
            return MeshOutcome(mesh=None, issues=self.issues)
        self.dim = max((d for d, _ in gmsh.model.getEntities()), default=0)
        if self.dim < 2:
            self.issues.append(
                Issue("mesh.no_domain", "", "the geometry has no surface or volume to mesh")
            )
            return MeshOutcome(mesh=None, issues=self.issues)
        self._read_file_groups()
        regions = self._regions()
        self._check_references(regions)
        if any(issue.severity == "error" for issue in self.issues):
            return MeshOutcome(mesh=None, issues=self.issues)
        tags = self._physical_groups(regions)
        if generate:
            size = float(_v(mesh_section.size))  # type: ignore[union-attr]
            gmsh.option.setNumber("Mesh.MeshSizeMax", size)
            gmsh.option.setNumber("Mesh.MeshSizeMin", 0.0)
            gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 0)
            if self.sized_points:
                gmsh.model.mesh.setSize(gmsh.model.getEntities(0), size)
            gmsh.model.mesh.generate(self.dim)
            order = mesh_section.order or 1  # type: ignore[union-attr]
            if order > 1:
                gmsh.model.mesh.setOrder(order)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "mesh.msh"
        gmsh.option.setNumber("Mesh.MshFileVersion", 4.1)
        gmsh.option.setNumber("Mesh.SaveAll", 0)
        gmsh.write(str(path))
        node_tags, _, _ = gmsh.model.mesh.getNodes()
        _, cell_tags, _ = gmsh.model.mesh.getElements(self.dim)
        return MeshOutcome(
            mesh=Mesh(
                path=path,
                format="msh4",
                dimension=2 if self.dim == 2 else 3,
                regions={
                    name: MeshRegion(kind=regions[name].kind, tag=tag)
                    for name, tag in sorted(tags.items())
                },
                nodes=len(node_tags),
                cells=sum(len(t) for t in cell_tags),
            ),
            issues=self.issues,
        )

    def _geometry(self) -> None:
        gmsh = self.gmsh
        if self.case.case.geometry is None:
            self.issues.append(
                Issue("model.geometry_required", "", "a generated mesh needs a geometry")
            )
            return
        geometry = self.case.case.geometry.root
        if hasattr(geometry, "shape"):
            low = _point(geometry.min)[: 2 if geometry.shape == "rectangle" else 3]  # type: ignore[union-attr]
            high = _point(geometry.max)[: len(low)]  # type: ignore[union-attr]
            if any(h <= lo for lo, h in zip(low, high, strict=True)):
                self.issues.append(
                    Issue(
                        "mesh.empty_shape",
                        "/geometry",
                        "every coordinate of `max` must be greater than that of `min`",
                    )
                )
                return
            if geometry.shape == "rectangle":  # type: ignore[union-attr]
                gmsh.model.occ.addRectangle(low[0], low[1], 0.0, high[0] - low[0], high[1] - low[1])
            else:
                gmsh.model.occ.addBox(*low, *(h - lo for lo, h in zip(low, high, strict=True)))
            gmsh.model.occ.synchronize()
            self.sized_points = True
            return
        path = self.case.resolve(_v(geometry.file))  # type: ignore[union-attr]
        if not path.is_file():
            self._missing_file(path, "/geometry/file")
            return
        if path.suffix.lower() == ".geo":
            gmsh.open(str(path))
        else:
            gmsh.model.occ.importShapes(str(path))
            gmsh.model.occ.synchronize()
            self.sized_points = True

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
        if geometry is not None and hasattr(geometry, "shape"):
            regions.update(self._builtin_regions())
        for key, region in (self.case.case.regions or {}).items():
            name = _v(key)
            kind: Kind = region.dim
            selected = self._select(name, kind, region.select.root)
            if selected is not None:
                regions[name] = _Region(kind, selected)
        return regions

    def _builtin_regions(self) -> dict[str, _Region]:
        gmsh = self.gmsh
        regions = {"domain": _Region("domain", [t for _, t in gmsh.model.getEntities(self.dim)])}
        low = gmsh.model.getBoundingBox(-1, -1)
        tol = self._tolerance()
        for axis, letter in enumerate("xyz"[: self.dim]):
            for side, value in (("min", low[axis]), ("max", low[axis + 3])):
                box = [-math.inf] * 3 + [math.inf] * 3
                box[axis], box[axis + 3] = value - tol, value + tol
                entities = [
                    t
                    for _, t in gmsh.model.getEntitiesInBoundingBox(
                        *_finite(box, low, tol), self.dim - 1
                    )
                ]
                regions[f"{letter}{side}"] = _Region("boundary", entities)
        return regions

    def _tolerance(self) -> float:
        box = self.gmsh.model.getBoundingBox(-1, -1)
        size = max(box[3] - box[0], box[4] - box[1], box[5] - box[2])
        # OpenCASCADE pads every bounding box by 1e-7, so the tolerance must exceed it.
        return 1e-6 * (1.0 + size)

    def _select(self, name: str, kind: Kind, selector: Any) -> list[int] | None:
        gmsh = self.gmsh
        pointer = f"/regions/{name}/select"
        dim = self._dim(kind)
        existing = {t for _, t in gmsh.model.getEntities(dim)}
        if hasattr(selector, "physical_group"):
            wanted = _v(selector.physical_group)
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
            tags = [int(_v(t)) for t in selector.tags]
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
            tol = self._tolerance()
            entities = [
                t
                for _, t in gmsh.model.getEntitiesInBoundingBox(
                    low[0] - tol,
                    low[1] - tol,
                    low[2] - tol,
                    high[0] + tol,
                    high[1] + tol,
                    high[2] + tol,
                    dim,
                )
            ]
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
        tol = self._tolerance() * 10
        selected = []
        for _, tag in gmsh.model.getEntities(dim):
            vertices = gmsh.model.getBoundary([(dim, tag)], combined=False, recursive=True)
            coords = [gmsh.model.getValue(0, abs(v), []) for _, v in vertices] or []
            if coords and all(
                abs(sum(n[i] * (c[i] - point[i]) for i in range(3))) <= tol for c in coords
            ):
                selected.append(tag)
        return selected

    def _check_references(self, regions: dict[str, _Region]) -> None:
        for key, block in self.case.case.physics.items():
            name = _v(key)
            physics = block.root
            uses = [(f"/physics/{name}/region", _v(physics.region), "domain")]
            uses += [
                (
                    f"/physics/{name}/boundary_conditions/{i}/boundary",
                    _v(c.root.boundary),
                    "boundary",
                )
                for i, c in enumerate(physics.boundary_conditions or [])
            ]
            for pointer, region_name, kind in uses:
                region = regions.get(region_name)
                if region is None:
                    self.issues.append(
                        Issue(
                            "reference.unknown_region",
                            pointer,
                            f"no region {region_name!r} in the geometry or `regions`",
                            found=region_name,
                            alternatives=tuple(
                                sorted(n for n, r in regions.items() if r.kind == kind)
                            ),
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

    def _physical_groups(self, regions: dict[str, _Region]) -> dict[str, int]:
        gmsh = self.gmsh
        tags: dict[str, int] = {}
        for number, name in enumerate(sorted(regions), start=1):
            region = regions[name]
            if not region.entities:
                continue
            gmsh.model.addPhysicalGroup(self._dim(region.kind), region.entities, number, name)
            tags[name] = number
        return tags


def _v(value: Any) -> Any:
    """Return the plain value inside a generated root model (names, tags)."""
    while hasattr(value, "root"):
        value = value.root
    return value


def _point(values: Any) -> list[float]:
    """Return a point of the case (any nesting of generated root models) as x, y, z."""
    while hasattr(values, "root"):
        values = values.root
    coords = [float(v.root if hasattr(v, "root") else v) for v in values]
    return coords + [0.0] * (3 - len(coords))


def _finite(box: list[float], bounds: tuple[float, ...], tol: float) -> list[float]:
    """Replace infinite bounds of a selection box by the model's bounds."""
    out = list(box)
    for i in range(3):
        if math.isinf(out[i]):
            out[i] = bounds[i] - tol
        if math.isinf(out[i + 3]):
            out[i + 3] = bounds[i + 3] + tol
    return out


register(
    ErrorCode(
        "mesh.file_not_found",
        "error",
        "A geometry or mesh file named in the case does not exist.",
        "Give the path relative to the case file.",
    ),
    ErrorCode(
        "mesh.no_domain",
        "error",
        "The geometry has no surface or volume to mesh.",
        "Check that the geometry file holds a 2D or 3D body.",
    ),
    ErrorCode(
        "mesh.empty_shape",
        "error",
        "A built-in shape has no extent: `max` is not greater than `min` in every direction.",
        "Swap or correct the coordinates.",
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
)
