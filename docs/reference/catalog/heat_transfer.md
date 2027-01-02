# `heat_transfer`

<!-- Generated from the omsys/v0.1 schema; do not edit. See ADR 0047. -->

Heat conduction in a solid.

## Equation

```text
ρ c_p ∂T/∂t − ∇·(k ∇T) = Q
```

## Assumptions

- Solid body at rest: no convective transport inside the domain.
- Fourier's law with isotropic conductivity k.
- Material properties constant in time and temperature (omsys/v0.1).
- The time term is present only in transient runs.

Checked in the results of every run; a warning says when one may not hold:

| Check | Assumption | Measured | Holds for | Source of the limit |
|---|---|---|---|---|
| `below_highest_temperature` | The material's properties are those at the temperatures reached. | highest temperature | at most the material's `highest_temperature` | The material's `highest_temperature`. |
| `above_lowest_temperature` | The material's properties are those at the temperatures reached. | lowest temperature | at least the material's `lowest_temperature` | The material's `lowest_temperature`. |

## Example

```yaml
physics:
  body:
    type: heat_transfer
    region: domain
    material: steel
    source: 1e4 W/m^3
    boundary_conditions:
    - {boundary: xmin, type: temperature, value: 100 degC}
    - {boundary: xmax, type: heat_flux, value: 500 W/m^2}
    - {boundary: ymax, type: convection, coefficient: 10 W/(m^2*K), ambient: 20 degC}
```

## Material properties

| Property | Symbol | SI unit | Needed for | Allowed values | May vary with |
|---|---|---|---|---|---|
| `conductivity` | k | `W/(m*K)` | steady, transient | > 0 | position, temperature |
| `density` | ρ | `kg/m^3` | transient | > 0 | position |
| `specific_heat` | c_p | `J/(kg*K)` | transient | > 0 | position, temperature |
| `lowest_temperature` | T_min | `K` | optional | > 0 | — |
| `highest_temperature` | T_max | `K` | optional | > 0 | — |

## Parameters

| Key | Symbol | SI unit | Needed for | Description |
|---|---|---|---|---|
| `source` | Q | `W/m^3` | optional | Volumetric heat source; default 0. |
| `initial_temperature` | T₀ | `K` | transient | Initial temperature; transient runs only. |

## Boundary conditions

| `type` | Condition | Description |
|---|---|---|
| `temperature` | `T = value` | Prescribed temperature (Dirichlet). |
| `heat_flux` | `k ∇T·n = value` | Heat flowing into the domain per unit area, n the outward normal (Neumann). Unlisted boundaries are insulated: value 0. |
| `convection` | `−k ∇T·n = h (T − T∞)` | Heat exchange with surroundings at T∞ (`ambient`) with coefficient h (`coefficient`) (Robin). |

## Result fields

| Field | Symbol | Rank | SI unit | Description |
|---|---|---|---|---|
| `temperature` | T | scalar | `K` | Primary unknown. |
| `heat_flux` | q | vector | `W/m^2` | Conductive heat flux, q = −k ∇T. |

## Coupling fields

`temperature`, `heat_flux`

## Mathematical character

| Run | Type | Linearity | Symmetric | Definiteness | Notes |
|---|---|---|---|---|---|
| steady | elliptic | linear | yes | positive definite | Positive semi-definite and singular when no boundary has a temperature or convection condition. |
| transient | parabolic | linear | yes | positive definite |  |

## Balance

Checked after every run (energy balance, in `W`; per metre of thickness in 2D): The heat stored per unit time equals the heat from sources plus the heat flowing in through the boundaries: Σ (source, heat flux, convection, fixed temperatures) − storage = 0.

Terms: `source`, `heat_flux`, `convection`, `fixed`, `storage`.
