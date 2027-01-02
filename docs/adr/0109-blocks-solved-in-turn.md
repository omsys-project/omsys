# 0109. A physics block takes a field from another, and is solved after it

- Status: Accepted
- Date: 2027-01-02
- Refines: [0108](0108-thermal-expansion.md) (where the temperature comes from), [0091](0091-coupled-runs.md) (a run directory for each block), [0089](0089-coupling-section.md) (two blocks need a `coupling`)

## Context

Most thermal stress starts from a temperature that has to be computed first. With [0108](0108-thermal-expansion.md) the temperature was a value or an expression, so the result of a `heat_transfer` run could not be used ([#162](https://github.com/omsys-project/omsys/issues/162)). The `coupling` section exchanges fields on a shared boundary, in time; here one field passes through the whole body, once.

## Decision

```yaml
physics:
  heat:
    type: heat_transfer
    region: wall
    ...
  stress:
    type: linear_elasticity
    region: wall
    temperature: { from: heat }
    reference_temperature: 20 degC
    ...
```

- **`from` names the block that computes the field.** It must be one that the catalog allows there (`heat_transfer` for `temperature`), else `reference.unknown_physics`, and on the same region, else `reference.different_region`. Blocks linked this way need no `coupling` section.
- **The blocks are solved one after the other,** the source first, in whatever order the case lists them. All are checked and meshed before the first is solved, so a mistake in the second is found before the first takes its time.
- **Each has a run directory of its own** under `blocks/`, as in a coupled run, with its checks and its report. `coupling` is null in the run record. `--backend` names one backend for all or one for each, and they need not be the same.
- **The field passes as the source's result file,** which every backend writes in the same form. `SICase.given` names it. The second solver reads the values at the nodes of its own mesh. Both blocks are meshed from the same geometry and settings, so the nodes are the same; a node without a value is an error, `backend.field_not_on_mesh`, and never interpolated.
- **A failed block stops the run:** the blocks after it are not solved.

## Alternatives rejected

- **preCICE with a volume exchange.** It would need both solvers in memory and a time loop, to hand over one field once.
- **Solving both in one system.** Nothing acts back on the temperature, so one system would cost more and give the same result. It is for physics that act both ways ([#146](https://github.com/omsys-project/omsys/issues/146)).
- **Interpolating between different meshes.** It adds an error no check would show. Blocks on the same region have the same mesh.

## Consequences

- The temperature is exact only to the order of its own solve. The stress is a derivative of the displacement, and its order is not lowered by it.
- Both runs are steady: `linear_elasticity` has no transient form.
- The mesh is made once for each block.
