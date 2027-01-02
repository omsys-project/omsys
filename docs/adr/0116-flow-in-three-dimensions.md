# 0116. Flow in three dimensions

- Status: Accepted
- Date: 2027-01-02
- Amends: [0084](0084-openfoam-backend.md) (2D only), [0096](0096-openfoam-cells-around-the-nodes.md) (the cells around the nodes, in 3D)

## Context

The OpenFOAM backend refused every case in three dimensions ([#137](https://github.com/omsys-project/omsys/issues/137)). In 2D it solves on cells around the nodes, because OpenFOAM's velocity does not converge on triangles that repeat a pattern ([0096](0096-openfoam-cells-around-the-nodes.md)).

## Decision

- **The backend takes meshes of tetrahedra of order 1,** for `incompressible_flow` and `thermal_flow`, steady and in time, with buoyancy, and with every boundary condition it has in 2D. Hexahedra and elements of order 2 are refused with `openfoam.unsupported_element`.
- **OpenFOAM solves on one cell around each node, as in 2D.** The face between two cells goes around the mesh edge between their nodes, from a point inside one tetrahedron to the next. On the boundary a cell ends in the middles of the triangles around its node, and where the boundary bends or its condition changes, in the middles of the edges and the node too.
- **The point inside a tetrahedron** lies from the centroid towards the centre of the sphere through its corners, as far as 0.99 of the way, and no closer to a side than 0.1 of the height. Faces then stand nearly square to the line between two nodes.
- **Values at the nodes** come from the cells as in 2D, with least-squares fits in three dimensions.
- **A flow coupled to a solid stays 2D,** refused with `openfoam.two_dimensions_only`: the exchange over a surface needs a benchmark of its own.

## Measured

On the tilted Kovasznay flow, at element sizes of 0.1, 0.05 and 0.033 m, the L2 rates were:

| Point inside a tetrahedron | Velocity | Pressure |
|---|---|---|
| the centroid | 1.86, 2.05 | 1.58, 1.29 |
| half the way to the circumcentre | 1.89, 2.07 | 1.93, 1.88 |
| 0.99 of the way | 1.90, 2.07 | 1.98, 2.02 |

On a regular grid of cubes, each cut into tetrahedra, the velocity converged at 1.97 and 1.87 and the pressure at 1.21 and 0.97.

The pressure bounds of the benchmarks are omsys's own, set after measuring. They guard against regressions; the order of the velocity is what is verified.

## Alternatives rejected

- **The tetrahedra as OpenFOAM's cells.** In 2D that failed on regular meshes, and there are five to six times as many tetrahedra as nodes.
- **OpenFOAM's `polyDualMesh`,** which makes such cells too. It keeps no record of which cell and face came from which node and condition, and works from the centroids.

## Verification

| Benchmark | What it shows |
|---|---|
| Kovasznay flow, tilted in space | the order in space, with every term and every component varying along every axis |
| pipe | a curved wall, `slip` on planes of symmetry, an outlet |
| warm and cold plate in space | `thermal_flow` in time, with buoyancy along every axis |

## Consequences

- OpenFOAM runs on one process, so meshes beyond some hundred thousand nodes take long.
