# 0089. The `coupling` section

- Status: Accepted
- Date: 2027-01-01
- Refines: [0006](0006-partitioned-coupling-precice.md), [0018](0018-generated-precice-config.md), [0047](0047-physics-section-and-heat-transfer.md)

## Context

[0006](0006-partitioned-coupling-precice.md) asks the schema to describe coupling independently of how it is solved: which physics, at which interface, which fields, and how strongly. Until now a case held exactly one physics block. This is milestone task M5-1. The first coupled case to run is heat passing between a fluid and a solid.

Before this was written, the preCICE tutorial "flow over a heated plate" was run with OpenFOAM and FEniCSx in the way omsys isolates them ([0088](0088-dolfinx-0-11.md)), so the section describes something known to be solvable.

## Decision

### The section

```yaml
coupling:
  contact:
    between: [plate, block]
    interface: middle
    exchange:
      - { field: temperature, from: block }
      - { field: heat_flux, from: plate }
    strength: strong                         # one_way, two_way or strong
    advanced: { acceleration: aitken }       # optional
```

- **One case, one geometry, two physics blocks.** Each block has its own `region`, and the blocks share the boundary region `interface`. `physics` takes at most two blocks and `coupling` one entry, in `omsys/v0.1`.
- **Two blocks need a `coupling`.** Two that do not act on each other are two cases. Refusing them means no one gets uncoupled results from a case they took for a coupled one.
- **`exchange` names a field and where it comes from.** The other block takes it as its condition on the interface. A thermal condition of its own there is refused, since one of the two would be dropped ([0074](0074-no-condition-is-dropped.md)). Conditions on something else stay, such as the velocity of a flow on a wall it shares with a solid.
- **The fields** are `temperature` and `heat_flux`, and both blocks must list them as coupling fields in the catalog. Others come with their first benchmark. A heat flux is the heat leaving the block it comes from, so it enters the other with the sign of a `heat_flux` condition.
- **`strength`** is part of the model, since it changes what is solved: `one_way` with one field, `two_way` with each block solved once per time step, `strong` with the step repeated until the fields stop changing.
- **`advanced`** holds what [0018](0018-generated-precice-config.md) calls overrides: `scheme`, `mapping`, `relative_tolerance`, `max_iterations`, `acceleration` and `relaxation`. The names are omsys's own words, not preCICE's, and the values are a closed list. The defaults are decided with the generator (M5-2).
- **The case needs `solver.time`,** and both blocks step together with it. preCICE couples in time windows. A steady coupled solve needs a convention of its own, left until a case needs it.

### Which engine solves which block

This stays out of the case file, as for one block: `--backend` will name one per block. It is decided with the launch (M5-3), with the backend contract.

### Until coupled runs exist

`omsys check` validates a coupled case. Every backend refuses it with `backend.unsupported_coupling`, before meshing.

## Alternatives rejected

- **A boundary condition type `coupled` in each block.** The two halves could contradict each other, and neither says how strong the coupling is.
- **Inferring the exchange from the physics.** For heat, either side may give the temperature, and the choice decides whether the iteration converges.
- **preCICE's own options under `advanced`.** They would tie the case to one strategy and one version, against 0006.
- **A `strategy` key now.** There is one strategy. The key can be added with the second without breaking a case.
- **A case file per block.** The interface, the materials and the time stepping would be written twice and could differ.

## Consequences

- `omsys/v0.1` is still open ([0046](0046-schema-v0-1-part-1.md)), so no version bump is needed. Every case valid before stays valid.
- A geometry with two domains comes from a file, or from regions selected on one; the built-in shapes have a single domain.
- More than two blocks, several interfaces and other fields need wider limits, not a new form.
