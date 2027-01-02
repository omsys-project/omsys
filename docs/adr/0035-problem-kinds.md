# 0035. Every problem type as the long-term goal; field problems first

- Status: Accepted, amended by [0130](0130-dynamic-systems.md)
- Date: 2026-12-13
- Amends: [0002](0002-north-star-scope-narrow-first-release.md), [0005](0005-yaml-and-json-schema.md)

## Context

[0002](0002-north-star-scope-narrow-first-release.md) set the north star as any method, physics and coupling for spatial field problems (FEM, FVM, IGA). Engineering also needs problems that are not spatial fields: ODE/DAE systems, algebraic and nonlinear systems, optimisation, circuits, chemical kinetics, networks.

## Decision

- The north star widens to **every engineering problem type**.
- The schema gets a top-level **`problem.kind`**: `field`, `dynamic_system` (ODE/DAE), `algebraic`, `optimisation`, and further kinds added by proposal. Each kind has its own catalog.
- **Only `field` is implemented in the first release.** The other kinds are reserved in the schema.
- Candidate engines for later kinds include SUNDIALS (dynamic systems), SciPy and PETSc SNES (algebraic), CasADi, IPOPT and OpenMDAO (optimisation), ngspice (circuits), Cantera (chemical kinetics).

## Alternatives rejected

- **A single universal mathematical IR** covering all problem types and translating into every library. No such representation exists that engines like OpenFOAM can consume; the mathematical description is handled instead by [0036](0036-mathematical-characterisation.md).

## Consequences

- The first release's scope is unchanged ([0019](0019-first-release-backends-and-benchmarks.md)).
- Backends declare which problem kinds they handle in their manifest ([0008](0008-capability-manifests-fail-fast.md)).
