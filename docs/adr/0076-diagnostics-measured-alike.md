# 0076. Diagnostics measured the same way by every backend

- Status: Accepted
- Date: 2026-12-18
- Amended by: [0084](0084-openfoam-backend.md) (a segregated solver reports a nonlinear residual)
- Refines: [0039](0039-run-report-and-diagnostics.md), [0051](0051-backend-contract-v1.md), [0058](0058-run-directory-and-record.md)

## Context

[0039](0039-run-report-and-diagnostics.md) gave the backend contract a sixth step, `diagnostics()`: convergence history, residuals, timings and engine messages. They feed `omsys query` ([0075](0075-querying-results.md)) and the post-solve checks (milestone task M3-3). Milestone task M3-2 asks that both adapters return them in a structured form. Both did, but the two engines did not measure the same things:

- **FEniCSx recorded PETSc's residual norm.** For a direct solve that is 0, which PETSc never computed. For conjugate gradients it is the preconditioned norm, not relative to anything.
- **MFEM recorded the absolute residual** of its direct solve, and MFEM's own preconditioned norm for conjugate gradients.
- A record did not say which system it belonged to. The stress projections of linear elasticity, which are solves too, were not recorded by MFEM, and only checked by FEniCSx.
- Neither engine reported the size of what it solved, which a dry run (M3-4) must match.
- MFEM wrote no engine messages.

A check that a solve converged needs one measure for every backend. A residual of 0 for a solve nobody measured is a number omsys did not compute ([0038](0038-natural-language-outside-core.md)).

## Decision

- **One residual.** Every convergence record's `residual` is the true relative residual of the assembled linear system after the solve, ‖b − A x‖₂ / ‖b‖₂, Dirichlet rows included. It is ‖b − A x‖₂ when b is zero. The backend computes it from the matrix, the solution and the right-hand side, for direct and iterative solves alike. It is not the solver's own norm.
- **One record per solve, named.** A record gains `system`: the field the system solves for, such as `temperature` or `displacement`, or `stress` and `von_mises_stress` for their L2 projections.
  - A transient run has one record per time step.
  - A system solved for several right-hand sides, as MFEM projects each stress component, records the largest of their residuals.
  - `iteration` is the iteration count of an iterative solver, and 1 for a direct solve.
- **The size of each system.** `Diagnostics` gains `dofs`: by system, the number of unknowns over all processes, fixed ones included. It is the size of the matrix, and what a dry run predicts.
- **Messages.** Both engines say how many processes ran: FEniCSx "ran on N MPI ranks", MFEM "ran on 1 process".
- **The contract stays `omsys-backend/v1`.** `system` and `dofs` are optional fields of existing messages, which [0051](0051-backend-contract-v1.md) allows without a new version. A backend that leaves them out records `system: null` and no `dofs`.
- **The record and the report.** `run.json` records `diagnostics.dofs`, a required key, and each record's `system`. `omsys-run/v1` keeps its version, as in [0059](0059-run-report.md), since it has not been released; a `run.json` written before this change no longer validates, so `omsys report` and `omsys query` refuse it with `run.record_unreadable`. The run report lists the unknowns per system, adds a system column to the history, and says what the residual is. `omsys query RUN convergence` returns both.

## Alternatives rejected

- **Each engine's own norm, with its name recorded.** The check after the solve would then need a rule per engine and per solver.
- **Leaving the projections out.** A wrong projection gives wrong stresses as surely as a wrong solve gives wrong displacements, and the stress is what LE1 is judged by.
- **A new contract version.** No adapter breaks, so none is needed.

## Consequences

- Computing b − A x costs one matrix-vector product per solve, which is small next to the solve.
- The same case gives the same `dofs` on FEniCSx and on MFEM, since both use Lagrange elements of the mesh's order on the same mesh.
- Residuals are now about 1e-12 to 1e-16 for direct solves. For conjugate gradients they are near the tolerance asked for, measured on the true, unpreconditioned residual.
- The post-solve checks can judge convergence the same way on every backend.
