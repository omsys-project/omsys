# 0037. Automatic backend and solver defaults; recovery only on request

- Status: Accepted
- Date: 2026-12-13
- Refined by: [0079](0079-backend-auto.md) (the ranking rules), [0080](0080-solver-choices-and-retries.md) (the solver settings and retries)

## Decision

- **`--backend auto`** ranks the backends that can run the model, using explicit rules, and logs why it chose one.
- **Linear-solver and time-stepper defaults** are chosen from the mathematical character ([0036](0036-mathematical-characterisation.md)). For example: conjugate gradient with an algebraic-multigrid preconditioner for symmetric positive-definite problems; BDF time stepping for stiff transient ones. The user can always override them ([0022](0022-solver-settings.md)).
- **Recovery** (trying another solver or backend after a failure) happens only when the user enables it with `--retry-alternatives`. Every attempt is recorded in `run.json`.
- Automatic choice of the *method* (FEM vs FVM, for example) is out of scope.

## Consequences

- The "nothing silent" rule ([0008](0008-capability-manifests-fail-fast.md)) holds: every automatic choice is logged and reported.
- Selection rules are code with tests, and changes to them are reviewed.
