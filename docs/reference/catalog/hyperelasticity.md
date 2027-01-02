# `hyperelasticity`

<!-- Generated from the omsys/v0.1 schema; do not edit. See ADR 0047. -->

Large deformations of a rubber-like, isotropic solid at rest under its loads.

## Equation

```text
−∇₀·P = f,  P = μ (F − F⁻ᵀ) + λ ln(J) F⁻ᵀ,  F = I + ∇₀u,  J = det F
```

## Assumptions

- Large displacements, rotations and strains: the equilibrium is that of the deformed body, stated on its undeformed shape.
- The compressible neo-Hookean model, with the energy μ/2 (F:F − 3 − 2 ln J) + λ/2 (ln J)²: λ = Eν / ((1 + ν)(1 − 2ν)) and μ = E / (2(1 + ν)), so that at small strains it is Hooke's law.
- Nothing is lost or stored by time: no viscosity, no damage, no permanent strain.
- Static: loads are applied slowly, and inertia is neglected. Of several equilibria, as after buckling, the run finds the one it reaches by raising the load from zero.
- On a two-dimensional mesh, plane strain.

## Example

```yaml
physics:
  body:
    type: hyperelasticity
    model: neo_hookean
    region: domain
    material: rubber
    plane: strain
    boundary_conditions:
    - {boundary: xmin, type: displacement, x: 0 m, y: 0 m}
    - {boundary: xmax, type: displacement, x: 5 cm}
    - {boundary: ymax, type: pressure, value: 10 kPa}
```

## Options

| Key | Values | Description |
|---|---|---|
| `model` | `neo_hookean` | The model of the material; required. |
| `plane` | `strain` | Plane strain; required on two-dimensional meshes, not allowed on three-dimensional ones. |

## Material properties

| Property | Symbol | SI unit | Needed for | Allowed values | May vary with |
|---|---|---|---|---|---|
| `youngs_modulus` | E | `Pa` | steady | > 0 | position |
| `poisson_ratio` | ν | `1` | steady | -1 < value < 0.5 | position |

## Parameters

| Key | Symbol | SI unit | Needed for | Description |
|---|---|---|---|---|
| `body_force` | f | `N/m^3` | optional | Body force per unit of undeformed volume, by component; default 0. |

## Boundary conditions

| `type` | Condition | Description |
|---|---|---|
| `displacement` | `u_i = value_i for each component given` | Prescribed displacement components `x`, `y`, `z` (Dirichlet); components left out are free, so `x: 0 m` alone is a roller on a plane normal to x. |
| `symmetry` | `u·n = 0, no shear stress` | A plane of symmetry in any direction: the body does not move through it, and nothing holds it back along it. The boundary lies in one plane. |
| `traction` | `P·n₀ = value` | Force per unit of undeformed area, by component; it keeps its direction as the body deforms. Components left out are 0. |
| `pressure` | `σ·n = −value n` | Pressure pushing on the deformed boundary, along its inward normal: it turns and grows with the boundary. |

## Result fields

| Field | Symbol | Rank | SI unit | Description |
|---|---|---|---|---|
| `displacement` | u | vector | `m` | Primary unknown, at the points of the undeformed body. |
| `stress` | σ | tensor | `Pa` | Cauchy stress σ = P Fᵀ / J, the force per deformed area, at the points of the undeformed body. |
| `von_mises_stress` | σ_vM | scalar | `Pa` | Von Mises equivalent stress, √(3/2 s:s) with s the deviatoric part of σ. |

## Coupling fields

`displacement`, `stress`

## Mathematical character

| Run | Type | Linearity | Symmetric | Definiteness | Notes |
|---|---|---|---|---|---|
| steady | elliptic | nonlinear | no | indefinite | The linearised system is symmetric without a `pressure` condition, and positive definite where the body is stable. |

## Balance

Checked after every run (force balance, in `N`; per metre of thickness in 2D): The forces on the deformed body add up to zero, component by component: Σ (body force, traction, pressure, supports) = 0.

Terms: `body_force`, `traction`, `pressure`, `support`.
