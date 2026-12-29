# 0082. The supports of an elastic body are checked on the mesh

- Status: Accepted
- Date: 2026-12-29
- Amends: [0069](0069-fenicsx-linear-elasticity.md) (rigid rotations are detected; the core checks a body from a file)
- Refines: [0066](0066-linear-elasticity.md), [0074](0074-no-condition-is-dropped.md), [0078](0078-dry-run.md)

## Context

[0069](0069-fenicsx-linear-elasticity.md) refuses an elastic case when no condition holds the displacement along an axis, and leaves rigid rotations to the user. A plate held along x on its bottom edge and along y on its left edge passes that check, yet it can turn about the corner. Its matrix is singular (issue #117). Tried on that plate under a shear or a pull, the direct solvers of both engines and FEniCSx's iterative one returned results without an error, round-off standing in for the pivot that should be zero. MFEM's iterative solver stopped with `backend.solver_failed`, which does not name the cause.

## Decision

- **The core checks the supports after meshing,** beside the comparison of tags in [0074](0074-no-condition-is-dropped.md), so every backend gets the check and nothing is solved. The run's status is `refused`. A dry run makes the same check.
- **The check is on the rigid motions themselves.** In small displacements a rigid motion is a translation and a rotation: 3 numbers in 2D, 6 in 3D. Each displacement component a condition holds at a node is one linear equation on them. The motions that satisfy all the equations are free.
- **The code stays `backend.not_well_posed`,** at `boundary_conditions`. `found` names each free motion: `x`, `y` or `z` for a slide, `rotation about x`, or `rotation about (1, 1, 0)` for a direction off the axes. In 2D the message gives the point the body turns about.
- **Supports closer than a millionth of the body's size to a line or a point** hold no better than one. The mesher finds regions to the same tolerance.
- **The check before meshing stays** for a slide along an axis, which needs no mesh for a `rectangle` or `box`.

## Alternatives rejected

- **Checking in each engine,** from its matrix or its degrees of freedom. Every backend would need its own, and the case would already have been translated and started.
- **Looking for zero eigenvalues of the matrix.** It costs more than the solve and needs a tolerance that depends on the material and the mesh.
- **Adding a support to stop the motion.** The user has not asked for it, and it changes the reactions ([0008](0008-capability-manifests-fail-fast.md)).

## Consequences

- The core reads the nodes and boundary facets of the mesh file, in elastic cases only.
- A case whose loads happen to balance, so that an iterative solver could return one of the many solutions, is refused too.
- A case free along z of a mesh from a file now ends as `refused`, not `failed`.
- The body is taken as one piece. Two parts that do not touch, with only one of them held, are not detected.
