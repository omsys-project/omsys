# 0024. Geometry from files or a few built-in shapes

- Status: Accepted
- Date: 2026-12-13

## Decision

- Geometry comes either from an **external file** (STEP, a Gmsh `.geo` script, or an existing mesh) or from a few **built-in shapes**: box, cylinder, rectangle, plus boolean operations, all built through Gmsh's OpenCASCADE kernel.
- Gmsh builds the mesh ([0007](0007-pre-and-post-processing-scope.md)).
- Named regions are attached to faces by tag, or picked with box or plane selectors.
- There is no geometry DSL beyond those shapes.
- The schema reserves room for spline (NURBS) geometry for IGA, without implementing it in the first release.

## Consequences

- Complex geometry stays the job of CAD tools; omsys imports it.
