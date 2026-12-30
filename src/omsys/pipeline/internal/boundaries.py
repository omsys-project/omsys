"""Check on the mesh that every boundary of a flow has a condition (ADR 0084).

A boundary facet belongs to one cell only. The mesh file does not list a facet that lies in
no named region, so the facets are found from the cells, not from the file's boundaries.
"""

from __future__ import annotations

from collections import Counter
from itertools import combinations
from typing import Any

from omsys.model.errors import Issue
from omsys.model.pointers import escape
from omsys.pipeline.interfaces import Mesh
from omsys.pipeline.internal.msh import MeshUnreadable, read_gmsh

CLOSED = ("incompressible_flow",)
"""Physics whose every boundary needs a condition (ADR 0083)."""


def uncovered_boundary_issues(data: dict[str, Any], mesh: Mesh) -> list[Issue]:
    """Return an issue for each flow of a schema-valid case with a boundary left open.

    A mesh this cannot read is left to the backend, which has to read it too.
    """
    flows = {n: b for n, b in data["physics"].items() if b["type"] in CLOSED}
    if not flows or mesh.format != "msh4":
        return []
    try:
        read = read_gmsh(mesh.path)
    except MeshUnreadable:
        return []
    size = mesh.dimension  # nodes of a facet's corners: 2 of an edge, 3 of a triangle
    issues = []
    for name, block in flows.items():
        domain = mesh.regions.get(block["region"])
        cells = read.groups.get((size, domain.tag)) if domain is not None else None
        if cells is None:
            continue
        # A simplex lists its corners first, whatever its order.
        seen = Counter(
            tuple(sorted(facet))
            for _, nodes in cells.elements
            for facet in combinations(nodes[: size + 1], size)
        )
        for condition in block["boundary_conditions"]:
            region = mesh.regions.get(condition["boundary"])
            group = read.groups.get((size - 1, region.tag)) if region is not None else None
            for _, nodes in group.elements if group is not None else []:
                seen.pop(tuple(sorted(nodes[:size])), None)
        bare = [facet for facet, count in seen.items() if count == 1]
        if not bare:
            continue
        corners = [read.nodes[n] for n in min(bare)]
        middle = [sum(c) / size for c in zip(*corners, strict=True)][:size]
        where = ", ".join(f"{v:.6g}" for v in middle)
        issues.append(
            Issue(
                "model.boundary_without_condition",
                f"/physics/{escape(name)}/boundary_conditions",
                f"{len(bare)} facets of the boundary have no condition, one of them at ({where}) m",
                found=f"{len(bare)} facets",
                fix="give every part of the boundary a condition; a wall at rest has the "
                "velocity 0",
            )
        )
    return issues
