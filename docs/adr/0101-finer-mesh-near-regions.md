# 0101. A finer mesh near named regions

- Status: Accepted
- Date: 2027-01-02
- Amends: [0046](0046-schema-v0-1-part-1.md) (the `mesh` section), [0054](0054-gmsh-mesher.md) (how element sizes are set)

## Context

`mesh.size` is one size for the whole body. A boundary layer, a hole or a clamped edge needs small elements in one place, and a uniformly fine mesh pays for them everywhere. The only way out was a `.geo` file written by hand ([#158](https://github.com/omsys-project/omsys/issues/158), which holds the proposal).

## Decision

```yaml
mesh:
  generator: gmsh
  size: 10 mm
  refine:
    - {near: hole, size: 1 mm, distance: 20 mm}
```

- **`near`** names a region, a boundary or part of the domain, from any source: a built-in shape's sides, a physical group, or `regions`. Inside a domain region the size is the same everywhere.
- **`size`** is the element size on the region, at most `mesh.size`. **`distance`** is how far from the region the size takes to grow, evenly, to `mesh.size`. Both are required. Where several entries apply, the smallest size counts.
- **The run record and the report give the sizes:** under `mesh.refinements`, what was asked for and the mean length of the element edges on the region, measured in the mesh made.
- **A refinement that is not applied is an error.** When the measured edges are more than twice the size, the run stops with `mesh.not_refined`. A `.geo` file with transfinite curves, which fix the number of elements, is one such case.
- **A `.geo` file keeps the point sizes it sets,** and the smaller size counts. One that sets sizes with Gmsh fields is refused together with `refine` (`mesh.file_has_fields`), since Gmsh takes one background field and one of the two would be dropped.
- **In a coupled case** both blocks refine near the region, whichever block it belongs to.

Gmsh measures the distance to points spread over the region. omsys spaces them at half the size asked for, or closer, and starts the growth one spacing late, so the size asked of Gmsh is never above the one in the case.

## Alternatives rejected

- **A growth rate instead of a distance,** as the proposal sketched. Halving every size at a fixed rate does not halve the elements everywhere: the fine zone also shrinks. A study on several meshes ([#118](https://github.com/omsys-project/omsys/issues/118)) needs meshes that differ by one ratio, which scaling `size` in both places gives with a distance.
- **A default distance.** Any choice decides the cost of the mesh without the user seeing it.
- **Adapting the mesh to the error.** It is worth having, needs an error estimate from each engine, and does not replace saying where the mesh must be fine.

## Consequences

- The schema `omsys/v0.1` and the record `omsys-run/v1` get one optional part each; cases without `refine` are meshed as before.
- The benchmark `heat_transfer/wall_layer` fails on the same mesh without the refinement.
