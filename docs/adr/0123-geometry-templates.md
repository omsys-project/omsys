# 0123. Templates of common parts

- Status: Accepted
- Date: 2027-01-02
- Amends: [0024](0024-geometry.md) (built-in shapes only)

## Context

Some parts come up again and again: a plate with a hole, a bracket, a piece of a pipe. A CAD file for each is too much, and a `.geo` script written from scratch hides its mistakes ([#114](https://github.com/omsys-project/omsys/issues/114)). Combined shapes ([0117](0117-round-and-combined-shapes.md)) cover some of them, but not a fillet or a sector, and their sides get names made of two.

## Decision

- **`geometry: {template: NAME, ...}`** draws one part from named sizes with units. Each template is a definition of its own in the schema, so its parameters are checked and documented like any other key.
- **The first three are `plate_with_hole`, `l_bracket` and `pipe_sector`,** all in 2D. Each has a page with a picture, and a benchmark.
- **Each side has a name that says what it is.** The names are known before meshing, so a wrong one is found when the case is checked.
- **Every parameter is required,** and one outside its limits is `model.template_parameter`.
- **The mesher draws a template through Gmsh's API.** No script is filled in, so no value of a case becomes code.
- **This is not a geometry language.** A template takes sizes and cannot be combined, moved or nested. Adding one changes the schema and needs a benchmark.
- **Angles have a dimension of their own,** so `90 deg` is converted like any other quantity.

## Alternatives rejected

- **`.geo` files with parameters.** Gmsh can set numbers from outside, but the schema could not check the names, the units or the limits of what a file expects.
- **Templates as parts of a combined shape.** They would need a place and an angle, which is a step towards a geometry language.
- **Defaults for sizes.** A bracket without a stated fillet has one all the same, which the user should know.

## Verification

Three benchmarks: Kirsch's plate with a hole; an L-bracket with a different heat flux into each of its straight sides, so a wrong name or size shows; and heat through three quarters of a pipe wall.

## Consequences

- Parts in 3D, notched bars and the like can follow as templates of their own.
