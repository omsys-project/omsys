# 0055. The `solver` section of schema `omsys/v0.1`

- Status: Accepted
- Date: 2026-12-13
- Amended by: [0057](0057-fenicsx-backend.md) (the step divides the run)
- Refines: [0022](0022-solver-settings.md)

## Context

[0022](0022-solver-settings.md) defines common solver settings (time stepping, nonlinear and linear solver) and engine-specific `backend_options`. Transient heat conduction (issue #18) and the acceptance case (issue #24) need them in the schema. `omsys/v0.1` is not released yet, so the section is added to it, as the physics section was ([0047](0047-physics-section-and-heat-transfer.md)).

## Decision

- **A top-level `solver` section, optional:**
  - **`time`:** `start` (default 0), `end` and `step`, each a time with units, and `scheme`: `implicit_euler` (default), `bdf2` or `crank_nicolson`. The step is fixed; adaptive stepping comes later.
  - **`nonlinear`:** `relative_tolerance`, `absolute_tolerance` and `max_iterations`.
  - **`linear`:** `method` (`direct` or `iterative`), `preconditioner` (`none`, `jacobi`, `ilu` or `amg`), `relative_tolerance` and `max_iterations`.
  - **`backend_options.<backend>`:** a mapping passed to that backend unchanged, as data ([0028](0028-resource-limits-and-no-command-execution.md)).
- **Steady or transient follows from `solver.time`:** a case with it is transient, one without it steady ([0036](0036-mathematical-characterisation.md)). Catalog parameters now carry `required_for`, like material properties. A transient run therefore requires `initial_temperature` (`model.missing_parameter`) and the transient material properties (`material.missing_property`). No initial value is ever assumed.
- **Settings left out** are chosen by omsys or the backend, from the mathematical character ([0037](0037-automatic-backend-and-solver-selection.md)), and recorded in the run record. They are not written into the case.
- **Checks:**
  - the schema rejects unknown schemes, solvers and preconditioners, and tolerances outside (0, 1);
  - after conversion to SI, an end time not after the start (`model.invalid_time_range`) and a step outside (0, end − start] (`model.invalid_time_step`) are errors;
  - a preconditioner with a direct solver is an error (`model.conflicting_solver_settings`);
  - `backend_options` gives a warning, `model.not_portable`.
- **Backends declare** which analyses they support in their manifest ([0051](0051-backend-contract-v1.md)). The core rejects a transient case for a steady-only backend before the run.

## Alternatives rejected

- **A `problem.analysis: transient` switch next to `solver.time`.** Two places would have to agree.
- **A default initial temperature (0 K or 293.15 K).** It would be a silent assumption ([0008](0008-capability-manifests-fail-fast.md)).

## Consequences

- Schemes and solver choices are in the manifest's reach. Manifests gain them when a backend supports only some, which is not yet needed.
- Adaptive time stepping, output times and nonlinear materials extend this section later.
