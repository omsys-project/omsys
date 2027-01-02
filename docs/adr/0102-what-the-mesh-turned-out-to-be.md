# 0102. Region sizes and element quality in the run record

- Status: Accepted
- Date: 2027-01-02
- Amends: [0054](0054-gmsh-mesher.md) (what the mesher reports), [0078](0078-dry-run.md) (what a dry run returns)

## Context

A selector that caught the wrong face, or one face too many, still gives a valid mesh and a run that succeeds with wrong numbers. Nothing said what a region turned out to be ([#113](https://github.com/omsys-project/omsys/issues/113)). Nor did anything say how well shaped the elements were ([#115](https://github.com/omsys-project/omsys/issues/115)).

## Decision

- **For each named region** the mesher returns its measure (length, area or volume), its number of cells or facets, and the smallest and largest coordinates of its nodes. The measure is integrated over the elements of the mesh, curved ones included, so it is that of what is solved and not of the ideal geometry.
- **For each domain** it returns the quality of its elements: the lowest, the value 5 % are below, the median, and how many are below 0.1.
- **The quality is one measure:** the inverse condition number of the map from the regular element, at the element's worst point (Gmsh's `minSICN`; P. M. Knupp, "Algebraic mesh quality metrics", SIAM Journal on Scientific Computing 23 (2001) 193-218). It is 1 for a regular element and 0 for a flat one, and is defined for every element shape.
- **Below 0.1 is a warning,** `mesh.poor_elements`. For a triangle with sides *a*, *b*, *c* and area *A* the measure is 4√3 *A* / (*a*² + *b*² + *c*²), so a triangle with two equal sides has 0.1 when the angle between them is 3.3°. The limit is where such slivers start, not a limit on the error.
- **An element that is flat or folded over is an error,** `mesh.inverted_elements`: its map changes sign at its nodes, or its quality is 0. An element listed the other way round is neither.
- They are in `run.json`, the report, the dry run and `omsys query … contents`.

## Alternatives rejected

- **Several quality measures side by side.** Each has its own scale and threshold, and they mostly agree on which elements are bad.
- **The limits of the Verdict library.** They ask for a scaled Jacobian of 0.5 for tetrahedra, which ordinary meshes of sound geometry do not reach everywhere; a warning on every run is not read.
- **An expected size for a region in the case file,** checked after meshing. It changes the schema, and seeing the measure comes first.

## Consequences

- The record and the output schema have new parts, all null for a mesher that does not measure.
- A folded element between its nodes, with a sound map at each of them, is not found.
