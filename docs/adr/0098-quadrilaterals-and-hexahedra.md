# 0098. Results on quadrilaterals and hexahedra

- Status: Accepted
- Date: 2027-01-02
- Amends: [0062](0062-verification-harness.md) (what the L2 norm reads), [0075](0075-querying-results.md) (what a query reads), [0077](0077-checks-after-the-solve.md) (how the balance is integrated, and how FEniCSx computes a reaction)

## Context

FEniCSx solves on quadrilaterals and hexahedra, but omsys could not use the results ([#155](https://github.com/omsys-project/omsys/issues/155)). The balance was not checked and a query was refused, after the solve had been paid for, and no benchmark could measure an error on them. These cells matter for thin bodies in bending, where tetrahedra need far more unknowns.

## Decision

- **Every reader of results reads them,** of order 1 and 2: `omsys query`, the balance, and the L2 norm of a benchmark. The kinds of cells stand in one table, `omsys.pipeline.internal.elements`, with their corners, further nodes, facets and the numbers VTK and Gmsh give them. The check that every boundary of a flow has a condition uses it too.
- **Shape functions** are the products of the line's along each axis, so a hexahedron of order 2 has 27 nodes. Serendipity elements, with 20, are not read; FEniCSx does not solve on them.
- **Integrals** use Gauss's rule with 4 points along each axis, of degree 7 in each coordinate. The rule that a load given by an expression is integrated with a second time has 2, of degree 3. On triangles and tetrahedra the rules of [0077](0077-checks-after-the-solve.md) stay.
- **A probe** looks for its point in the cells whose nodes' box, widened by a quarter, holds it, and inverts each cell's map. That map is not linear, even at order 1.
- **The L2 norm reads order 2 too,** on all cells, with their own shape functions. It was defined on linear triangles and tetrahedra only; on those nothing changes.
- **FEniCSx integrates the two parts of a reaction apart.** A reaction is the residual `a(u, φ) - L(φ)` at the fixed nodes. As one form, both parts were integrated with the higher of their degrees, while the solve had integrated each with its own. On straight triangles both are exact. On a quadrilateral or hexahedron that is not a parallelogram or parallelepiped `a` is not a polynomial, and the two rules differ: the balance of a correct solution was off by 5e-8 W/m and failed on the finest of three meshes. Apart, it closes to 1e-13 W/m. The heat flux that a coupled run hands over uses the same residual and is computed the same way.

## Alternatives rejected

- **Dividing each cell into triangles or tetrahedra to read it.** The field between the nodes would be another one than the solver's.
- **A warning before the solve, and no more.** It was what the issue asked for until these cells can be read.

## Consequences

- MFEM still refuses a mesh of these cells, with `mfem.unsupported_element`. It finds them in the mesh, so the run fails after meshing and before the solve.
- Prisms, pyramids and cells of order 3 and above stay unread.
- Two benchmarks check the order of convergence, on quadrilaterals of order 1 and hexahedra of order 2, and one a displacement that hexahedra with leaning faces hold exactly.
