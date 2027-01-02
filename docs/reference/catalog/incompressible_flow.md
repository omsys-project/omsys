# `incompressible_flow`

<!-- Generated from the omsys/v0.1 schema; do not edit. See ADR 0047. -->

Laminar flow of an incompressible Newtonian fluid, steady or in time.

## Equation

```text
ρ (∂u/∂t + (u·∇)u) = −∇p + μ ∇²u,  ∇·u = 0  (steady: ∂u/∂t = 0)
```

## Assumptions

- Incompressible: the density is constant, so the velocity is free of divergence and the flow through the whole boundary adds up to zero.
- Newtonian fluid with a constant viscosity.
- Laminar: no turbulence model.
- Where no boundary has a `pressure` condition, the pressure is free by a constant; its mean over the domain is taken as 0.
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
      value: {x: 0.1 m/s}
    - {boundary: xmax, type: pressure, value: 0 Pa}
    - boundary: ymin
      type: velocity
      value: {x: 0 m/s}
    - {boundary: ymax, type: slip}
```

## Material properties

| Property | Symbol | SI unit | Needed for | Allowed values | May vary with |
|---|---|---|---|---|---|
| `density` | ρ | `kg/m^3` | steady, transient | > 0 | — |
| `dynamic_viscosity` | μ | `Pa*s` | steady, transient | > 0 | — |

## Parameters

| Key | Symbol | SI unit | Needed for | Description |
|---|---|---|---|---|
| `initial_velocity` | u₀ | `m/s` | transient | Velocity at the start, by component. |

## Boundary conditions

| `type` | Condition | Description |
|---|---|---|
| `velocity` | `u = value` | Prescribed velocity, by component; components left out are 0 (Dirichlet). A wall at rest is `x: 0 m/s`. |
| `slip` | `u·n = 0, no shear stress` | Nothing flows through, and nothing holds the fluid back along it: a symmetry line, or a wall without friction. |
| `pressure` | `p = value, ∂u/∂n = 0` | An open boundary at a prescribed pressure, for the fluid to leave through. |

## Result fields

| Field | Symbol | Rank | SI unit | Description |
|---|---|---|---|---|
| `velocity` | u | vector | `m/s` | Primary unknown. |
| `pressure` | p | scalar | `Pa` | Pressure; with a mean of 0 over the domain where no boundary prescribes it. |
| `mesh_displacement` | d | vector | `m` | How far each place of the mesh has moved from where the case draws it; only beside a solid that moves. Every result is given at the place as drawn. |

## Coupling fields

`force`, `displacement`

## Mathematical character

| Run | Type | Linearity | Symmetric | Definiteness | Notes |
|---|---|---|---|---|---|
| steady | elliptic | nonlinear | no | indefinite | A saddle point: the pressure enforces ∇·u = 0. Convection makes it nonlinear, and more so as the Reynolds number grows. |
| transient | parabolic | nonlinear | no | indefinite | A saddle point in every step: the pressure enforces ∇·u = 0. |

## Balance

Checked after every run (mass balance, in `kg/s`; per metre of thickness in 2D): As much fluid flows in through the boundaries as out of them: Σ inflow = 0.

Terms: `inflow`.

Checked after every run (momentum balance, in `N`; per metre of thickness in 2D): The momentum equation holds over the domain, weighted with functions that are 0 on its boundary: Σ (pressure, viscous, carried, storage) = 0.

Terms: `pressure`, `viscous`, `carried`, `storage`.
