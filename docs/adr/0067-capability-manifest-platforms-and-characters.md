# 0067. Capability manifests: platforms, mathematical characters and a published schema

- Status: Accepted
- Date: 2026-12-14
- Amends: [0051](0051-backend-contract-v1.md)
- Refines: [0008](0008-capability-manifests-fail-fast.md), [0036](0036-mathematical-characterisation.md)

## Context

[0008](0008-capability-manifests-fail-fast.md) makes every backend publish a capability manifest validated against a schema. [0051](0051-backend-contract-v1.md) kept the v1 manifest small:

- physics, with boundary condition types and steady or transient;
- methods and mesh formats;
- parallel and GPU support.

It left mathematical characters to "when a check needs them". Milestone M2 adds a second backend, MFEM, which runs only where PyMFEM ships wheels ([0026](0026-mfem-serial-via-pymfem.md)). Milestone task M2-2 asks for manifests stating methods, physics, boundary condition types, characters, parallel support and platforms, validated against a schema.

## Decision

The manifest gains two required fields:

```json
{
  "platforms": ["linux-64", "linux-aarch64", "osx-arm64"],
  "characters": { "linearity": ["linear"], "types": ["elliptic", "parabolic"] }
}
```

- **`platforms`:** the platforms the backend runs on, named as conda names them (`linux-64`, `linux-aarch64`, `osx-64`, `osx-arm64`, `win-64`), at least one.
  - The core compares the list with the machine's platform and refuses others with `backend.unsupported_platform`. An x86_64 Python under Rosetta counts as `osx-arm64`, the machine it runs on.
  - The manifest is read from the backend's own environment, so the check is reached only when that environment starts. An environment that cannot be installed or started on a platform gives `cli.backend_unavailable` instead. A container runner can map platforms later.
- **`characters`:** the linearity (`linear`, `nonlinear`) and kinds of equation (`elliptic`, `parabolic`, `hyperbolic`) the backend can solve.
  - Before anything runs, the core looks up each physics block's character for the run's analysis in the catalog ([0036](0036-mathematical-characterisation.md)). It refuses a linearity or a kind of equation the manifest does not list, with `backend.unsupported_character` at the physics block.
  - A block whose analysis the backend lacks gets `backend.unsupported_analysis` only, not a character issue as well.
  - Symmetry and definiteness are not in the manifest; they choose solvers ([0037](0037-automatic-backend-and-solver-selection.md)) rather than rule a backend out.

**The schema.** The manifest's JSON Schema, `omsys-manifest/v1`, is made from the `Manifest` model, as [0051](0051-backend-contract-v1.md) says.
- It is published under `https://omsys-project.github.io/omsys/schemas/manifest-v1.schema.json` and returned by `omsys schema manifest` and the MCP `schema` tool.
- It is made at run time, not committed as a file, so it cannot drift from the model.
- The runner already validates each manifest it reads against the model. A test validates the FEniCSx manifest against the published schema.

**The contract version.** Both fields are required, and the contract stays `omsys-backend/v1`:
- no release of omsys or of any adapter has shipped v1 yet;
- a backend that leaves either field out fails at the boundary with a validation error, not silently.

From the first release on, a new required manifest field needs a new contract version.

**FEniCSx** declares `linux-64`, `linux-aarch64` and `osx-arm64` (the platforms of its pixi environment), linear problems, elliptic and parabolic.

## Alternatives rejected

- **Optional fields defaulting to "everything".** A backend that never declares its platforms would claim them all, which is the silent substitution [0008](0008-capability-manifests-fail-fast.md) rules out.
- **Characters per physics.** No backend yet solves one physics nonlinear and another only linear; one set for the backend is enough, and per-physics support can be added as an optional field.
- **A committed `manifest-v1.schema.json`.** It would be a second source to keep in step with the model.

## Consequences

- `omsys backends` shows each backend's platforms and characters.
- MFEM's manifest can say `linux-64` and `osx-arm64` only, and `omsys check` refuses it elsewhere before meshing.
- Adding nonlinear materials ([0023](0023-materials.md)) makes some cases nonlinear; backends that list only `linear` refuse them without new code.
