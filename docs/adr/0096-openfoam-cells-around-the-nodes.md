# 0096. OpenFOAM solves on cells around the mesh nodes

- Status: Accepted
- Date: 2027-01-02
- Amends: [0084](0084-openfoam-backend.md) (the cells, the values at the nodes and the meshes of its benchmark), [0093](0093-thermal-flow.md) (the same, and what it says of regular meshes)

## Context

The OpenFOAM backend solved on the triangles of the mesh. On meshes that repeat a pattern the velocity did not converge to the solution, while the residuals fell below their tolerance and omsys reported `convergence: passed` ([#154](https://github.com/omsys-project/omsys/issues/154)). [0093](0093-thermal-flow.md) had seen a loss of order on such meshes and expected the error to keep falling with the mesh size. For a flow it does not.

Measured on OpenFOAM v2512. The lid-driven cavity at Re = 100, lowest horizontal velocity on the vertical centreline in m/s, with 16, 32 and 64 cells along a side; a finite element solution on a graded mesh gave -0.2141:

| Triangles | 16 | 32 | 64 |
|---|---|---|---|
| Gmsh's own | -0.2084 | -0.2130 | -0.2138 |
| right triangles leaning one way | -0.1951 | -0.2047 | -0.2071 |
| right triangles leaning in turn | -0.2031 | -0.2013 | -0.2035 |
| squares cut by both diagonals | -0.2216 | -0.2228 | -0.2233 |

There are two causes:

- **A false pressure gradient, inside the domain.** On a repeated pattern, the velocity interpolated to the faces of a cell leaves a mass error of the same sign in every cell of a kind. The pressure answers with a pattern of its own from cell to cell. On Kovasznay flow on squares cut by both diagonals the pattern was 0.0059, 0.0029 and 0.0015 m²/s², so it halved with the mesh size, and the error of the pressure gradient stayed at 0.051 m/s². On irregular triangles the signs differ from cell to cell and largely cancel. A scalar that is only diffused converges at order 2 on the same mesh.
- **A distance measured along the normal, at the boundary.** OpenFOAM takes the value prescribed on a face as if it held straight below the cell's centre. Where the cells along a boundary all lean one way, these errors add up to one of order 1. [0093](0093-thermal-flow.md) found this one.

Nothing in OpenFOAM's settings removes the first. Seven gradient schemes, three interpolations of the stress, four settings of the relaxation, SIMPLE in place of SIMPLEC, and `icoFoam` in place of `simpleFoam` all kept it. The Gauss gradient brought the cavity closer and left Kovasznay flow wrong.

## Decision

- **One cell around each mesh node.** The adapter builds them from the triangles and writes them for OpenFOAM, one cell thick as before. The user's mesh, the mesh file and the results, which are at the mesh nodes, stay as they are.
- **The corners of the cells** lie one in each triangle, 99 % of the way from its centroid to its circumcentre, or to the middle of its longest side when it is obtuse. At the circumcentre a face stands square to the line between its two nodes, and the cells along a straight boundary do not lean, which removes the second cause. At 100 % the corners of two right triangles with a common longest side would coincide. With 80 % the temperature's rate on leaning triangles fell to 1.3; with 99 % it was 1.98.
- **Clear of the boundary.** In a triangle with a side on the boundary, the corner keeps a quarter of the triangle's height from that side. Without this the flow on a strongly sheared mesh did not converge.
- **One face passes a node on a straight boundary** with one condition. A node where the boundary bends or the condition changes is a corner. With two faces everywhere, a `pressure` boundary, where OpenFOAM takes the velocity from the cell's centre, gave a false cross-flow of 1 % of the speed.
- **Edges that a swap improves are swapped** before the cells are built, until every one meets Delaunay's condition. The nodes and the boundary stay. Gmsh's own meshes nearly always meet it; a transfinite mesh of a slanted shape may not.
- **The value at a node** is that of its own cell, carried from the cell's centroid along a gradient fitted to the cells next to it. Where that cell has a face on a boundary that spoils its pressure, the pressure is extrapolated from the cells around it, as in [0084](0084-openfoam-backend.md).
- **The unknowns in the run record** count these cells. There are about half as many as triangles. `mesh.cells` still counts the triangles.

### What it gives

With the cavity on the same four meshes at 64 cells along a side, cells around the nodes gave -0.2133 to -0.2140. The corners of those cells were at the centroids.

The L2 error of Kovasznay flow through omsys, on the meshes of the benchmarks, at 20, 40 and 80 cells along a side:

| Triangles | Velocity before, m/s | Velocity now, m/s |
|---|---|---|
| leaning one way | 0.0075, 0.0024, 0.0015 | 0.0079, 0.0021, 0.0005 |
| leaning in turn | 0.0204, not converged, 0.0038 | 0.0078, 0.0021, 0.0005 |

The temperature on the leaning triangles had an error of 0.079, 0.051 and 0.037 K, and now has 0.046, 0.012 and 0.0030 K.

### Benchmarks

- **Two new ones,** Kovasznay flow on right triangles that lean one way and in turn. The velocity must converge at 2 ± 0.1. Both fail with the triangles as cells.
- **Kovasznay flow on Gmsh's own triangles** now compares sizes of 0.027 and 0.009. With meshes of 0.055 to 0.037 as the coarsest, the velocity's rate was 2.09 to 2.20 between the first two and 1.99 to 2.07 between the last two. Over six pairs a factor 3 apart, starting from 1/28 to 1/40, it was 2.02 to 2.10, and 2.02 to 2.05 from 1/36. The tolerances are unchanged.
- **Kovasznay flow that carries heat** now runs on the leaning triangles, on three meshes. That mesh is the same at every size and on every platform. On Gmsh's own triangles the temperature's rate is 1.8 to 1.9, below the 1.94 to 2.06 measured with the triangles as cells. Its cause is not known. Its error is 0.0026 K at a size of 0.0125.
- The other flow benchmarks and the coupled ones pass with the tolerances they had.

## Alternatives rejected

- **Refusing such meshes.** No measure of the mesh told them apart. Triangles leaning one way have no skewness. Those of squares cut by both diagonals have all faces square to the line between the centres, and no lean at the boundary. Both gave a wrong result. Meshes whose nodes were moved off their pattern at random by up to a fifth of their size still failed.
- **Joining pairs of triangles into quadrilaterals.** It cures right triangles in pairs, and not squares cut by both diagonals or slanted patterns.
- **A warning.** It would leave a wrong result marked as converged.

## Consequences

- A flow on a given mesh has about half the unknowns it had. Its error fell all the same in most of the benchmarks: in the heated channel from 0.0081 to 0.0054 m/s and from 0.107 to 0.040 Pa, in the decaying vortex from 0.0095 to 0.0058 m/s. In the cavity the largest difference from the published values fell from 0.0069 to 0.0056 m/s on the vertical centreline and rose from 0.0063 to 0.0077 m/s on the horizontal one, where finer meshes settle at 0.0091. The reasons in the benchmarks give the new figures.
- Where obtuse triangles lie along a boundary and all lean one way, the order still falls towards 1. A free mesh of a square, sheared by 45° after it was made, showed it: 1.6, then 0.75. The error still falls with the mesh size. Gmsh's own meshes of a shape have few such triangles.
- A mesh so coarse that only one cell lies away from the walls may not converge: the cavity on four triangles did not, and ends with `backend.solver_failed`. On 0.5 m triangles it does.
- `slip` stays first-order where the speed varies along it ([0093](0093-thermal-flow.md)).
- Meshes of quadrilaterals or in 3D ([#137](https://github.com/omsys-project/omsys/issues/137)) can be given to OpenFOAM as they are or through such cells. That is a decision of its own.
