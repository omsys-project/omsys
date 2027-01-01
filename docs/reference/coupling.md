# Coupling

A case can hold two physics blocks that act on each other across a boundary they share, each solved by an engine of its own ([ADR 0089](../adr/0089-coupling-section.md)).

!!! note "Not solved yet"
    omsys checks a coupled case, and no backend can run one yet: each refuses it with `backend.unsupported_coupling`. Running them is milestone M5 ([roadmap](../roadmap.md)).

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
| `advanced` | Settings omsys otherwise chooses, below. |

The fields are those both blocks have as coupling fields in the [catalog](catalog/index.md):

- `temperature`: the temperature of the block it comes from.
- `heat_flux`: the heat leaving that block per unit area. It enters the other block, as a `heat_flux` condition does.

Which block gives which field does not change what a `strong` coupling solves, but it can change whether its steps converge.

## Strength

| `strength` | `exchange` | In each time step |
|---|---|---|
| `one_way` | one field | The first block is solved, then the other with its field. |
| `two_way` | two, one from each block | Each block is solved once, with the other's last values. The two sides agree only as far as the time step is short. |
| `strong` | two, one from each block | The blocks are solved again and again until the exchanged fields no longer change. |

A coupled run steps through time, so the case needs `solver.time`. A steady state is where a long enough run ends.

## Advanced settings

omsys chooses these, and the run record will name what it chose. Under `advanced`, a case can set:

| Key | Values | Default | For |
|---|---|---|---|
| `scheme` | `serial`: the blocks take turns; `parallel`: both at once, from each other's last values | `serial`, the block that gives the temperature first | every strength |
| `mapping` | `nearest_neighbor`, or `rbf`, interpolation with radial basis functions | `rbf` | every strength |
| `relative_tolerance` | The change of the interface temperature from one repeat to the next, relative to its norm in kelvin, at which a time step is done | 1e-6 | `strong` |
| `max_iterations` | The most times a time step is repeated; one that needs more fails the run | 50 | `strong` |
| `acceleration` | `none`, `constant`, `aitken` or `quasi_newton` | `quasi_newton` | `strong` |
| `relaxation` | The share of a new value taken into the next guess, above 0 and at most 1 | 0.5 | `strong` |

One that would have no effect is refused with `coupling.setting_not_used`.

## preCICE

omsys couples solvers with [preCICE](https://precice.org) and writes its configuration from this section ([ADR 0090](../adr/0090-precice-configuration.md)). There is nothing to write by hand.
