# 0115. Flow on quadrilaterals and mixed meshes

- Status: Accepted
- Date: 2027-01-02
- Amends: [0084](0084-openfoam-backend.md) (triangles only), [0096](0096-openfoam-cells-around-the-nodes.md) (the cells are built from triangles)

## Context

The OpenFOAM backend refused every element but the triangle of order 1 ([#137](https://github.com/omsys-project/omsys/issues/137)). Thin layers of quadrilaterals along a wall are the usual way to resolve the flow there.

## Decision

- **The backend takes triangles and quadrilaterals of order 1, also in one mesh.** Elements of order 2 stay refused, with `openfoam.unsupported_element`.
- **OpenFOAM's cells lie around the nodes as before.** To build them, each quadrilateral is split into two triangles. Which way does not matter much: an edge is swapped afterwards where that improves the triangles ([0096](0096-openfoam-cells-around-the-nodes.md)). On a grid of rectangles the cells are all but rectangles themselves.
- **The results are written on the elements of the mesh,** not on the split ones, so a query interpolates as the element does. The mean of the pressure is taken with the elements' own functions.

## Alternatives rejected

- **The quadrilaterals as OpenFOAM's cells.** The result at the nodes would then be fitted in another way on each kind of element, and a mixed mesh would have cells of both kinds side by side.

## Verification

Kovasznay's exact solution, as for triangles: the order of accuracy on irregular quadrilaterals, and the error on a mixed mesh whose layers along two sides are up to 6 times as long as thick.

## Consequences

- Flow in three dimensions is decided separately ([0116](0116-flow-in-three-dimensions.md)).
