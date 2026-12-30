# 0032. Benchmark pass/fail rules

- Status: Accepted
- Date: 2026-12-13
- Refines: [0010](0010-verification-suite-gates-adapters.md)
- Amended by: [0084](0084-openfoam-backend.md) (a wider tolerance for a rate omsys estimates itself)
- Refined by: [0072](0072-published-benchmark-values.md), [0073](0073-comparing-backends.md)

## Decision

Pass/fail rules are **stored with each benchmark**, and come in three kinds:

1. **Manufactured solutions:** the measured convergence rate must be within ±0.1 of the theoretical rate for the element order.
2. **Published benchmarks:** relative error against the published reference value within a tolerance that cites its source (e.g. NAFEMS LE1 within the band the benchmark itself allows).
3. **Regression:** each backend's result is compared with its own stored previous result, to catch silent changes when an engine is upgraded.

Results from different backends are reported side by side but do not fail CI on their own, because each engine has its own discretisation error.

Changing a tolerance needs review, like a schema change.

## Consequences

- A benchmark is a case file, a reference with its source, and its tolerance rules.
- Engine upgrades that change results show up as regression failures and need an explicit decision.
