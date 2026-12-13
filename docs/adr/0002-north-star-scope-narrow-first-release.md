# 0002. North-star scope, narrow first release

- Status: Accepted
- Date: 2026-12-13
- Amended by: [0035](0035-problem-kinds.md)

## Context

"Any method, any physics, any coupling" cannot be designed against all at once. The project starts with a solo founder or very small core team, aiming at a usable first release in roughly 6–12 months.

## Decision

- "Any method, any physics, any coupling" is the **north star**, not the first-release scope.
- The first release is a **vertical slice** that exercises every architectural seam: the problem model, swapping backends, mixing methods, and coupling. Concretely: heat conduction (steady and transient) and linear elasticity on two FEM backends, incompressible flow on one FVM backend, and one coupled case. The exact backends and benchmarks are in [0019](0019-first-release-backends-and-benchmarks.md).
- Because the team is small, the core stays thin, reuse is maximised, and adapters must be writable by outside contributors without touching the core.

## Alternatives rejected

- **Design for everything up front.** Produces abstractions that fit nothing well.
- **A single physics on a single backend.** Cannot prove the backend-swapping and coupling design.

## Consequences

- Schema areas beyond the slice (IGA spline geometry, nonlinear materials) get reserved room but no implementation.
- Success of the first release is measured by the verification suite ([0010](0010-verification-suite-gates-adapters.md)): the same case on different engines with matching answers.
