# 0022. Common solver settings plus per-backend options

- Status: Accepted
- Date: 2026-12-13
- Refined by: [0055](0055-solver-section.md) (the `solver` section of `omsys/v0.1`)

## Decision

The schema defines a common set of solver settings:

- **time stepping:** start and end time, step size, scheme (implicit Euler, BDF2, Crank–Nicolson),
- **nonlinear solver:** tolerances, maximum iterations,
- **linear solver:** direct or iterative, preconditioner, tolerance.

Anything engine-specific goes under `backend_options.<backend>:` and is passed to that engine unchanged. omsys validates it only if the backend publishes a schema for its options.

`omsys check` flags any model that uses `backend_options` as **not portable**.

## Consequences

- Portable models stay portable by construction; non-portable ones are visible.
- Backends must map the common settings onto their own, and declare in their manifest which schemes and solvers they support.
