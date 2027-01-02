"""Check on the mesh that the conditions fit the boundary of the body.

Every boundary of a flow has one (ADR 0084), and no flux or force lies inside (ADR 0111).

A boundary facet belongs to one cell only. The mesh file does not list a facet that lies in
no named region, so the facets are found from the cells, not from the file's boundaries.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from omsys.model.domains import domains_of
from omsys.model.errors import ErrorCode, Issue, register
from omsys.model.pointers import escape
from omsys.model.validation import FLOWS, flow_boundaries, is_monolithic
from omsys.pipeline.interfaces import Mesh
from omsys.pipeline.internal.elements import BY_GMSH
from omsys.pipeline.internal.msh import MeshUnreadable, read_gmsh

INNER = {
    "heat_transfer": {"heat_flux", "convection"},
    "linear_elasticity": {"traction", "pressure"},
    "hyperelasticity": {"traction", "pressure"},
    "plasticity": {"traction", "pressure"},
}
"""The conditions that act on the outside of a body, by physics."""


def inner_boundary_issues(data: dict[str, Any], mesh: Mesh) -> list[Issue]:
    """Return an issue for each condition of a schema-valid case that lies inside the body.

    A flux or a force there, between two domains or on a line drawn in one, has no outside
    to come from, and an engine would leave it out (ADR 0111). A shape omsys makes itself
    has no such boundary.
    """
    conditions = [
        (f"/physics/{escape(name)}/boundary_conditions/{i}/boundary", c["boundary"], c["type"])
        for name, block in data["physics"].items()
        for i, c in enumerate(block.get("boundary_conditions") or [])
        if c["type"] in INNER.get(block["type"], ())
    ]
    conditions += [  # those of a weak form (ADR 0129)
        (f"/physics/{escape(name)}/integrals/{i}/over", integral["over"], "boundary integral")
        for name, block in data["physics"].items()
        for i, integral in enumerate(block.get("integrals") or [])
        if integral["over"] != block["region"]
    ]
    if not conditions or "shape" in (data.get("geometry") or {}) or mesh.format != "msh4":
        return []
    try:
        read = read_gmsh(mesh.path)
    except MeshUnreadable:
        return []
    size = mesh.dimension
    sides = Counter(
        tuple(sorted(nodes[i] for i in facet))
        for (dimension, _), group in read.groups.items()
        if dimension == size
        for kind, nodes in group.elements
        for facet in BY_GMSH[kind].facets
    )
    issues = []
    for pointer, boundary, what in conditions:
        region = mesh.regions.get(boundary)
        group = read.groups.get((size - 1, region.tag)) if region is not None else None
        facets = [
            tuple(sorted(nodes[: BY_GMSH[kind].corners]))
            for kind, nodes in (group.elements if group is not None else [])
        ]
        inside = [facet for facet in facets if sides[facet] > 1]
        if inside:
            issues.append(
                Issue(
                    "mesh.condition_inside_the_body",
                    pointer,
                    f"{len(inside)} of the {len(facets)} facets of {boundary!r} have "
                    f"the body on both sides, where a {what} has no effect",
                    found=boundary,
                    fix="give the condition on a boundary that is on the outside only",
                )
            )
    return issues


def joined_block_issues(data: dict[str, Any], mesh: Mesh) -> list[Issue]:
    """Check where the two blocks of a monolithic coupling meet, and their conditions (ADR 0124).

    One system joins the blocks wherever their cells touch, so that must be the interface and
    nothing else; and a block's condition must be on a boundary of its own.
    """
    if not is_monolithic(data) or mesh.format != "msh4":
        return []
    try:
        read = read_gmsh(mesh.path)
    except MeshUnreadable:
        return []
    size = mesh.dimension

    def facets_of(name: str) -> set[tuple[int, ...]]:
        group = read.groups.get((size - 1, mesh.regions[name].tag))
        return {
            tuple(sorted(nodes[: BY_GMSH[kind].corners]))
            for kind, nodes in (group.elements if group is not None else [])
        }

    sides = {
        name: {
            tuple(sorted(nodes[i] for i in facet))
            for region in domains_of(block)
            for kind, nodes in read.groups[size, mesh.regions[region].tag].elements
            for facet in BY_GMSH[kind].facets
        }
        for name, block in data["physics"].items()
    }
    ((coupling, given),) = data["coupling"].items()
    first, second = given["between"]
    touching, interface = sides[first] & sides[second], facets_of(given["interface"])
    issues = []
    if touching != interface:
        issues.append(
            Issue(
                "mesh.blocks_do_not_fit",
                f"/coupling/{escape(coupling)}/interface",
                f"{first!r} and {second!r} touch on {len(touching)} facets, and "
                f"{len(touching & interface)} of them are among the {len(interface)} of "
                f"{given['interface']!r}; one system joins them wherever they touch",
                found=given["interface"],
                fix="name the whole boundary the two share, and no more",
            )
        )
    for name, block in data["physics"].items():
        for i, condition in enumerate(block.get("boundary_conditions") or []):
            if not facets_of(condition["boundary"]) <= sides[name]:
                issues.append(
                    Issue(
                        "mesh.blocks_do_not_fit",
                        f"/physics/{escape(name)}/boundary_conditions/{i}/boundary",
                        f"{condition['boundary']!r} is not on the boundary of {name!r}",
                        found=condition["boundary"],
                        fix="give the condition in the block that has this boundary",
                    )
                )
    return issues


def uncovered_boundary_issues(
    data: dict[str, Any], mesh: Mesh, moving: str | None = None
) -> list[Issue]:
    """Return an issue for each flow of a schema-valid case with a boundary left open.

    ``moving`` is the boundary that the solid of a coupled run moves, if there is one.

    A mesh this cannot read is left to the backend, which has to read it too.
    """
    flows = {n: b for n, b in data["physics"].items() if b["type"] in FLOWS}
    if not flows or mesh.format != "msh4":
        return []
    try:
        read = read_gmsh(mesh.path)
    except MeshUnreadable:
        return []
    size = mesh.dimension
    issues = []
    for name, block in flows.items():
        domain = mesh.regions.get(block["region"])
        cells = read.groups.get((size, domain.tag)) if domain is not None else None
        if cells is None:
            continue
        # An element lists its corners first, whatever its order.
        seen = Counter(
            tuple(sorted(nodes[i] for i in facet))
            for kind, nodes in cells.elements
            for facet in BY_GMSH[kind].facets
        )
        for boundary in sorted(flow_boundaries(block) | ({moving} if moving else set())):
            region = mesh.regions.get(boundary)
            group = read.groups.get((size - 1, region.tag)) if region is not None else None
            for kind, nodes in group.elements if group is not None else []:
                seen.pop(tuple(sorted(nodes[: BY_GMSH[kind].corners])), None)
        bare = [facet for facet, count in seen.items() if count == 1]
        if not bare:
            continue
        corners = [read.nodes[n] for n in min(bare)]
        middle = [sum(c) / len(c) for c in zip(*corners, strict=True)][:size]
        where = ", ".join(f"{v:.6g}" for v in middle)
        issues.append(
            Issue(
                "model.boundary_without_condition",
                f"/physics/{escape(name)}/boundary_conditions",
                f"{len(bare)} facets of the boundary have no condition on the flow, one of them "
                f"at ({where}) m",
                found=f"{len(bare)} facets",
                fix="give every part of the boundary a condition; a wall at rest has the "
                "velocity 0",
            )
        )
    return issues


register(
    ErrorCode(
        "mesh.blocks_do_not_fit",
        "error",
        "In a monolithic coupling, the two blocks touch elsewhere than on the interface, or a "
        "block has a condition on a boundary of the other.",
        "Name the whole boundary the blocks share as the `interface`, and give each condition in "
        "the block whose boundary it is on.",
    ),
    ErrorCode(
        "mesh.condition_inside_the_body",
        "error",
        "A flux, convection, traction or pressure is given on a boundary that has the body on "
        "both sides, where there is no outside for it to come from.",
        "Give it on a boundary that is on the outside only. A source inside the body is the "
        "`source` or `body_force`.",
    ),
)
