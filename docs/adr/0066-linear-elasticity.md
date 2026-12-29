# 0066. The `linear_elasticity` catalog entry

- Status: Accepted
- Date: 2026-12-14
- Refines: [0047](0047-physics-section-and-heat-transfer.md)
- Refined by: [0069](0069-fenicsx-linear-elasticity.md), [0082](0082-supports-checked-on-the-mesh.md)

## Context

Milestone M2 runs the same model on two engines, FEniCSx and MFEM, and checks both against NAFEMS LE1 ([0019](0019-first-release-backends-and-benchmarks.md)). LE1 is a quarter elliptic membrane in plane stress:

- E = 210 GPa, ν = 0.3;
- symmetry on the two straight edges;
- a uniform outward pressure of 10 MPa on the outer edge;
- the target is the stress σyy = 92.7 MPa at point D (2, 0) (NAFEMS, *The Standard NAFEMS Benchmarks*, TNSB Rev. 3, 1990).

The catalog has only `heat_transfer` ([0047](0047-physics-section-and-heat-transfer.md)). Its values are all scalars. Elasticity needs:

- vectors (body force, traction, displacement);
- a choice between plane stress and plane strain on two-dimensional meshes;
- material properties with allowed ranges (E > 0, −1 < ν < 0.5);
- a physics with no transient form in v0.1.

This is milestone task M2-1.

## Decision

### The entry

Static, small-strain elasticity of an isotropic solid, for the displacement `u`:

```text
−∇·σ(u) = f,  σ = λ tr(ε) I + 2μ ε,  ε = (∇u + ∇uᵀ)/2
λ = Eν / ((1 + ν)(1 − 2ν)),  μ = E / (2(1 + ν))
```

```yaml
physics:
  membrane:
    type: linear_elasticity
    region: domain
    material: steel                     # youngs_modulus, poisson_ratio
    plane: stress                       # 2D meshes only: stress or strain
    body_force: { y: -77 kN/m^3 }       # optional; default 0
    boundary_conditions:
      - { boundary: left,  type: displacement, x: 0 m }        # a roller: y is free
      - { boundary: outer, type: pressure, value: -10 MPa }    # negative pulls outward
      - { boundary: end,   type: traction, value: { x: 5 MPa } }
```

- **Material properties:** `youngs_modulus` `E` and `poisson_ratio` `ν`.
- **`plane`:** `stress` (σzz = 0; λ becomes 2λμ / (λ + 2μ)) or `strain` (εzz = 0).
  - Required on a two-dimensional mesh, and not allowed on a three-dimensional one.
  - Loads are given per unit area or volume, so the thickness does not enter and is not asked for.
- **Body force:** `body_force` `f`, a force per unit volume.
- **Boundary conditions:** boundaries with no condition are free of traction.
  - `displacement`: each component given (`x`, `y`, `z`) is prescribed, and the others are free. One component makes a roller on an axis-aligned boundary, as LE1's symmetry edges need.
  - `traction`: a force per unit area, `σ·n = value`. Components left out are 0.
  - `pressure`: `σ·n = −p n`. A positive pressure pushes on the boundary, as in most engines. LE1's outward pressure is therefore `-10 MPa`.
- **Result fields:**
  - `displacement` (vector);
  - `stress` (rank `tensor`, new). In 2D it holds σzz as well: 0 in plane stress, ν(σxx + σyy) in plane strain;
  - `von_mises_stress` (scalar).
- **Coupling fields:** `displacement` and `stress`.
- **Mathematical character:** steady only. Linear, symmetric and elliptic; positive definite when the displacement conditions leave no rigid-body motion free, and singular otherwise.

### Vectors

A vector is written by its components: `{x: ..., y: ..., z: ...}`, the schema's `vector_field`.

- Each component is a `scalar_field`, a quantity or an expression, so loads can vary in space.
- The property holding the vector names the dimension of its components. The unit converter passes a property's dimension down into a `vector_field`'s components, and into nothing else, and records each one by its own pointer (`.../value/x`).
- Components left out mean 0. A displacement condition has its components `x`, `y` and `z` on the condition itself, and those left out are free. Both need at least one component; the schema annotation `x-omsys-at-least-one-of` names them, so the error says which keys are missing rather than counting entries.
- A `z` component on a two-dimensional mesh is an error, `model.component_out_of_plane`. A list (`[0, 0]`) was rejected because it cannot leave a component out of a displacement.

### Options

A key that takes one of a few words, such as `plane`, is listed under `options` in the catalog annotation, not under `parameters`, which are quantities with a dimension. The catalog page gets an "Options" section.

### Ranges of material properties

A catalog material property may carry a `range` with `exclusive_minimum` and `exclusive_maximum`, checked on the SI value with the new code `material.out_of_range`:

| Property | Range |
|---|---|
| `youngs_modulus` | > 0 |
| `poisson_ratio` | −1 < ν < 0.5; at 0.5, λ is infinite |
| `conductivity`, `density`, `specific_heat` of `heat_transfer` | > 0 |

`poisson_ratio` has the new dimension `dimensionless`, with SI unit `1`. A bare number is the natural way to write it, so strict mode does not warn about one.

### Checks that depend on the mesh

`plane` and `z` components depend on whether the mesh is two- or three-dimensional.

- For a rectangle or a box, validation knows the dimension and checks them: `model.plane_required`, `model.plane_not_allowed`, `model.component_out_of_plane`.
- For `.geo`, STEP and mesh files, the dimension is known only after meshing, so the run makes the same check, with the same codes, beside the mesh-format check and before `translate`.

### Analyses a physics has

The keys of a catalog entry's `character` are the analyses it has. A case asking for another, such as `solver.time` with `linear_elasticity`, is refused with `model.unsupported_analysis`. Transient elasticity (elastodynamics, hyperbolic) can be added later with `density` and an initial state.

## Alternatives rejected

- **Vectors as lists.** Shorter, but a list cannot leave a displacement component free, and `null` entries in a list are hard to read and to point at.
- **A separate `symmetry` (roller) condition.** On curved boundaries it needs a rotated or penalised constraint that engines do differently. Per-component displacements cover axis-aligned symmetry, which is all LE1 needs. A general `symmetry` condition can be added later.
- **A `thickness` for plane stress.** It changes no displacement or stress under loads per unit area or volume. It matters only for point and line loads, which v0.1 does not have.
- **Ranges in the JSON Schema** (`exclusiveMinimum` on the property). Material properties are quantities with units, so the schema cannot compare them before conversion to SI.

## Consequences

- `omsys/v0.1` is still open ([0046](0046-schema-v0-1-part-1.md)), so no version bump is needed.
- `PhysicsBlock` in the generated classes is now `HeatTransfer | LinearElasticity`. Code that reads a block narrows it by its type; the FEniCSx backend translates `heat_transfer` only until it gains elasticity (M2-4).
- Backends that list only `heat_transfer` in their manifest refuse an elasticity case with `backend.unsupported_physics`.
- The generated classes do not check that a displacement condition has a component (`minProperties`). The schema does, and case files are validated against the schema.
- A new physics still needs its benchmarks ([0010](0010-verification-suite-gates-adapters.md)): LE1 comes with the backends (M2-4 to M2-6).
