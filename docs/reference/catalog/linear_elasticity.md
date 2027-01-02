# `linear_elasticity`

<!-- Generated from the omsys/v0.1 schema; do not edit. See ADR 0047. -->

Small deformations of a linear elastic, isotropic solid, at rest under its loads or moving in time.

## Equation

```text
ρ ∂²u/∂t² − ∇·σ(u) = f,  σ = λ tr(ε) I + 2μ ε − (3λ + 2μ) α (T − T_ref) I,  ε = (∇u + ∇uᵀ)/2
```

## Assumptions

- Small displacements and strains: geometry and loads are taken in the undeformed state.
- Hooke's law for an isotropic material: λ = Eν / ((1 + ν)(1 − 2ν)) and μ = E / (2(1 + ν)).
- Without `solver.time` the body is at rest: loads are applied slowly, and inertia is neglected. In time, nothing damps the motion but the time scheme.
- On a two-dimensional mesh, plane stress (σzz = 0, λ replaced by 2λμ / (λ + 2μ)) or plane strain (εzz = 0), as `plane` says; loads are per unit area or volume, so the thickness does not enter.
- The body expands by α (T − T_ref) in every direction, with a temperature the deformation does not change. In plane stress the thickness is free to expand, in plane strain it is not.
- Material properties constant (omsys/v0.1).

Checked in the results of every run; a warning says when one may not hold:

| Check | Assumption | Measured | Holds for | Source of the limit |
|---|---|---|---|---|
| `small_displacement` | Displacements are small, so the loads act on the undeformed shape. | range of the displacement over the size of the body | at most 0.1 | The deflection of a cantilever with a load at its tip, by the theory of large deflections: at a tenth of its length, the linear value is 1.0 % too large (K. E. Bisshopp and D. C. Drucker, Quarterly of Applied Mathematics 3 (1945) 272-275). |
| `small_strain` | Strains are small, so their products are left out. | largest principal strain | at most 0.01 | The Green-Lagrange strain of a bar stretched by ε is ε + ε²/2, so the small strain is 0.5 % off at 0.01. |
| `below_yield` | The material is elastic. | largest von Mises stress | at most the material's `yield_strength` | The material's `yield_strength`, by the von Mises criterion. |

## Example

```yaml
physics:
  body:
    type: linear_elasticity
    region: domain
    material: steel
    plane: stress
    boundary_conditions:
    - {boundary: xmin, type: displacement, x: 0 m}
    - {boundary: ymin, type: displacement, y: 0 m}
    - boundary: xmax
      type: traction
      value: {x: 10 MPa}
    - {boundary: ymax, type: pressure, value: 1 MPa}
```

## Options

| Key | Values | Description |
|---|---|---|
| `plane` | `stress`, `strain` | Plane stress or plane strain; required on two-dimensional meshes, not allowed on three-dimensional ones. |

## Material properties

| Property | Symbol | SI unit | Needed for | Allowed values | May vary with |
|---|---|---|---|---|---|
| `youngs_modulus` | E | `Pa` | steady, transient | > 0 | position |
| `poisson_ratio` | ν | `1` | steady, transient | -1 < value < 0.5 | position |
| `thermal_expansion` | α | `1/K` | optional | any | position |
| `density` | ρ | `kg/m^3` | transient | > 0 | position |
| `yield_strength` | σ_y | `Pa` | optional | > 0 | — |

## Parameters

| Key | Symbol | SI unit | Needed for | Description |
|---|---|---|---|---|
| `body_force` | f | `N/m^3` | optional | Body force per unit volume, by component; default 0. |
| `temperature` | T | `K` | optional | Temperature of the body, which `{from: BLOCK}` takes from a `heat_transfer` block; without it, there is no thermal expansion. |
| `reference_temperature` | T_ref | `K` | optional | Temperature without thermal expansion; required with `temperature`. |
| `initial_displacement` | u₀ | `m` | transient | Displacement at the start, by component; runs in time only. |
| `initial_velocity` | v₀ | `m/s` | transient | Velocity at the start, by component; runs in time only. |

## Optional parts

A backend lists those it solves under `features` in its manifest, and refuses a case that uses another.

| Name | Used by giving | Also needs | Description |
|---|---|---|---|
| `thermal_expansion` | `temperature` | `reference_temperature`, the material's `thermal_expansion` | Expansion with temperature, and the stress it gives where it is held back. |

## Boundary conditions

| `type` | Condition | Description |
|---|---|---|
| `displacement` | `u_i = value_i for each component given` | Prescribed displacement components `x`, `y`, `z` (Dirichlet); components left out are free, so `x: 0 m` alone is a roller on a plane normal to x. |
| `symmetry` | `u·n = 0, no shear stress` | A plane of symmetry in any direction: the body does not move through it, and nothing holds it back along it. The boundary lies in one plane. |
| `traction` | `σ·n = value` | Force per unit area applied to the boundary, by component; components left out are 0 (Neumann). n is the outward normal. |
| `pressure` | `σ·n = −value n` | Pressure pushing on the boundary, along the inward normal; a negative value pulls outward (Neumann). |

## Result fields

| Field | Symbol | Rank | SI unit | Description |
|---|---|---|---|---|
| `displacement` | u | vector | `m` | Primary unknown. |
| `velocity` | v | vector | `m/s` | ∂u/∂t; runs in time only. |
| `stress` | σ | tensor | `Pa` | Cauchy stress σ = λ tr(ε) I + 2μ ε − (3λ + 2μ) α (T − T_ref) I; in plane stress σzz = 0, in plane strain σzz = ν(σxx + σyy) − E α (T − T_ref). |
| `von_mises_stress` | σ_vM | scalar | `Pa` | Von Mises equivalent stress, √(3/2 s:s) with s the deviatoric part of σ. |

## Coupling fields

`displacement`, `stress`

## Mathematical character

| Run | Type | Linearity | Symmetric | Definiteness | Notes |
|---|---|---|---|---|---|
| steady | elliptic | linear | yes | positive definite | Positive semi-definite and singular when the displacement conditions leave a rigid-body motion free. |
| transient | hyperbolic | linear | yes | positive definite | The body's inertia holds it, so no boundary needs a displacement condition. |

## Balance

Checked after every run (force balance, in `N`; per metre of thickness in 2D): The forces on the body add up to its mass times its acceleration, and to zero at rest, component by component: Σ (body force, traction, pressure, supports) − inertia = 0.

Terms: `body_force`, `traction`, `pressure`, `support`, `inertia`.
