# 0008. Capability manifests; reject unsupported models up front

- Status: Accepted
- Date: 2026-12-13
- Refined by: [0067](0067-capability-manifest-platforms-and-characters.md), [0068](0068-refusal-names-capable-backends.md)

## Context

A model can ask for something a backend can't do: IGA on a backend without splines, a material model an engine lacks, a boundary condition type it doesn't support. Failing at run time wastes compute; approximating silently is dangerous in engineering.

## Decision

- Every backend publishes a **capability manifest**: methods, element types, physics, materials, boundary condition types, coupling roles, parallel support, and optional features (e.g. raw weak forms, [0011](0011-physics-catalog.md)).
- The core checks a model against the manifest **before running** (`omsys check case.yaml`).
- An unsupported model is rejected with a clear error that names the unsupported items and lists the installed backends that *can* run it.
- **Nothing is ever substituted silently.**

## Consequences

- Manifests are part of the backend contract ([0016](0016-backend-adapter-contract.md)) and are themselves validated against a schema.
- A backend's claimed capabilities must each be covered by the verification suite ([0010](0010-verification-suite-gates-adapters.md)).
