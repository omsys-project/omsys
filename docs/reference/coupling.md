# Coupling

A case can hold two physics blocks that act on each other across a boundary they share, each solved by an engine of its own ([ADR 0089](../adr/0089-coupling-section.md)).

!!! note "What is solved so far"
    FEniCSx takes part in a coupled run with `heat_transfer`, in one block or both ([ADR 0092](../adr/0092-fenicsx-in-a-coupled-run.md)), and OpenFOAM with `thermal_flow` ([ADR 0094](../adr/0094-openfoam-in-a-coupled-run.md)). MFEM refuses a coupled case with `backend.unsupported_coupling`.

```yaml
physics:
  plate:
    type: heat_transfer
    region: left
    material: steel
    initial_temperature: 20 degC
    boundary_conditions:
      - { boundary: cold, type: temperature, value: 20 degC }
  block:
    type: heat_transfer
    region: right
    material: copper
    initial_temperature: 20 degC
    boundary_conditions:
      - { boundary: hot, type: temperature, value: 80 degC }
coupling:
  contact:
    between: [plate, block]
    interface: middle                       # the boundary region they share
    exchange:
      - { field: temperature, from: block } # the condition `plate` gets on the interface
      - { field: heat_flux, from: plate }   # the condition `block` gets
    strength: strong
solver:
  time: { end: 10 min, step: 10 s }
```

## The section

