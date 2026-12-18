# 0080. Solver settings from the mathematical character; retries on request

- Status: Accepted
- Date: 2026-12-18
- Refines: [0036](0036-mathematical-characterisation.md), [0037](0037-automatic-backend-and-solver-selection.md), [0051](0051-backend-contract-v1.md), [0055](0055-solver-section.md), [0079](0079-backend-auto.md)
- Amends: [0057](0057-fenicsx-backend.md) (who chose the linear method is now recorded as omsys's choice from the character), [0077](0077-checks-after-the-solve.md) (the balance allows the residual an iterative solve leaves)

## Context

[0037](0037-automatic-backend-and-solver-selection.md) decided that solver defaults follow the mathematical character, and gave examples: conjugate gradients with algebraic multigrid for symmetric positive-definite systems, and BDF time stepping for stiff transients. It also decided that trying another solver or backend after a failure happens only with `--retry-alternatives`, with every attempt recorded. Milestone task M3-6 asks for both.

Until now each backend applied a fixed default, a direct solve, and recorded it as `chosen_by: default`. The character was recorded, but nothing used it.

Measured before deciding: every shipped benchmark was run on both engines with conjugate gradients as the default, at the default relative tolerance of 1e-10, with each backend's preconditioner, BoomerAMG or GAMG on FEniCSx and Jacobi on MFEM. Eight benchmarks that pass with a direct solve then fail their rules: their exact solutions are compared to tolerances near round-off, such as 2.5e-14 for a linear displacement. The same sweep showed that the energy balance ([0077](0077-checks-after-the-solve.md)) failed a correct iterative solve with fixed temperatures only: the imbalance held the residual the solver leaves, about the tolerance times the size of the system, which the round-off allowance did not include.

## Decision

- **omsys chooses, from the character.** A pure function in the core maps each physics block's character to settings for what the case leaves out:
  - **Linear solver: direct.** For a symmetric positive-definite system a factorisation is exact to round-off, which the benchmarks above need. Conjugate gradients stay the alternative a retry may try. For any other system, conjugate gradients do not apply, so there is no iterative alternative. This departs from [0037](0037-automatic-backend-and-solver-selection.md)'s example on measured grounds; a default that switches to an iterative method on large systems needs its own measurements.
  - **Time scheme, for a parabolic problem: implicit Euler**, the first-order backward differentiation formula. Parabolic problems are stiff, and implicit Euler damps every stiff mode (L-stable), which Crank–Nicolson does not. The schema's default is the same scheme; the record now says omsys chose it, and why.

  The choice and its reason are recorded in `run.json` as `choices`.
- **How it reaches the backend.** `SICase` gains `choices`, which is not part of the case's hash. A backend whose manifest has `solver_choices` applies each choice where the case says nothing, and records who chose each setting as `chosen_by`: `case`, `character`, `retry`, or `default` for its own. Since the schema fills in `scheme` when it is left out, only a scheme the case wrote counts as the case's. Both fields are optional, so the contract stays `omsys-backend/v1`. Both shipped backends take them.
- **The checks read what ran.** The convergence bound and the time scheme of the balance come from the backend's recorded settings, not from the case.
- **The balance and the residual.** When the solve of the field records a true relative residual above 1e-13, the balance computes a second bound of the round-off allowance's form, with that residual in place of 1e-13, and records it as `residual`.
  - While that bound is at most the tolerance, 1e-4 of the terms, it is added to the allowance.
  - Beyond that, adding it would pass almost any result. On manufactured_square at its finest level it would reach 4 % of the terms. So it is not added.
  - A balance that then closes within a direct solve's allowance passes. One off by more than that allowance plus the whole residual bound fails, as the residual cannot explain it. One in between is `not_checked`, with the reason: the check cannot tell a wrong result from the residual. The fix it gives is to solve directly or to ask for a smaller relative tolerance.
  - Rechecked on the 59 runs of the iterative sweep, 58 pass and one is not checked: fixed_temperature on FEniCSx, where nothing flows and the residual of 4.8e-12 may account for more than the terms. That run failed before. The benchmark `fixed_temperature_iterative` holds it.
- **`--retry-alternatives`.** Without it, a run makes one attempt. With it, after a solve fails with `backend.solver_failed`, omsys makes the next attempt, in order:
  1. The alternatives for the same backend: the other linear method, if the case did not set one and the character allows it.
  2. With `--backend auto` only, the other backends that accepted the case, in their rank ([0079](0079-backend-auto.md)), each with its own choices and their alternatives.

  A setting the case gives and a backend the user names are never changed. Case errors, refusals, limits, time-outs and failed checks after the solve are not retried: another method would not fix them. Each attempt has its own native directory (`native`, `native-2`, …) and shares the run's wall time, job slot and disk limit.
- **What is recorded.** With the flag, `run.json` gains `attempts`: each one's backend, the choices it was given, its native directory, `solved` or `failed`, and what it reported. Only the last attempt's issues are the run's, and the checks after the solve judge only its results. When more than one attempt was made, the warning `run.retried` says so, so a retry is never silent. The run report shows the choices and the attempts. `omsys run --json` and the MCP `run` tool, which takes `retry_alternatives`, return each attempt's backend, linear method and status.

## Alternatives rejected

- **Conjugate gradients as the default for symmetric positive-definite systems.** Measured above, this fails eight shipped benchmarks.
- **Choices written into the case.** The case's hash and its record would then describe a case the user did not write ([0055](0055-solver-section.md)).
- **Each backend choosing its own defaults.** The character is omsys's, and so is the reason recorded for each choice.
- **Retrying after any error.** A refused case or a failed check would be retried with settings that cannot change the outcome, and a wrong result could be hidden behind a later attempt.

## Consequences

- Runs record `chosen_by: character` where they recorded `default`. No result changes: the choices are the defaults the backends applied before.
- An iterative solve of a case where little flows may now end with its balance not checked, a warning, where it failed before.
- Only fake backends have been retried in tests; no shipped engine has failed a solve that the alternative then solved.
- A backend without `solver_choices` gets no choices and no solver alternatives, and records its own defaults.
