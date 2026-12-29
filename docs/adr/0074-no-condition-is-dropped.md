# 0074. No boundary condition is dropped, and no result is not a number

- Status: Accepted
- Date: 2026-12-16
- Refined by: [0082](0082-supports-checked-on-the-mesh.md)
- Amended by: [0081](0081-stopping-engines-and-malformed-input.md) (a named domain needs physics)
- Refines: [0054](0054-gmsh-mesher.md), [0050](0050-validation-errors.md), [0062](0062-verification-harness.md)

## Context

A review after milestone M2 found runs that ended as `succeeded` with wrong numbers, on both engines:

- A region of the `regions` section on the same edge as `xmin` put the edge in two physical groups. An engine reads one tag per facet, so a condition on the other group was dropped.
- The tolerance for finding a shape's sides was never below 1e-6 m. On a square of 0.5 µm, or a strip 1 µm thick, opposite sides each selected all four edges.
- A plane selected a curved edge or face whose vertices lie in it, such as the arc of a half disc. [0054](0054-gmsh-mesher.md) accepted this as rare.
- Two temperatures on one boundary were accepted, and one was dropped.
- FEniCSx reported a solution of NaN as converged, and `omsys verify` passed an error of NaN, since NaN is not above any tolerance.

[0008](0008-capability-manifests-fail-fast.md) rules out silent substitution, and these are cases of it.

## Decision

- **Physical groups never overlap.** Regions of the same entities share one group, and so one tag. A region the physics uses gets its group before one it does not use, and an unused region that overlaps another is left out of the mesh. The mesher refuses the case with `mesh.overlapping_regions` when two used regions share only part of their entities, or when leaving out an unused domain would remove its cells from the mesh.
- **The tolerance follows the geometry:** a millionth of the model's size plus 1e-6 m, as before, but at most a hundredth of the smallest edge. A plane takes ten times that. Boxes and planes are compared with points of the entities, not with OpenCASCADE's padded bounding boxes.
- **Curved entities are sampled.** A box, a plane or a built-in side selects an entity only when its vertices and points sampled along it (16 steps in each parameter) all lie there. Entities of a mesh file are looked at through their nodes.
- **One value per quantity and boundary.** Two conditions that fix the temperature, or the same displacement component, on one boundary give `model.conflicting_conditions`. Validation compares names. After meshing the core compares tags, since two names may be one boundary. Loads are not compared, because they add up, and a load on a fixed boundary is taken by the support.
- **The engines check what they read and compute.** A condition whose tag has no facets gives `backend.boundary_not_in_mesh`. A prescribed value or a solution that is NaN or infinite gives `backend.non_finite_value`, and there is no result.
- **An exact solution must be finite** where it is compared, or the benchmark gives `verify.unsupported_result`. A `max_error` rule passes only when every error is at or below the tolerance, which NaN is not.

## Alternatives rejected

- **Several groups per facet, resolved in each backend.** Gmsh's format allows it, but the mesh readers of dolfinx and MFEM keep one tag per facet, so every backend would need its own reader.
- **Refusing every overlap.** A region on a side that a shape also names would then be an error, though the case is clear.

## Consequences

- A run record lists only the regions the mesh holds, and two regions may have the same tag.
- Cases with two used regions that overlap in part, which used to run with a wrong result, now fail. The regions have to be split.
- A very short edge in an imported geometry makes the tolerance small, so a box or plane there must be given as exactly.
- Sampling is not a proof: a curved entity that leaves a plane only between samples would still be selected.
