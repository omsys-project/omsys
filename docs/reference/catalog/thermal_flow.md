# `thermal_flow`

<!-- Generated from the omsys/v0.1 schema; do not edit. See ADR 0047. -->

Laminar flow of an incompressible fluid that carries heat, in time.

## Equation

```text
ρ (∂u/∂t + (u·∇)u) = −∇p + μ ∇²u − ρ β (T − T_ref) g,  ∇·u = 0,  ρ c_p (∂T/∂t + u·∇T) = ∇·(k ∇T)
```

## Assumptions

- Incompressible: the density is constant but for its weight, so the velocity is free of divergence.
- With `gravity`, the Boussinesq approximation: the weight of the fluid falls linearly with the temperature. Without it, the temperature does not act on the flow.
- The pressure leaves out the weight of the fluid at rest at T_ref: it is the pressure less ρ g·x.
- Newtonian fluid with a constant viscosity, and no turbulence model.
- Fourier's law with isotropic conductivity k; the heat made by viscous friction is left out.
- Material properties constant (omsys/v0.1).
- Transient: omsys/v0.1 has no steady form. A steady flow is where a long enough run ends.
- Where no boundary has a `pressure` condition, the pressure is free by a constant; its mean over the domain is taken as 0.
- On a two-dimensional mesh, nothing varies or flows across the plane.

Checked in the results of every run; a warning says when one may not hold:

| Check | Assumption | Measured | Holds for | Source of the limit |
|---|---|---|---|---|
| `small_density_change` | The density changes little with the temperature (Boussinesq approximation). | largest relative change of the density, β |T − T_ref| | at most 0.1 | D. D. Gray and A. Giorgini, "The validity of the Boussinesq approximation for liquids and gases", International Journal of Heat and Mass Transfer 19 (1976) 545-551, with errors of up to 10 %. |
| `below_highest_temperature` | The material's properties are those at the temperatures reached. | highest temperature | at most the material's `highest_temperature` | The material's `highest_temperature`. |
| `above_lowest_temperature` | The material's properties are those at the temperatures reached. | lowest temperature | at least the material's `lowest_temperature` | The material's `lowest_temperature`. |

## Example

```yaml
physics:
  body:
    type: thermal_flow
    region: domain
    material: fluid
    initial_velocity: {x: 0.1 m/s}
    initial_temperature: 20 degC
    boundary_conditions:
    - boundary: xmin
      type: velocity
      value: {x: 0.1 m/s}
    - {boundary: xmin, type: temperature, value: 20 degC}
    - {boundary: xmax, type: pressure, value: 0 Pa}
    - boundary: ymin
      type: velocity
      value: {x: 0 m/s}
    - {boundary: ymin, type: heat_flux, value: 500 W/m^2}
    - {boundary: ymax, type: slip}
```

## Material properties

| Property | Symbol | SI unit | Needed for | Allowed values | May vary with |
|---|---|---|---|---|---|
| `density` | ρ | `kg/m^3` | transient | > 0 | — |
| `dynamic_viscosity` | μ | `Pa*s` | transient | > 0 | — |
| `conductivity` | k | `W/(m*K)` | transient | > 0 | — |
| `specific_heat` | c_p | `J/(kg*K)` | transient | > 0 | — |
| `volumetric_expansion` | β | `1/K` | optional | any | — |
| `lowest_temperature` | T_min | `K` | optional | > 0 | — |
| `highest_temperature` | T_max | `K` | optional | > 0 | — |

## Parameters

| Key | Symbol | SI unit | Needed for | Description |
|---|---|---|---|---|
| `initial_velocity` | u₀ | `m/s` | transient | Velocity at the start, by component. |
| `initial_temperature` | T₀ | `K` | transient | Temperature at the start. |
| `gravity` | g | `m/s^2` | optional | Acceleration of gravity, by component; without it, there is no buoyancy. |
| `reference_temperature` | T_ref | `K` | optional | Temperature without buoyancy; required with `gravity`. |

## Optional parts

A backend lists those it solves under `features` in its manifest, and refuses a case that uses another.

| Name | Used by giving | Also needs | Description |
|---|---|---|---|
| `buoyancy` | `gravity` | `reference_temperature`, the material's `volumetric_expansion` | Warm fluid rises and cold fluid sinks (natural convection). |

## Boundary conditions

| `type` | Condition | Description |
|---|---|---|
| `velocity` | `u = value` | Prescribed velocity, by component; components left out are 0 (Dirichlet). A wall at rest is `x: 0 m/s`. |
| `slip` | `u·n = 0, no shear stress` | Nothing flows through, and nothing holds the fluid back along it: a symmetry line, or a wall without friction. |
| `pressure` | `p = value, ∂u/∂n = 0` | An open boundary at a prescribed pressure, for the fluid to leave through. |
| `temperature` | `T = value` | Prescribed temperature (Dirichlet). One boundary can have it and a condition on the flow. |
| `heat_flux` | `k ∇T·n = value` | Heat conducted into the domain per unit area, n the outward normal (Neumann). Boundaries with neither this nor a temperature have the value 0; the flow still carries heat through an open one. |

## Result fields

| Field | Symbol | Rank | SI unit | Description |
|---|---|---|---|---|
| `velocity` | u | vector | `m/s` | Primary unknown. |
| `pressure` | p | scalar | `Pa` | Pressure, less the weight of the fluid at rest; with a mean of 0 over the domain where no boundary prescribes it. |
| `temperature` | T | scalar | `K` | Primary unknown. |
| `heat_flux` | q | vector | `W/m^2` | Conductive heat flux, q = −k ∇T. |

## Coupling fields

`temperature`, `heat_flux`

## Mathematical character

| Run | Type | Linearity | Symmetric | Definiteness | Notes |
|---|---|---|---|---|---|
| transient | parabolic | nonlinear | no | indefinite | A saddle point in every step: the pressure enforces ∇·u = 0. The flow is nonlinear; the temperature is linear once the flow is known. |

## Balance

Checked after every run (mass balance, in `kg/s`; per metre of thickness in 2D): As much fluid flows in through the boundaries as out of them: Σ inflow = 0.

Terms: `inflow`.

Checked after every run (momentum balance, in `N`; per metre of thickness in 2D): The momentum equation holds over the domain, weighted with functions that are 0 on its boundary: Σ (pressure, viscous, carried, buoyancy, storage) = 0.

Terms: `pressure`, `viscous`, `carried`, `buoyancy`, `storage`.

Checked after every run (energy balance, in `W`; per metre of thickness in 2D): The heat equation holds over the domain, weighted with functions that are 0 on its boundary: Σ (conducted, carried, storage) = 0.

Terms: `conducted`, `carried`, `storage`.
