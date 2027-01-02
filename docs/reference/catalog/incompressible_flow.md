# `incompressible_flow`

<!-- Generated from the omsys/v0.1 schema; do not edit. See ADR 0047. -->

Steady laminar flow of an incompressible Newtonian fluid.

## Equation

```text
ρ (u·∇)u = −∇p + μ ∇²u,  ∇·u = 0
```

## Assumptions

- Incompressible: the density is constant, so the velocity is free of divergence and the flow through the whole boundary adds up to zero.
- Newtonian fluid with a constant viscosity.
- Laminar: no turbulence model.
- Steady: omsys/v0.1 has no transient flow.
- The velocity is given on the whole boundary, which leaves the pressure free by a constant; its mean over the domain is taken as 0.
- On a two-dimensional mesh, nothing varies or flows across the plane.
- No body force, and material properties constant (omsys/v0.1).

## Example

```yaml
physics:
  body:
    type: incompressible_flow
    region: domain
    material: fluid
    boundary_conditions:
    - boundary: xmin
      type: velocity
      value: {x: 0 m/s}
    - boundary: xmax
      type: velocity
      value: {x: 0 m/s}
    - boundary: ymin
      type: velocity
      value: {x: 0 m/s}
    - boundary: ymax
      type: velocity
      value: {x: 1 m/s}
```

## Material properties

| Property | Symbol | SI unit | Needed for | Allowed values | May vary with |
|---|---|---|---|---|---|
| `density` | ρ | `kg/m^3` | steady | > 0 | — |
| `dynamic_viscosity` | μ | `Pa*s` | steady | > 0 | — |

## Boundary conditions

| `type` | Condition | Description |
|---|---|---|
| `velocity` | `u = value` | Prescribed velocity, by component; components left out are 0 (Dirichlet). A wall at rest is `x: 0 m/s`. Every boundary needs a condition. |

## Result fields

| Field | Symbol | Rank | SI unit | Description |
|---|---|---|---|---|
| `velocity` | u | vector | `m/s` | Primary unknown. |
| `pressure` | p | scalar | `Pa` | Pressure, with a mean of 0 over the domain. |

## Coupling fields

`velocity`, `pressure`

## Mathematical character

| Run | Type | Linearity | Symmetric | Definiteness | Notes |
|---|---|---|---|---|---|
| steady | elliptic | nonlinear | no | indefinite | A saddle point: the pressure enforces ∇·u = 0. Convection makes it nonlinear, and more so as the Reynolds number grows. |
