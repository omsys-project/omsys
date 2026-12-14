# 0025. Sweeps, optimisation, UQ and restart deferred

- Status: Accepted
- Date: 2026-12-13
- Refined by: [0040](0040-out-of-scope-platform-services.md), [0063](0063-parameters-and-placeholders.md)

## Decision

Parameter sweeps, optimisation, uncertainty quantification and checkpoint/restart are **not in the first release**. The design keeps room for them:

- models are hashable and parameterisable with `${name}` placeholders, so a sweep or optimisation loop can be built on top;
- the run record ([0014](0014-neutral-formats-and-run-record.md)) is complete enough that a run could later resume from a saved state.

In the first release, sweeps are a few lines of user Python on the public API.

## Consequences

- Placeholder syntax and substitution rules are part of the schema from the start.
