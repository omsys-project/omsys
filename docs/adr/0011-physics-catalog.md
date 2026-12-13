# 0011. Named physics catalog first, raw weak forms later

- Status: Accepted
- Date: 2026-12-13

## Context

Physics can be stated as named modules (`heat_transfer` with `conductivity`, as in Abaqus, COMSOL, Elmer) or as raw PDEs / weak forms (UFL-like). Raw weak forms are flexible but tied to FEM: an FVM engine like OpenFOAM can't take an arbitrary weak form.

## Decision

- The first release uses a **versioned physics catalog**. Each entry defines its fields, parameters, boundary condition types and coupling fields (e.g. `heat_transfer`, `linear_elasticity`, `incompressible_flow`).
- Each backend maps catalog entries to its own implementation, so one case file runs on FEM, FVM or IGA engines.
- **Raw PDE / weak-form input** is added later as an optional expert feature, declared as a backend capability ([0008](0008-capability-manifests-fail-fast.md)) by engines that support it (e.g. FEniCSx, Nutils).

## Consequences

- The catalog is part of the schema and changes through the same proposal and versioning process.
- Field names in results follow the catalog ([0014](0014-neutral-formats-and-run-record.md)).
- Adding a physics means: a catalog entry, at least one backend mapping, and benchmarks.
