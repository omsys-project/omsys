# 0077. Checks after the solve: convergence and balance

- Status: Accepted
- Date: 2026-12-18
- Amended by: [0080](0080-solver-choices-and-retries.md) (the round-off allowance takes the residual an iterative solve leaves; the checks read the settings that ran), [0084](0084-openfoam-backend.md) (a nonlinear residual is held to its own bound), [0098](0098-quadrilaterals-and-hexahedra.md) (how the balance is integrated, and how FEniCSx computes a reaction)
- Refines: [0039](0039-run-report-and-diagnostics.md), [0051](0051-backend-contract-v1.md), [0058](0058-run-directory-and-record.md), [0059](0059-run-report.md), [0076](0076-diagnostics-measured-alike.md)

## Context

[0039](0039-run-report-and-diagnostics.md) promised checks after the solve, and milestone task M3-3 asks for two: that the solver converged, and that energy or force balances, as the catalog entry says. Until now the run report said that omsys does not have them yet.

A run that ends without an error can still be wrong. A solver can stop early, a load can be applied to the wrong boundary or with the wrong sign, and a result can be written from the wrong step. An agent that reads only the status cannot tell. The balance is a check that needs no reference solution: what flows into the body through its boundaries and from its sources must equal what it stores. For a body at rest, the loads and the supports' reactions must add up to zero.

The reaction at a fixed boundary is not in the result files. It is the residual of the discrete system at the unknowns the condition fixes, and only the engine has that system.

## Decision

- **Backends report reactions.** `Diagnostics` gains `reactions`: for each fixed boundary condition, what it supplies to the body at the last solve of its system. It is the sum, over the unknowns the condition fixes, of the residual `a(u, φ) − L(φ)` of the system assembled without its fixed values: the heat flow into the body through a fixed temperature, or the force a support exerts on it, per component, in SI. An unknown fixed by two conditions counts for the first in the case. FEniCSx assembles the residual from its forms and sums the owned unknowns over all ranks; MFEM multiplies the matrix it assembled before eliminating the fixed values. The field is optional, so the contract stays `omsys-backend/v1`.
- **The catalog states each balance.** An entry gains `balance`: what is conserved (`energy`, `force`), its SI unit, the terms that enter it and a statement for people. The catalog pages show it.
- **omsys integrates the loads itself.** The balance is computed by the core, on the cells of the run's mesh, from the result file and the SI case:
  - Heat transfer: the source over the domain, the heat flux and the convection `h (T∞ − T)` over their boundaries, with `T` the result, and the fixed temperatures' reactions. A transient run adds minus the heat stored per unit time, `∫ ρ c_p ∂T/∂t`, at the last step, with `∂T/∂t` and the time of the loads taken as the case's scheme takes them: implicit Euler, BDF2 (with an Euler first step) or Crank–Nicolson, which averages the loads of the last two steps.
  - Linear elasticity, per axis: the body force over the domain, the traction, the pressure `−p n` with `n` the outward normal, and the supports' reactions.
  - The integrals use the same shape functions as the result, on curved cells too, and a Grundmann–Möller rule exact to degree 7 ([0075](0075-querying-results.md)). Expressions are evaluated at its points.
- **What passes.**
  - Convergence passes when the backend says every solve converged and every true relative residual ([0076](0076-diagnostics-measured-alike.md)) is finite and at most 1e-6. For an iterative solve given a relative tolerance by the case, the bound is the larger of 1e-6 and 100 times that tolerance, since the solver bounds only the preconditioned residual.
  - Balance passes when the size of the sum of the terms, the imbalance, is at most 1e-4 of the sum of their sizes, plus a quadrature allowance and a round-off allowance. A solution that satisfies its discrete equations balances to round-off where the loads are polynomials, since every engine integrates those exactly.
  - A load given by an expression need not be a polynomial, and each engine integrates it with a rule of its own, MFEM's of degree 2p for elements of order p, FEniCSx's of a degree it estimates from the expression. omsys integrates such a load a second time with a Grundmann–Möller rule of degree 3; the term's allowance, `quadrature`, is 10 times the difference. For smooth loads on straight triangles, a rule of degree 2 errs by 0.6 to 1 times that difference, on coarse and fine meshes alike. On the shipped benchmarks the largest mismatch between an engine and omsys is MFEM's on the manufactured source, 3.0e-8 W/m against an allowance of 4.5e-7 W/m. The allowance is recorded with each check, as `allowed`, so the bound a run was held to can be read.
  - The imbalance also holds the round-off of the solve, which grows with the number of unknowns N: it is allowed up to 1e-13 N times the body's stiffness and the largest value of its field, times its size in 3D, k max|T| for heat and E max|u| for elasticity. Where nothing flows, as with fixed temperatures only, every term is round-off and this is what judges the balance. On fixed temperatures refined to 1.2 million unknowns, of order 1 and 2, the round-off reached 2.5e-16 N k max|T| on both engines; a bound fixed regardless of N failed them.
- **Every check has a verdict.** Each ends `passed`, `failed` or `not_checked`, with its reason. A failed check is an error, `check.not_converged` or `check.balance_failed`, and the run's status is `failed`: the results are kept, so they can be examined. A check that cannot be made, because the backend reports no reaction, the results cannot be read, or two blocks of one physics share their result field, gives the warning `check.not_checked`.
- **Where the verdicts are.** `run.json` gains `post_solve`, the checks with their figures and, for a balance, every term, and `post_solve` in `checks`. The run report has a section for them. `omsys run --json` and the MCP `run` tool return each check's verdict; `omsys query RUN checks` and the MCP `query` tool return them with their reasons and terms. `omsys-run/v1` keeps its version, as in [0076](0076-diagnostics-measured-alike.md): a `run.json` written before this change no longer validates.

## Alternatives rejected

- **Reactions computed by omsys from the stress or the heat flux.** The derived fields are projections, smoothed and less accurate than the solution; a balance from them fails on correct results.
- **Balance checks in the adapters.** Each engine would check itself, with its own rule. The core checks every backend the same way.
- **A tolerance per benchmark.** The balance is a property of every correct discrete solution, not of a reference value; one bound serves every case.
- **The loads integrated as each engine does.** omsys would need each engine's quadrature rules, which are not part of the contract, and a new backend would need them too.
- **A warning, not an error, for a failed check.** A result that does not satisfy its equations is wrong; reporting it as `succeeded` would hand an agent a wrong number.

## Consequences

- Every shipped benchmark runs the checks on both engines. A backend that drops a load, applies it with the wrong sign or on the wrong boundary fails its run, unless the load is no larger than its allowance: a load whose integral nearly cancels, such as a source that is positive on one half of the body and negative on the other, can only be checked to its net size.
- The checks read the result files, so they need numpy and h5py; without them the balance is `not_checked`.
- A backend without reactions gets `not_checked` for every balance with a fixed condition.
- Checking costs a reading of the result and a few integrals, small next to the solve.
