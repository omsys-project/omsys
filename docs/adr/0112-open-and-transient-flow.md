# 0112. Flow without heat: an outlet, slip and time

- Status: Accepted
- Date: 2027-01-02
- Amends: [0083](0083-incompressible-flow.md) (`incompressible_flow` was steady and took velocities only), [0084](0084-openfoam-backend.md) and [0093](0093-thermal-flow.md) (what the OpenFOAM backend runs)

## Context

`incompressible_flow` was steady and needed the velocity on its whole boundary. Flow past a body in an open channel could only be posed as `thermal_flow`, with a temperature nobody asked for ([#136](https://github.com/omsys-project/omsys/issues/136)). `thermal_flow` already had an outlet, `slip` and a run in time.

## Decision

- **`incompressible_flow` takes `velocity`, `slip` and `pressure`,** the conditions `thermal_flow` has, with the same meaning. Every boundary needs one, and has only one.
- **It is steady or transient,** by `solver.time` as for the other physics ([0055](0055-solver-section.md)). A run in time needs `initial_velocity`; the start is never assumed to be at rest.
- **The pressure level** is the one prescribed where a boundary has a `pressure` condition, and a mean of 0 over the domain where none has.
- **On OpenFOAM, `simpleFoam` solves the steady form and `pimpleFoam` the one in time,** with the cells, schemes, node values and time schemes of [0093](0093-thermal-flow.md). Both flows share one code path, and `thermal_flow` adds the temperature to it. Conditions stay constant in time.

## Alternatives rejected

- **A start at rest when none is given.** It is a guess about the problem, and the results in time depend on it.
- **`thermal_flow` with an optional temperature in place of both entries.** The catalog would then say less of each case, and existing cases would change their meaning.

## Verification

| Benchmark | What it shows |
|---|---|
| channel with porous walls | the steady order in space, with an inlet, an outlet and convection across the flow |
| half channel that friction stops | the flow in time between open ends, with `slip` on the line of symmetry |

On irregular meshes the error of the first over $h^2$ scatters by about a tenth, so the rate between two sizes close to each other can be off by more than the 0.1 allowed. The benchmark measures it over a factor of 4.

## Consequences

- A `pressure` boundary where fluid flows back in takes the velocity from inside the domain. That is not a physical inlet, and a vortex that leaves through an outlet is only as good as this condition.
