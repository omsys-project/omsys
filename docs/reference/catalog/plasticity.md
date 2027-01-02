# `plasticity`

<!-- Generated from the omsys/v0.1 schema; do not edit. See ADR 0047. -->

Small deformations of a solid that yields, such as a metal, under loads that follow each other.

## Equation

```text
−∇·σ = f,  σ = λ tr(ε) I + 2μ (ε − ε_p),  σ_vM ≤ σ_y + H p
```

## Assumptions

- Small displacements, rotations and strains.
- Linear elasticity up to the von Mises stress σ_y. Beyond it the plastic strain ε_p grows along the deviatoric stress, and the yield stress rises by H for each unit of the equivalent plastic strain p (linear isotropic hardening). H = 0 is a material that does not harden.
- The yield stress is the same in tension and compression, also after yielding: no Bauschinger effect.
- The body is in equilibrium at every moment: no inertia, and the material does not depend on the rate. `t` only orders the loads.
- At the start the body has no load, no stress and no plastic strain. A load the case gives at the start comes on in the first step.
- On a two-dimensional mesh, plane strain.

Checked in the results of every run; a warning says when one may not hold:

| Check | Assumption | Measured | Holds for | Source of the limit |
|---|---|---|---|---|
| `small_displacement` | Displacements are small, so the loads act on the undeformed shape. | range of the displacement over the size of the body | at most 0.1 | The deflection of a cantilever with a load at its tip, by the theory of large deflections: at a tenth of its length, the linear value is 1.0 % too large (K. E. Bisshopp and D. C. Drucker, Quarterly of Applied Mathematics 3 (1945) 272-275). |
| `small_plastic_strain` | Strains are small, so their products are left out. | largest equivalent plastic strain | at most 0.01 | The Green-Lagrange strain of a bar stretched by ε is ε + ε²/2, so the small strain is 0.5 % off at 0.01. |

## Example

```yaml
physics:
  body:
    type: plasticity
    model: von_mises
    region: domain
    material: steel
    plane: strain
    boundary_conditions:
    - {boundary: xmin, type: displacement, x: 0 m, y: 0 m}
    - boundary: xmax
      type: traction
      value:
        x: {expression: 300*sin(pi*t/2), unit: MPa}
```

## Options

| Key | Values | Description |
|---|---|---|
| `model` | `von_mises` | When the material yields and how it hardens; required. |
| `plane` | `strain` | Plane strain; required on two-dimensional meshes, not allowed on three-dimensional ones. |

## Material properties

| Property | Symbol | SI unit | Needed for | Allowed values | May vary with |
|---|---|---|---|---|---|
| `youngs_modulus` | E | `Pa` | transient | > 0 | position |
| `poisson_ratio` | ν | `1` | transient | -1 < value < 0.5 | position |
| `yield_strength` | σ_y | `Pa` | transient | > 0 | position |
| `hardening_modulus` | H | `Pa` | transient | ≥ 0 | position |

## Parameters

| Key | Symbol | SI unit | Needed for | Description |
|---|---|---|---|---|
| `body_force` | f | `N/m^3` | optional | Body force per unit volume, by component; default 0. |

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
| `stress` | σ | tensor | `Pa` | Cauchy stress σ = λ tr(ε) I + 2μ (ε − ε_p). |
| `von_mises_stress` | σ_vM | scalar | `Pa` | Von Mises equivalent stress, √(3/2 s:s) with s the deviatoric part of σ. |
| `equivalent_plastic_strain` | p | scalar | `1` | The plastic strain gathered so far, ∫ √(2/3 dε_p:dε_p); it never falls. |

## Coupling fields

`displacement`, `stress`

## Mathematical character

| Run | Type | Linearity | Symmetric | Definiteness | Notes |
|---|---|---|---|---|---|
| transient | elliptic | nonlinear | yes | indefinite | Equilibrium at every step; the steps carry the history of the loads. The linearised system is positive definite while the body can carry more load. |

## Balance

Checked after every run (force balance, in `N`; per metre of thickness in 2D): The forces on the body add up to zero, component by component: Σ (body force, traction, pressure, supports) = 0.

Terms: `body_force`, `traction`, `pressure`, `support`.
