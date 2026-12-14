# 0036. Mathematical characterisation of each problem

- Status: Accepted
- Date: 2026-12-13
- Refined by: [0067](0067-capability-manifest-platforms-and-characters.md)

## Context

Solvers should be chosen by a problem's mathematical properties, not by its engineering discipline. A universal equation-level IR is not feasible ([0035](0035-problem-kinds.md)), but the properties that matter for solver choice can be derived from the named physics.

## Decision

- Each catalog entry ([0011](0011-physics-catalog.md)) declares its **mathematical character**: steady or transient; linear or nonlinear; symmetric positive-definite or not; elliptic, parabolic or hyperbolic; and similar properties.
- omsys **computes the character of a whole model** from its physics, materials and settings (e.g. temperature-dependent conductivity makes heat transfer nonlinear).
- Backends declare in their manifest which characters they can solve, and the capability check ([0008](0008-capability-manifests-fail-fast.md)) uses them.
- The character is recorded in `run.json` and the run report ([0039](0039-run-report-and-diagnostics.md)).

## Consequences

- The character drives automatic solver defaults ([0037](0037-automatic-backend-and-solver-selection.md)).
- [0011](0011-physics-catalog.md) is unchanged: named physics first, raw weak forms later.
