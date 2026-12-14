# 0039. A generated report for every run; diagnostics as a sixth adapter step

- Status: Accepted
- Date: 2026-12-13
- Amends: [0016](0016-backend-adapter-contract.md)
- Refined by: [0059](0059-run-report.md) (the report generated from `run.json`)

## Decision

- Every run produces a **report** generated from `run.json`, as Markdown and HTML. It covers:
  - the formulation used: physics, equations from the catalog, assumptions,
  - the mathematical character ([0036](0036-mathematical-characterisation.md)),
  - inputs with units,
  - the backend and methods chosen, and why ([0037](0037-automatic-backend-and-solver-selection.md)),
  - solver settings and convergence history,
  - verification checks and warnings.
- The adapter contract gains a sixth step, **`diagnostics()`**: convergence history, residuals, timings and engine warnings in a structured form.
- PDF reports, plots and design-code checks come later.

## Consequences

- The backend contract has six steps: `capabilities`, `validate`, `translate`, `run`, `collect`, `diagnostics`.
- Diagnostics feed `omsys query` and the post-solve checks ([0027](0027-ai-agents-first-class.md)).