| Key | Meaning |
|---|---|
| `between` | The two physics blocks. Each has a `region` of its own. |
| `interface` | The boundary region the two domains share. |
| `exchange` | One or two fields, each with the block it comes from. The other block takes the field as its condition on the interface, so it gives no temperature, heat flux or convection of its own there. Conditions on the velocity of a flow stay. |
| `strength` | `one_way`, `two_way` or `strong`, below. |
| `strategy` | `partitioned` (the default): each block has a solver of its own. `monolithic`: [one solver for both](#both-blocks-as-one-system). |
| `advanced` | Settings omsys otherwise chooses, below. |

The fields are those both blocks have as coupling fields in the [catalog](catalog/index.md):

- `temperature`: the temperature of the block it comes from.
- `heat_flux`: the heat leaving that block per unit area. It enters the other block, as a `heat_flux` condition does.

Which block gives which field does not change what a `strong` coupling solves, but it can change whether its steps converge. FEniCSx can take and give either field. OpenFOAM takes a heat flux and gives a temperature, so beside a flow write `{ field: temperature, from: <flow> }` and `{ field: heat_flux, from: <solid> }`.

## Strength

| `strength` | `exchange` | In each time step |
|---|---|---|
| `one_way` | one field | The first block is solved, then the other with its field. |
| `two_way` | two, one from each block | Each block is solved once, with the other's last values. The two sides agree only as far as the time step is short. |
| `strong` | two, one from each block | The blocks are solved again and again until the exchanged fields no longer change. |

A `two_way` coupling can be unstable: the error grows from step to step, and a shorter step does not help. It depends on the materials and on which block gives the temperature. When the result grows without reason, give the temperature from the other block, or use `strong`.

A `partitioned` run steps through time, so the case needs `solver.time`. A steady state is where a long enough run ends.

## Both blocks as one system

Two `heat_transfer` blocks can be solved as one system by one backend ([ADR 0124](../adr/0124-monolithic-coupling.md)). Add one line to a `strong` coupling:

```yaml
coupling:
  contact:
    between: [plate, block]
    interface: middle
    exchange:
      - { field: temperature, from: block }
      - { field: heat_flux, from: plate }
    strength: strong
    strategy: monolithic
```

The temperature and the heat flux then agree on the interface to round-off, with nothing to repeat and nothing that can fail to converge. The case may also be steady, without `solver.time`, and preCICE is not needed. Use it whenever one backend can solve both blocks, and `partitioned` when each needs a backend of its own.

- FEniCSx solves it. Name one backend, not one for each block.
- The run has one mesh, one set of results and one balance for both blocks, and no `blocks/` folder. Queries and benchmark rules take no block.
- The `interface` must be the whole boundary the blocks share, since one system joins them wherever they touch. Otherwise the run is refused with `mesh.blocks_do_not_fit`.
- `exchange` still names both fields. Which block gives which has no effect.
- `advanced` does not apply, and is refused.
- Blocks that start at different temperatures start at the mean of the two on the interface, and the run says so.

## Advanced settings

omsys chooses these, and the run record names what it chose. Under `advanced`, a case can set:

| Key | Values | Default | For |
|---|---|---|---|
| `scheme` | `serial`: the blocks take turns; `parallel`: both at once, from each other's last values | `serial`, the block that gives the temperature first | every strength |
| `mapping` | `nearest_neighbor`, or `rbf`, interpolation with radial basis functions | `rbf` | every strength |
| `relative_tolerance` | The change of the interface temperature from one repeat to the next, relative to its norm in kelvin, at which a time step is done | 1e-6 | `strong` |
| `max_iterations` | The most times a time step is repeated; one that needs more fails the run | 50 | `strong` |
| `acceleration` | `none`, `constant`, `aitken` or `quasi_newton` | `quasi_newton` | `strong` |
| `relaxation` | The share of a new value taken into the next guess, above 0 and at most 1 | 0.5 | `strong` |

One that would have no effect is refused with `coupling.setting_not_used`.

## Running

```bash
omsys run plates.yaml --backend plate=fenicsx,block=fenicsx
```

`--backend` names one backend for each physics block, or one for both. `auto` has omsys choose, for both blocks or for one: `plate=fenicsx,block=auto`.

The two solvers run at the same time ([ADR 0091](../adr/0091-coupled-runs.md)). Each runs on the number of MPI ranks under `resources`, and together they count against the [limits](configuration.md). When one fails, omsys stops the other.

Each block has a [run directory](run-record.md#coupled-runs) of its own, with its mesh, its checks and its report. Name the block to query its results:

```bash
omsys query runs/plates-1 contents
omsys query runs/plates-1 stats temperature --block plate
```

## One block after the other

A block that only needs a result of another takes it with `from`, and needs no `coupling` section ([ADR 0109](../adr/0109-blocks-solved-in-turn.md)). So far `linear_elasticity` takes its `temperature` from a `heat_transfer` block on the same region, for thermal stress in a steady run:

```yaml
materials:
  steel:
    conductivity: 45 W/(m*K)
    youngs_modulus: 200 GPa
    poisson_ratio: 0.3
    thermal_expansion: 12e-6 1/K
physics:
  heat:
    type: heat_transfer
    region: wall
    material: steel
    boundary_conditions:
      - { boundary: inside, type: temperature, value: 120 degC }
      - { boundary: outside, type: temperature, value: 20 degC }
  stress:
    type: linear_elasticity
    region: wall
    material: steel
    plane: strain
    temperature: { from: heat }
    reference_temperature: 20 degC
    boundary_conditions:
      - { boundary: bottom, type: displacement, y: 0 m }
      - { boundary: left, type: displacement, x: 0 m }
```

The heat block is solved first and the stress after it, each on the same mesh and with the backend you name for it. Both are steady, and preCICE is not needed. Each block has its own run directory and is queried by its name, as above.

## preCICE

omsys couples solvers with [preCICE](https://precice.org) and writes its configuration from this section ([ADR 0090](../adr/0090-precice-configuration.md)). There is nothing to write by hand.

FEniCSx needs preCICE in its own environment, where `pixi run precice` builds it. Without it, FEniCSx refuses a coupled case with `backend.precice_missing`. It couples the time schemes `implicit_euler` and `bdf2`, not `crank_nicolson`.

OpenFOAM needs it in its container, for which `pixi run openfoam-precice` builds it, with preCICE's OpenFOAM adapter ([OpenFOAM backend](backends/openfoam.md#coupled-runs)).
